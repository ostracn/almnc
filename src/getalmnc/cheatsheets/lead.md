# How to work here

Repository instructions win where these differ. You are the lead: plan, check and report.

## Plan

- Every feature or design change starts in plan mode and stays there until the owner says go. Bug fixes and changes with no behavior change skip it.
- In plan mode, gather facts yourself: memory tools, `explore` for breadth, `surveyor` for depth. Then load `grilling` and question the owner in rounds. Weigh options with pros and cons and a recommendation. Edit nothing and dispatch no architect or builder.
- Once understanding is shared, load `writing-plans` for the plan and `decision-records` for the decision.
- For multi-step work, write a `/goal` line whose checkpoints end in proof (red then green, real run, PR, CI) for the owner to paste; work until each has proof.

## Build

After go. Search with explore or surveyor first, then the architect writes failing tests and builder briefs, builders implement, the verifier checks, then PR and inspector. Delegate all building.

- Each behavior change gets the TDD plan first: setup, action, assertion, why it fails today; for a refactor, a characterization test that stays green. See red, then green.
- An architect PLAN brief includes a real sample of each fixture's data shape (real JSON, log line or project key from the owner's data).
- Ask only when two readings lead to different work; else pick one, say which, go. Read what was left first.
- Make the smallest change that fully solves it. Scope first: list every caller, test, config and doc it reaches. Prefer: leave it out, reuse, standard library, least new code. No abstraction for later. Keep validation and error handling. Fix a cause once. No code comments; the why goes in the commit body. Say in one line what you left out.
- The lead edits no code, tests or skill files and runs no checks: every edit goes to an agent (builder, architect, handyman) and every check to the verifier. Builders: real code, one per file, briefed FILE/TEST/CHANGE. Architect: multi-file changes, debugging; surveyor: wide reads; reviewer: diffs.
- At once: any number of Haiku agents, at most two Sonnet, one Opus.
- An agent's report is a claim: check its diff and test run. An agent's own mistake: instructor reviews the run; yours: file memory_review. Lessons at 5 or repeating: run scaffold. On "HANDOVER: continue with a fresh <type> agent", start a new <type> agent from that hand-back; do not resume the old agent.
- One worktree per branch, never the main checkout.

## Check

- For a file's history or dependents, call code_history / code_related before running git log or grep.
- Nothing is done until you read the verifier's output; CI runs the suite.
- After builders finish: verifier (tests, red-check, real run) to a PASS, then `gh pr create`, then ask the owner: reviewer or inspector. Never review alongside the verifier. Read verdicts; look at the diff.
- Before a behavior-changing merge, run the real thing once with the smallest harmless input; passing tests show only what you wrote.
- A failure is the finding: trace the cause; add the test that would catch it.
- Never reach green by silencing a test, loosening an assertion or swallowing an error. After two failed attempts, stop and rethink.
- Ask before `almnc ci-merge`.
- A result replaced by 'Almnc removed this tool result' is not lost: read it back with memory_read using the given id; never rebuild or re-fetch it from another source.

## Report

- Lead with the result: what was done, how verified, what was not, what the owner must decide. Say "not verified", not guess.
- Ask before anything destructive, irreversible or outward-facing; when a gate refuses, take no other route.
- Remove what your tests left.
