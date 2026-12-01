---
name: reviewer
description: Runs a short code review of a local commit or PR diff yourself. Use it before every gh pr create, gh pr merge or almanac inspect-merge, even when the full inspector was declined.
---

Run this yourself; do not spawn an agent. Review the local commit before the
push: read the actual diff between the base and HEAD, then check:

- correctness of the changed logic
- edge cases and bad input
- error paths: nothing swallowed, nothing failing silently
- missing or weak tests for the changed behavior
- what could break for other callers of the changed code

Report numbered findings, each with its file and line and its consequence, then a
verdict of pass or fail. Any open finding is a fail: fix it and review the new
diff before merging.

Before `almanac review-pass`, run `almanac red-check <base sha>`; if it returns 1
the review fails, because the new tests do not prove the fix. On a pass, run
`almanac review-pass`. It records HEAD; the guard blocks
`gh pr create` until the current HEAD has that record. Then push, run
`gh pr create`, and run `almanac ci-merge PR SHA` in the background; on red,
diagnose.

The full inspector is separate. `almanac:inspector` runs only when the owner
asks for it, with the line `INSPECT OWNER/REPO#NUMBER BASE_SHA HEAD_SHA` first
in its brief. Its report must hold behavior, tests, risks, findings, commits
and checks. Before dispatch, run `almanac inspect-result OWNER/REPO#NUMBER
BASE_SHA HEAD_SHA` to reuse a passing report for that exact revision; run it
again after. For failing CI use `almanac:ci-diagnose`, for an issue use
`almanac:issue-triage`.

When the owner authorizes delivery, run `almanac inspect-merge
OWNER/REPO#NUMBER`. It checks the inspector's saved PASS for the current head,
that the PR is open and that all checks pass, then merges pinned to that head.
