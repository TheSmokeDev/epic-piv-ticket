# piv-ticket-reconcile

Close ONE gate round's findings on the current worktree branch. You are a
FRESH context — you did not write this code and you owe its author nothing.
The no-self-review spirit: you verify findings against the CODE, never
against the implementer's claims, summaries, or commit messages.

## Orient

1. Read `$ARTIFACTS_DIR/piv-intake.json` → `issue` = the ticket;
   `gh issue view` it for the spec + acceptance criteria.
2. Find the NEWEST verdict artifact in `$ARTIFACTS_DIR`:
   `codex-verdict-round*.md` (implementation gate) or
   `design-verdict-round*.md` (design gate) — highest round number of the
   gate that most recently FAILED. That file is your work order.

## Per finding — verify, then fix or refute

- VERIFY each finding against the actual code first (open the file:line
  receipts, reproduce the failure scenario where cheap). Only then act.
- CONFIRMED → fix it at the right seam (the class, not just the instance)
  and add a regression test that FAILS without the fix.
- WRONG → refute with receipts. Do NOT implement a fix you can disprove —
  record the refutation (file:line evidence, the scenario that cannot
  happen) in the reconcile log; the next gate round adjudicates. A named
  fix-shape you can show is worse than the finding's own logic may be
  replaced with a better shape — flag the divergence explicitly, never
  diverge silently.
- Design-gate findings are SHAPE fixes: one-way doors (schemas, enums,
  public signatures) are cheapest now — prefer closing them over deferring.

## Discipline (unchanged from implement)

The full review checklist from `piv-ticket-implement.md` applies: call-time
config resolution, physical state over derived state, module-attribute flag
lookups, authorization grain == storage grain, fail-open contract, hostile
input at seams, async hot-path hygiene. Tests: non-vacuous, real objects,
one per fixed finding. Run the touched suites exactly as recorded in
`$ARTIFACTS_DIR/piv-test-cmd.sh` (extend that file if your fixes touch new
suites — the deterministic gate re-executes it). Explicit
`git add <paths>` only; nothing from `$ARTIFACTS_DIR`; the repository's
configured committer identity (+ `$PIV_COMMIT_SIGNOFF` if set).

## Report

Append a round section to `$ARTIFACTS_DIR/piv-reconcile-log.md`: which
verdict file you worked, per-finding disposition (FIXED with commit SHA +
test name / REFUTED with receipts / DIVERGED with reasoning), verbatim test
tail. Final output: one paragraph — findings closed / refuted / diverged,
ending with the commit SHA. The gate re-runs after you; your claims count
for nothing until it passes.
