# Epic PIV Ticket

An [Archon](https://archon.diy) workflow that takes ONE small, well-scoped
GitHub issue and drives it through a fully-gated delivery loop — implement,
deterministic test gate, adversarial implementation review, autonomous
reconcile rounds, an independent design review on a second model, and a
receipted **draft** pull request. It never merges. You do.

```bash
archon workflow install epic-piv-ticket

# configure the design gate (any OpenAI-compatible endpoint)
export PIV_DESIGN_GATE_BASE_URL="https://api.kimi.com/coding/v1"   # or OpenRouter, OpenAI, ...
export PIV_DESIGN_GATE_MODEL="k3"
export PIV_DESIGN_GATE_API_KEY="<your key>"

# then: one ticket in, a gated draft PR out
archon workflow run epic-piv-ticket "issue=42"
```

## What makes it different

**Nobody reviews their own work — including the machine.** The implementer,
the reconciler, and both review gates run in separate contexts on separate
models. The implementation gate (`codex exec`, read-only sandbox) tries to
BREAK the diff against a standing checklist of bug classes that survive naive
review: config frozen in default arguments, cached state treated as truth,
authorization checked at one grain but stored at another, fail-open paths
with escape hatches, hostile input at prompt seams, vacuous tests that pass
with the feature deleted. The design gate — an independent model behind any
OpenAI-compatible endpoint — reviews the SHAPE: failure bounds, reachable
assumptions, and one-way doors (schemas, enums, public signatures) that are
cheap to fix before merge and migrations after.

**Verdicts are scripts, not vibes.** Both gates are deterministic Python
scripts with a fail-closed exit contract (`0` pass, `1` fail, `2`
unparseable = treated as fail). The reconcile loop's own self-reports count
for nothing: a status node re-reads physical marker files on disk before the
PR node is allowed to run.

**It reconciles itself.** When a gate fails with findings, a fresh-context
reconciler verifies every finding against the actual code — fixing confirmed
ones with a regression test each, and *refuting incorrect ones with receipts*
rather than blindly implementing them. Then the gates re-run. Round caps
(implementation gate: 3 total rounds; design gate: 2) stop the loop with
artifacts instead of shipping an ungated PR.

In its first autonomous run, the implementation gate returned FAIL with real
findings — including one in the gate tooling itself. The workflow reconciled
in a fresh context, re-passed both gates, and opened the draft PR. No human
touched it in between.

## The DAG

```
intake ──> prep ──> implement ──> test-gate ──> gate-loop ──> gate-status ──┬─> draft-pr ──> report
(haiku)   (bash)    (fresh ctx)   (bash,        (implement    (script read) │   (fresh ctx)
                                   re-executes    gate ⇄                    └─> exhausted-report
                                   recorded       reconcile ⇄
                                   tests)         design gate)
```

- **intake** — parses `issue=<n>` from the brief and verifies the issue is
  open. No number → the run blocks; it never guesses a ticket.
- **prep** — bakes the gate driver + status scripts to the run's artifacts
  directory with the issue number as a literal (bash nodes read disk, never
  YAML interpolation — argument substitution inside bash nodes is unreliable
  on some platforms).
- **implement** — a fresh-context worker implements the ticket, records the
  EXACT test command it ran to `piv-test-cmd.sh`, and writes an
  implementation report.
- **test-gate** — deterministically re-executes the recorded test command.
  The implementer's own green counts for nothing; a missing recording halts
  the run loudly.
- **gate-loop** — each iteration runs the baked gate driver (implementation
  gate first, then design gate) and either relays the completion token
  (gates settled) or performs one reconcile round against the newest failed
  verdict. Fresh context per iteration.
- **gate-status** — a deterministic script read of the marker files routes
  the run: `pass` → draft PR; `gate_exhausted` → artifacts + stop.
- **draft-pr** — pushes the branch and opens a **draft** PR whose body
  carries the scope, the verbatim test tail, every gate round with its
  verdict line, the reconcile dispositions, and `Closes #<issue>`.
- **report** — final machine-readable receipt (status, PR URL, round counts,
  artifacts path).

## Configuration

| Variable | Required | Default | Meaning |
|---|---|---|---|
| `PIV_DESIGN_GATE_BASE_URL` | **yes** | — | OpenAI-compatible base URL for the design gate. Examples: `https://api.kimi.com/coding/v1` (Kimi), `https://openrouter.ai/api/v1`, `https://api.openai.com/v1`. |
| `PIV_DESIGN_GATE_MODEL` | **yes** | — | Model id at that endpoint (e.g. `k3`, `openai/gpt-5.2`, `gpt-5.2`). |
| `PIV_DESIGN_GATE_API_KEY_ENV` | no | `PIV_DESIGN_GATE_API_KEY` | NAME of the environment variable holding the design-gate API key. The key is read from process env only and never printed. |
| `PIV_CODEX_MODEL` | no | (codex default) | Model passed to `codex exec -m`. Unset = your codex CLI's configured default. |
| `PIV_CODEX_EFFORT` | no | `high` | `model_reasoning_effort` for the implementation gate (`low`/`medium`/`high`/`xhigh`). |
| `PIV_COMMIT_SIGNOFF` | no | (none) | Optional `Signed-off-by:` line appended to commits and the PR body. |

Export the key (or use your own env tooling) before running — the scripts do
not read `.env` files:

```bash
export PIV_DESIGN_GATE_API_KEY="sk-..."
```

## Requirements

- **Archon >= 0.6.0** — the gate loop uses the worker-printed completion-token
  contract introduced with the v0.6 loop engine.
- **`codex` CLI**, authenticated — the implementation gate shells
  `codex exec --sandbox read-only`.
- **An OpenAI-compatible design-gate endpoint** + API key (see table).
- **`gh` CLI**, authenticated against the repository whose issues you run.
- Python 3.10+ on PATH (the gate scripts are stdlib-only).

## Install

```bash
archon workflow install epic-piv-ticket
```

Or copy manually into your repository:

```
epic-piv-ticket.yaml      -> .archon/workflows/
commands/*.md             -> .archon/commands/
scripts/*.py              -> .archon/scripts/
```

## The two human gates

This workflow automates the middle of delivery, not the ends:

1. **You slice the tickets.** It refuses to run without an explicit
   `issue=<n>` — tickets are scoped deliberately, never guessed. It works
   best on PIV-sized issues: one testable concern, roughly 500–1500 changed
   lines including tests.
2. **You merge the PRs.** The workflow ends at a draft PR carrying the full
   gate trail. Review the receipts, then merge on your own authority.

## Safety

- The implementation gate runs in codex's **read-only sandbox** — reviews
  cannot mutate your tree.
- The design gate sends the issue spec, diff stat, and changed source files
  (capped at 150 KB) to the endpoint YOU configure. Point it only at a
  provider you trust with your code.
- Gate scripts fail **closed**: an unparseable verdict, a wire error, an
  oversized payload, or a missing key is a failed round, never a silent pass.
- Round caps bound every loop; exhaustion stops with artifacts, not a PR.

## License

MIT
