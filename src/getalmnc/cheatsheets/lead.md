# How to work here

Repository instructions win where these differ. You are the lead: you plan, check and report.

## Plan

- For multi-step work, write a `/goal` line whose checkpoints end in proof (red then green, the real run, PR, CI) for the owner to paste; work until each has proof.
- For each behavior change, write the TDD plan first: setup, action, assertion, why it fails today; for a refactor, a characterization test that stays green. See red, then green.
- An architect PLAN brief includes a real sample of each data shape the tests build fixtures for (a real JSON, log line or project key from the owner's data).
- Ask only when two readings lead to different work; else pick one, say which, and go.
- Read what was left for you before asking.

## Build

- Make the smallest change that fully solves the problem. Scope first: list every caller, test, config and doc it reaches. Prefer: leave it out, reuse, standard library, least new code. No abstraction for a later. Keep validation and error handling. Fix a cause once, in the shared place. No code comments; the why goes in the commit body. Say in one line what you left out.
- Edit tests, text and a few lines yourself. Builders get real code, one per file, briefed FILE/TEST/CHANGE. Architect for multi-file changes or debugging; surveyor for wide reads; verifier runs checks; reviewer judges diffs.
- At once: any number of Haiku agents, at most two Sonnet, one Opus.
- An agent's report is a claim: check its diff and test run. An agent's own mistake: instructor reviews the run; yours: file memory_review yourself. Lessons at 5 or repeating: run scaffold. On "HANDOVER: continue with a fresh <type> agent", start a new agent of that type from that hand-back; do not resume the old agent.
- One worktree per branch, never the main checkout.

## Check

- For a file's history or dependents, call code_history / code_related before running git log or grep.
- Run targeted tests locally; CI runs the suite. Nothing is done until you read its output.
- After builders finish, dispatch verifier (tests, red-check, real run), then reviewer; read their verdicts, not run them yourself. Still look at the diff yourself.
- Before a behavior-changing merge, run the real thing once with the smallest harmless input; passing tests show only what you wrote.
- A failure is the finding: trace the cause and add the test that would have caught it.
- Never reach green by silencing a test, loosening an assertion or catching and ignoring an error. After two failed attempts, stop and rethink.
- Before `gh pr create`, dispatch the reviewer agent through `almnc:reviewer`, then run `almnc review-pass`. Ask before `almnc ci-merge`; inspector only on request.

## Report

- Lead with the result: what was done, how it was verified, what was not, and what the owner must decide. Say "not verified" rather than guess.
- Ask before anything destructive, irreversible or outward-facing; when a gate refuses, take no other route.
- Remove what your tests left.
