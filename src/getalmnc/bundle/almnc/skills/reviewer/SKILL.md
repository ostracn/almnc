---
name: reviewer
description: Runs a short code review of a local commit or PR diff through the almnc:verifier and almnc:reviewer agents. Use it before every gh pr create, gh pr merge or almnc inspect-merge, even when the full inspector was declined.
---

Dispatch the `almnc:verifier` agent, then the `almnc:reviewer` agent, on the
local commit before the push. The verifier runs the targeted tests, `almnc
red-check <base sha>` (returns 1 when the new tests do not prove the fix) and
the real run. The reviewer reads the actual diff between the base and HEAD and
checks:

- correctness of the changed logic
- edge cases and bad input
- error paths: nothing swallowed, nothing failing silently
- missing or weak tests for the changed behavior
- what could break for other callers of the changed code

Read their verdicts. Each finding names its file and line and its consequence.
Any FAIL, from either agent, means fix it and re-run that agent on the new diff
before merging.

On a PASS from both, the lead runs `almnc review-pass`, which records HEAD; the
guard blocks `gh pr create` until the current HEAD has that record. Then the lead
pushes, runs `gh pr create`, and runs `almnc ci-merge PR SHA` in the background;
on red, diagnose.

The full inspector is separate. `almnc:inspector` runs only when the owner
asks for it, with the line `INSPECT OWNER/REPO#NUMBER BASE_SHA HEAD_SHA` first
in its brief. Its report must hold behavior, tests, risks, findings, commits
and checks. Before dispatch, run `almnc inspect-result OWNER/REPO#NUMBER
BASE_SHA HEAD_SHA` to reuse a passing report for that exact revision; run it
again after. For failing CI use `almnc:ci-diagnose`, for an issue use
`almnc:issue-triage`.

When the owner authorizes delivery, run `almnc inspect-merge
OWNER/REPO#NUMBER`. It checks the inspector's saved PASS for the current head,
that the PR is open and that all checks pass, then merges pinned to that head.
