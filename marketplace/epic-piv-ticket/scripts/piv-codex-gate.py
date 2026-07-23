"""piv-codex-gate.py — deterministic adversarial implementation gate (epic-piv-ticket).

Composes an adversarial review prompt for one GitHub issue's diff, shells
`codex exec` (read-only sandbox), writes the full review to a round artifact,
and parses the final verdict line.

Configuration (env):
    PIV_CODEX_MODEL    optional — model for `codex exec -m`; unset = the codex
                       CLI's configured default.
    PIV_CODEX_EFFORT   optional — model_reasoning_effort (low/medium/high/xhigh),
                       default "high".

Exit contract (consumed by until-gates-pass.sh — fail CLOSED):
    0  GATE: PASS
    1  GATE: FAIL (...)
    2  unparseable / codex error / bad args

The script decides nothing itself — the reviewer model decides, this resolves.
Its stdout is a receipt; the verdict artifact in --artifacts is the record.

Usage:
    python .archon/scripts/piv-codex-gate.py --issue 42 --artifacts "$ARTIFACTS_DIR" [--base main] [--focus notes.md]
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):  # Windows cp1252 guard
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

CODEX_TIMEOUT_S = 2400
GATE_LINE_RE = re.compile(r"^GATE:\s*(PASS|FAIL)\b.*$", re.MULTILINE)
_EFFORTS = ("low", "medium", "high", "xhigh")

# The standing attack checklist — bug classes that survive naive review.
CHECKLIST = """\
Hunt specifically (standing review checklist):
1. Config bound in default arguments (definition-time freeze; None-sentinel + call-time resolve required).
2. Any derived/cached/meta state treated as source of truth over physical state (the file, the schema, the row).
3. Optional-provider/feature-flag helpers frozen by from-imports instead of module-attribute lookups.
4. Authorization grain != storage grain — the authorizing field (tenant/owner/scope id) must be PASSED INTO the service/SQL call; cross-grain tests must assert the ROW unchanged, not just the response status.
5. Feature-flag/kill-switch semantics: gate checks precede fail-open try blocks; disabled-state exceptions propagate, never swallowed; absent config takes the documented default.
6. Fail-open completeness: find ANY exception class that escapes a runtime path that documents itself fail-open (env-parse garbage, bad arg types, objects with raising __str__).
7. Hostile input at trust seams: LLM-authored fields, user-supplied values with SQL/path/markdown/newline meta, injection into prompts or frontmatter.
8. Dry-run / test-mode paths: trace every one for state-mutation side effects (retry budgets, counters, artifacts written to real dirs).
9. Event-loop hygiene: no sync DB/file/subprocess work on async hot paths; offloaded-call ARGUMENTS still evaluate on the loop.
10. Test non-vacuity: for each new test, would it FAIL without the code it claims to test? Flag masked tests (ad-hoc stand-ins for real schemas), self-authored-sample "proof", and integration vacuity (wiring removable while suites stay green).
"""


def compose_prompt(issue_num: int, issue_json: str, base: str, diff_stat: str,
                   focus: str, round_no: int) -> str:
    focus_block = f"\nADDITIONAL ATTACK FOCUS:\n{focus}\n" if focus.strip() else ""
    return f"""You are the adversarial IMPLEMENTATION gate (round {round_no}) for GitHub issue #{issue_num} in this repo. The working tree/branch you are inspecting contains the candidate implementation; the diff base is `{base}`. Verify against the ACTUAL CODE, not summaries or commit messages. Do not review unrelated pre-existing code — gate the diff and its blast radius.

## The issue being implemented (spec + acceptance criteria)
{issue_json}

## Diff stat vs {base}
{diff_stat}

{CHECKLIST}{focus_block}
Try to BREAK it. Reproduce failures with concrete inputs where you can (read-only probes are available to you). No style nits. Do not invent findings to seem thorough — nothing real found = PASS.

OUTPUT FORMAT: one finding per block — severity (BLOCKER / MAJOR / MINOR), file:line receipts, and a CONCRETE failure scenario each. Then a "Verified clean:" list of the load-bearing properties you checked that held. End with EXACTLY one line, nothing after it:
GATE: PASS
or
GATE: FAIL (<n> blockers, <n> majors)"""


def parse_gate_line(text: str) -> int:
    """Last GATE: line wins. 0=PASS, 1=FAIL, 2=absent (fail closed)."""
    matches = GATE_LINE_RE.findall(text or "")
    if not matches:
        return 2
    return 0 if matches[-1] == "PASS" else 1


def _run(cmd: list[str], timeout: int = 120) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout)


def next_round(artifacts: Path) -> int:
    return len(list(artifacts.glob("codex-verdict-round*.md"))) + 1


def build_codex_cmd(codex_bin: str, prompt: str) -> list[str]:
    """codex exec invocation from env config (call-time resolution)."""
    cmd = [codex_bin, "exec", "--sandbox", "read-only"]
    model = os.environ.get("PIV_CODEX_MODEL", "").strip()
    if model:
        cmd += ["-m", model]
    effort = os.environ.get("PIV_CODEX_EFFORT", "high").strip().lower()
    if effort not in _EFFORTS:
        print(f"[piv-codex-gate] PIV_CODEX_EFFORT={effort!r} not in {_EFFORTS}; using 'high'",
              flush=True)
        effort = "high"
    cmd += ["-c", f"model_reasoning_effort={effort}", prompt]
    return cmd


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--issue", type=int, required=True)
    ap.add_argument("--artifacts", required=True)
    ap.add_argument("--base", default="main")
    ap.add_argument("--focus", default="", help="optional attack-focus notes file")
    args = ap.parse_args(argv)

    artifacts = Path(args.artifacts)
    artifacts.mkdir(parents=True, exist_ok=True)
    round_no = next_round(artifacts)

    focus = ""
    if args.focus:
        fp = Path(args.focus)
        if fp.is_file():
            focus = fp.read_text(encoding="utf-8", errors="replace")

    issue = _run(["gh", "issue", "view", str(args.issue), "--json", "title,body,url,state"])
    if issue.returncode != 0:
        print(f"[piv-codex-gate] gh issue view failed: {issue.stderr.strip()[:400]}", flush=True)
        return 2
    diff_stat = _run(["git", "diff", "--stat", f"{args.base}...HEAD"]).stdout

    prompt = compose_prompt(args.issue, issue.stdout, args.base, diff_stat, focus, round_no)

    # subprocess.run(["codex", ...]) fails closed on Windows: CreateProcess only
    # auto-appends .exe (never .cmd), and npm installs the codex CLI shim as
    # codex.cmd. shutil.which() is PATHEXT-aware and resolves it on every OS.
    codex_bin = shutil.which("codex")
    if not codex_bin:
        print("[piv-codex-gate] codex exec failed: 'codex' not found on PATH", flush=True)
        return 2

    try:
        review = subprocess.run(
            build_codex_cmd(codex_bin, prompt),
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=CODEX_TIMEOUT_S,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        print(f"[piv-codex-gate] codex exec failed: {exc!r}", flush=True)
        return 2

    out = (review.stdout or "") + ("\n" + review.stderr if review.stderr else "")
    artifact = artifacts / f"codex-verdict-round{round_no}.md"
    artifact.write_text(out, encoding="utf-8")

    verdict = parse_gate_line(out)
    label = {0: "PASS", 1: "FAIL", 2: "UNPARSEABLE"}[verdict]
    print(f"[piv-codex-gate] issue #{args.issue} round {round_no}: {label} -> {artifact}", flush=True)
    return verdict


if __name__ == "__main__":
    sys.exit(main())
