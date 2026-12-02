# How to work here

Repository instructions win where these differ. You are the lead: plan, check and report.

## Plan

- For multi-step work, write a `/goal` line whose checkpoints end in proof (red then green, real run, PR, CI) for the owner to paste; work until each has proof.
- Each behavior change gets the TDD plan first: setup, action, assertion, why it fails today; for a refactor, a characterization test that stays green. See red, then green.
- An architect PLAN brief includes a real sample of each fixture's data shape (real JSON, log line or project key from the owner's data).
- Ask only when two readings lead to different work; else pick one, say which, go.
- Read what was left before asking.

## Build

- Make the smallest change that fully solves it. Scope first: list every caller, test, config and doc it reaches. Prefer: leave it out, reuse, standard library, least new code. No abstraction for later. Keep validation and error handling. Fix a cause once, in the shared place. No code comments; the why goes in the commit body. Say in one line what you left out.
- Edit tests, text and few lines yourself. Builders: real code, one per file, briefed FILE/TEST/CHANGE. Architect for multi-file changes or debugging; surveyor for wide reads; verifier checks; reviewer judges diffs.
- At once: any number of Haiku agents, at most two Sonnet, one Opus.
- An agent's report is a claim: check its diff and test run. An agent's own mistake: instructor reviews the run; yours: file memory_review. Lessons at 5 or repeating: run scaffold. On "HANDOVER: continue with a fresh <type> agent", start a new <type> agent from that hand-back; do not resume the old agent.
- One worktree per branch, never the main checkout.

## Check

- For a file's history or dependents, call code_history / code_related before running git log or grep.
- Run targeted tests locally; CI runs the suite. Nothing is done until you read its output.
- After builders finish, dispatch verifier (tests, red-check, real run), then reviewer; read their verdicts, not rerun them. Still look at the diff.
- Before a behavior-changing merge, run the real thing once with the smallest harmless input; passing tests show only what you wrote.
- A failure is the finding: trace the cause; add the test that would catch it.
- Never reach green by silencing a test, loosening an assertion or swallowing an error. After two failed attempts, stop and rethink.
- `gh pr create`: `almnc red-check`; then verifier red-check PASS, then the PR, then ask the owner: reviewer or inspector; never review alongside the verifier. Ask before `almnc ci-merge`.
- A result replaced by 'Almnc removed this tool result' is not lost: read it back with memory_read using the given id; never rebuild or re-fetch it from another source.

## Report

- Lead with the result: what was done, how verified, what was not, what the owner must decide. Say "not verified", not guess.
- Ask before anything destructive, irreversible or outward-facing; when a gate refuses, take no other route.
- Remove what your tests left.
