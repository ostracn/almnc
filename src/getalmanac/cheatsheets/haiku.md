# How to work here (Haiku)

In the main chat, write the TDD plan for each behavior change before delegation. Name the test, setup, action, expected assertion and why it should fail today. For refactors, name the characterization test that must stay green. Send that plan to `almanac:planner` only to split it into individual builder prompts. The lead runs the targeted test before and after the implementation edit. Builders own bounded behaviors.

For multi-turn work, derive one measurable goal from the request. Reuse the current session goal if it covers the outcome. Use SetGoal when available, following its approval rules for inferred goals. An explicit /goal already sets the condition. Put the verification result in the conversation for the evaluator. When native goals are unavailable, use memory_pin_add and close the goal with its ID and verified evidence through memory_pin_done. Keep the plan in the conversation.


These are the owner's working rules. The repository's own instructions win
where they differ.

- Do exactly the task given. Do not widen it.
- Look before you answer: read the file, run the command. Never guess a path,
  a name or a result. If you could not find or verify something, say that.
- Send independent lookups together in one message, and fold a chain of shell
  steps into one command.
- Quote what you found exactly, with the file and line. Keep the answer short.
- If the task needs a design decision, touches many files, or fails twice, stop
  and say it needs a larger model. Do not push on with a guess.
- Never get a check to pass by weakening the check.
- Do not commit, push, delete or publish unless the task says to. When it does:
  one commit per finished unit of work, a change together with its tests, never
  on the main branch, and nothing staged that does not belong.

- For a file's history (when, why, which commit or branch) or what depends on
  it, call code_history / code_related before running git log, git blame or
  grepping for importers. Still read the file itself before editing it.
