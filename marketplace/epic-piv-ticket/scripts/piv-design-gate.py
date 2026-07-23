"""piv-design-gate.py — deterministic independent DESIGN gate (epic-piv-ticket).

A second, independent model reviews the SHAPE of the implementation — failure
bounds, reachable assumptions, one-way doors (schemas, enums, public
signatures) — explicitly NOT line-level implementation review (the codex gate
already ran). Speaks the OpenAI-compatible chat/completions wire, so any
conforming endpoint works.

Configuration (env — all resolved at call time):
    PIV_DESIGN_GATE_BASE_URL     REQUIRED. OpenAI-compatible base URL, e.g.
                                 https://api.kimi.com/coding/v1 (Kimi),
                                 https://openrouter.ai/api/v1 (OpenRouter),
                                 https://api.openai.com/v1 (OpenAI).
    PIV_DESIGN_GATE_MODEL        REQUIRED. Model id at that endpoint.
    PIV_DESIGN_GATE_API_KEY_ENV  optional — NAME of the env var holding the
                                 API key (default: PIV_DESIGN_GATE_API_KEY).
                                 The key is read from process env only and is
                                 never printed or logged.

Wire notes: no temperature/max_tokens in the body (maximum endpoint
compatibility), UTF-8 stdout, 900s timeout, 150KB inline-payload guard.

Exit contract (fail CLOSED): 0 = PASS · 1 = REQUEST-CHANGES · 2 =
unparseable / wire error / oversize payload / missing config.

Usage:
    python .archon/scripts/piv-design-gate.py --issue 42 --artifacts "$ARTIFACTS_DIR" --auto [--base main] [--manifest paths.txt] [--questions q.md]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):  # Windows cp1252 guard
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

WIRE_TIMEOUT_S = 900
MAX_INLINE_BYTES = 150_000
VERDICT_RE = re.compile(r"^GATE VERDICT\b.*:\s*(PASS|REQUEST-CHANGES)\s*$", re.MULTILINE)
ARCH_DOC_RE = re.compile(r"[\w./-]+\.architecture\.md")
_INLINE_SUFFIXES = {".py", ".md", ".yaml", ".yml", ".sh", ".toml", ".json", ".txt",
                    ".js", ".ts", ".tsx", ".go", ".rs", ".java", ".rb", ".cfg", ".ini"}


def load_wire_config() -> tuple[str, str, str] | None:
    """(url, model, api_key) from env, or None with a printed reason.
    The key VALUE is never printed or logged."""
    base = os.environ.get("PIV_DESIGN_GATE_BASE_URL", "").strip()
    if not base:
        print("[piv-design-gate] PIV_DESIGN_GATE_BASE_URL is not set "
              "(an OpenAI-compatible base URL is required)", flush=True)
        return None
    model = os.environ.get("PIV_DESIGN_GATE_MODEL", "").strip()
    if not model:
        print("[piv-design-gate] PIV_DESIGN_GATE_MODEL is not set", flush=True)
        return None
    key_env = os.environ.get("PIV_DESIGN_GATE_API_KEY_ENV", "PIV_DESIGN_GATE_API_KEY").strip()
    key = os.environ.get(key_env, "").strip()
    if not key:
        print(f"[piv-design-gate] no API key found in ${key_env} "
              f"(export it, or point PIV_DESIGN_GATE_API_KEY_ENV at the right var)", flush=True)
        return None
    url = base.rstrip("/") + "/chat/completions"
    return url, model, key


def parse_verdict(text: str) -> int:
    """Last GATE VERDICT line wins. 0=PASS, 1=REQUEST-CHANGES, 2=absent."""
    matches = VERDICT_RE.findall(text or "")
    if not matches:
        return 2
    return 0 if matches[-1] == "PASS" else 1


def build_auto_manifest(base: str, issue_body: str, repo_root: Path) -> list[str]:
    """Changed inlineable files vs base + any *.architecture.md doc the issue names."""
    diff = subprocess.run(["git", "diff", "--name-only", f"{base}...HEAD"],
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace", cwd=repo_root, timeout=60)
    paths: list[str] = []
    for p in diff.stdout.splitlines():
        p = p.strip()
        if p and Path(p).suffix.lower() in _INLINE_SUFFIXES:
            paths.append(p)
    for doc in ARCH_DOC_RE.findall(issue_body or ""):
        if doc not in paths:
            paths.append(doc)
    return paths


def inline_manifest(paths: list[str], repo_root: Path) -> tuple[str, int]:
    """Concatenate manifest files as labeled sections. Missing files are noted,
    never fatal (a linked doc may not exist in this tree)."""
    blocks: list[str] = []
    total = 0
    for rel in paths:
        fp = repo_root / rel
        if not fp.is_file():
            blocks.append(f"=== {rel} ===\n(NOT PRESENT in this tree)\n")
            continue
        body = fp.read_text(encoding="utf-8", errors="replace")
        total += len(body.encode("utf-8", errors="replace"))
        blocks.append(f"=== {rel} ===\n{body}\n")
    return "\n".join(blocks), total


def compose_prompt(issue_num: int, issue_json: str, head: str, diff_stat: str,
                   inlined: str, questions: str, round_no: int) -> str:
    q_block = f"\nDESIGN QUESTIONS (answer each explicitly):\n{questions}\n" if questions.strip() else ""
    return f"""You are the FINAL DESIGN gate (round {round_no}) for GitHub issue #{issue_num}, head {head}. An adversarial implementation gate already ran and its confirmed findings were applied — do NOT repeat line-level implementation review. Your seat: design/architecture — is the SHAPE right, what is the failure bound, is the assumption underneath reachable, are the one-way doors (schemas, enums, signatures, contracts consumed by later work) cheap now and expensive later. Standing principles: no config in default arguments; derived state is never source of truth; feature-flag helpers by module-attribute lookup; authorization grain equals storage grain; every faculty fails open with a receipt.

## The issue (spec + acceptance criteria)
{issue_json}

## Diff stat vs base
{diff_stat}

## Inlined context (spec docs + changed modules at {head})
{inlined}
{q_block}
Hunt anything the implementation's shape gets wrong AND anything the fix rounds themselves introduced. A builder may have DIVERGED from a prior finding's named fix with reasoning — adjudicate divergences on the merits. Do not invent findings — a clean PASS with reasoning beats padding.

OUTPUT FORMAT: findings as BLOCKER / MAJOR / MINOR / LOW with file:line receipts and a concrete failure scenario each; then answers to any design questions; end with EXACTLY one line, nothing after it:
GATE VERDICT - issue #{issue_num} @ {head}: PASS
or
GATE VERDICT - issue #{issue_num} @ {head}: REQUEST-CHANGES"""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--issue", type=int, required=True)
    ap.add_argument("--artifacts", required=True)
    ap.add_argument("--base", default="main")
    ap.add_argument("--head", default="")
    ap.add_argument("--manifest", default="", help="file listing repo-relative paths to inline")
    ap.add_argument("--auto", action="store_true", help="build manifest from git diff + issue doc links")
    ap.add_argument("--questions", default="", help="optional design-questions file")
    args = ap.parse_args(argv)

    repo_root = Path.cwd()
    artifacts = Path(args.artifacts)
    artifacts.mkdir(parents=True, exist_ok=True)
    round_no = len(list(artifacts.glob("design-verdict-round*.md"))) + 1

    wire = load_wire_config()
    if not wire:
        return 2
    url, model, api_key = wire

    issue = subprocess.run(["gh", "issue", "view", str(args.issue), "--json", "title,body,url,state"],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=120)
    if issue.returncode != 0:
        print(f"[piv-design-gate] gh issue view failed: {issue.stderr.strip()[:400]}", flush=True)
        return 2

    head = args.head or subprocess.run(["git", "rev-parse", "--short", "HEAD"],
                                       capture_output=True, text=True, encoding="utf-8",
                                       errors="replace", timeout=30).stdout.strip()
    diff_stat = subprocess.run(["git", "diff", "--stat", f"{args.base}...HEAD"],
                               capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=60).stdout

    paths: list[str] = []
    if args.manifest:
        mf = Path(args.manifest)
        if mf.is_file():
            paths = [p.strip() for p in mf.read_text(encoding="utf-8", errors="replace").splitlines()
                     if p.strip() and not p.strip().startswith("#")]
    if args.auto:
        try:
            body = json.loads(issue.stdout).get("body", "")
        except json.JSONDecodeError:
            body = ""
        for p in build_auto_manifest(args.base, body, repo_root):
            if p not in paths:
                paths.append(p)

    inlined, total = inline_manifest(paths, repo_root)
    if total > MAX_INLINE_BYTES:
        print(f"[piv-design-gate] manifest payload {total} bytes exceeds the "
              f"{MAX_INLINE_BYTES}-byte cap — trim the manifest (drop generated/"
              f"test files or pass an explicit --manifest)", flush=True)
        return 2

    questions = ""
    if args.questions:
        qf = Path(args.questions)
        if qf.is_file():
            questions = qf.read_text(encoding="utf-8", errors="replace")

    prompt = compose_prompt(args.issue, issue.stdout, head, diff_stat, inlined, questions, round_no)
    body_bytes = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
    }).encode("utf-8")
    req = urllib.request.Request(
        url, data=body_bytes,
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=WIRE_TIMEOUT_S) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        text = data["choices"][0]["message"]["content"]
    except Exception as exc:  # wire/parse failure — fail closed, never leak the key
        print(f"[piv-design-gate] design-gate wire failed: {type(exc).__name__}: {str(exc)[:300]}", flush=True)
        return 2

    artifact = artifacts / f"design-verdict-round{round_no}.md"
    artifact.write_text(text, encoding="utf-8")

    verdict = parse_verdict(text)
    label = {0: "PASS", 1: "REQUEST-CHANGES", 2: "UNPARSEABLE"}[verdict]
    print(f"[piv-design-gate] issue #{args.issue} round {round_no} @ {head}: {label} -> {artifact}", flush=True)
    return verdict


if __name__ == "__main__":
    sys.exit(main())
