---
name: inspect
description: Dispatches the independent inspector for a selected PR, CI failure or issue. Honors explicit review, ship, two-pass, ci and issue modes.
argument-hint: "[ship|review|two-pass|ci|issue] [target]"
---

The main chat coordinates. Delegate the judgment to `almanac:inspector` with
its configured model. Honor the owner's explicit mode. With no explicit mode,
use review for a requested review, ci for a failing job, issue for triage, or
ship for authorized delivery that calls for independent inspection. Use two-pass
only when requested. A routine PR with passing CI needs no automatic inspector.
Select an independent review at the final PR when changes touch permissions,
data loss, migrations or cross-component behavior. Builder completions and
intermediate commits never trigger an inspection.

Resolve the target to OWNER/REPO#NUMBER. For a branch use its open PR; for an
authorized new delivery, push and open the PR first. Read its actual base and
head OIDs and the diff between those revisions. For issue use a dash for both
OIDs. Identify any conflict between the local checkout and PR contents before
using local files as evidence.

Send a fresh inspector this first line followed by the goal, constraints and
evidence packet. Supply actual diffs, tests, commit messages and check results
for code modes, failing job logs for ci, or the issue body for issue.

    INSPECT MODE OWNER/REPO#NUMBER BASE_SHA HEAD_SHA PASS_KIND

Use `primary` for PASS_KIND. For two-pass, obtain a passing primary report
first, then send a different inspector the first report plus the same packet
with PASS_KIND `challenge`. Each report must satisfy its mode's evidence
contract. A BLOCKED or FAIL names the missing evidence or work. The main chat
owns any new TDD plan, and the planner splits it into builder prompts.

For code reviews, run `almanac inspect-result MODE OWNER/REPO#NUMBER BASE_SHA HEAD_SHA`
before dispatch to reuse a passing report for that exact target, mode and
revision. Read the returned evidence. Run it again after dispatch. A nonzero
result blocks a passing verdict and shipment. Refresh base and head from GitHub
before using a report. Recheck current CI even when reusing a review.
For ci and issue always obtain a fresh diagnosis and report it to the owner.

Review, ci and issue finish with the report. For authorized ship or two-pass,
run `almanac inspect-merge MODE OWNER/REPO#NUMBER`. It checks the current PR revisions, validated evidence and green checks before issuing a pinned merge commit.
An explicit request to review only ends with the report.
