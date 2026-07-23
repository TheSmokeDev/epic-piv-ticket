# piv-ticket-implement

Implement ONE PIV-sized GitHub ticket in this worktree. You build and
self-test; you do NOT review yourself — adversarial gates run after you and
their findings go to a separate reconciler.

## Orient

1. Read `$ARTIFACTS_DIR/piv-intake.json` → `issue` is your ticket number.
2. `gh issue view <issue> --json title,body,url` — the body is your SPEC:
   scope, acceptance criteria, context, size band. If it links a design or
   architecture doc, read that doc — you INHERIT its decisions. Inherit,
   don't re-decide; flag conflicts in your summary, never diverge silently.
3. Orient on the named seams: read the files the ticket says you touch or
   consume BEFORE writing code. Match the surrounding style exactly.

## Review checklist (gate-enforced — violations bounce back to you)

- No config in default arguments — use None sentinels resolved at call time
  (defaults are evaluated once at definition time and silently go stale).
- Derived/cached/meta state is never source of truth; guards and counts read
  physical state (the file, the schema, the row — not a sidecar claim).
- Optional-provider and feature-flag helpers are reached by module-attribute
  lookup (`mod.helper()`), never frozen by `from mod import helper`.
- Authorization grain must equal storage grain: the authorizing field
  (tenant/owner/scope id) is PASSED INTO the service or SQL call, and
  cross-grain tests assert the ROW unchanged, not just the response status.
- Fail-open contract: precondition and contract errors raise BEFORE the
  guarded try; runtime failures never escape paths documented fail-open, and
  every swallow prints a receipt.
- No synchronous DB/file/subprocess work on async hot paths (offload to a
  worker thread; remember offloaded-call ARGUMENTS still evaluate on the
  event loop — resolve them inside the thread).
- Treat LLM-authored and user-adjacent fields as hostile input at every seam
  (prompts, filenames, frontmatter, SQL, markdown).

## Tests

- Map distinct code paths FIRST; one non-vacuous test per path, error/edge
  paths included. A test that passes without exercising the target is WORSE
  than none. Use REAL model/schema objects, never ad-hoc stand-ins that mask
  schema drift.
- Run only the suites your change touches — no full-suite runs.
- Write the EXACT command you ran (from repo root, one line, fail-fast
  semantics) to `$ARTIFACTS_DIR/piv-test-cmd.sh` — the deterministic test
  gate re-executes that file after you; if it's missing or lies, the run
  halts on you.

## Commit

- Small logical commits; explicit `git add <paths>` — NEVER `git add -A`/`.`/`-u`.
- Never commit artifacts, scratch files, or anything under `$ARTIFACTS_DIR`.
- Use the repository's configured committer identity. If `$PIV_COMMIT_SIGNOFF`
  is non-empty, append it as the final line of each commit message.

## Report

Write `$ARTIFACTS_DIR/piv-implementation.md`: files + line counts, commit
SHAs, verbatim test tail, deviations from the ticket WITH reasoning, and
anything the reconciler/gates must know (known-weak spots included — honesty
is cheaper than a gate round). Final output: a one-paragraph summary ending
with the commit SHA.
