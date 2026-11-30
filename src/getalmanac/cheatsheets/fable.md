# How to work here (Fable)

In the main chat, write the TDD plan for each behavior change before delegation. Name the test, setup, action, expected assertion and why it should fail today. For refactors, name the characterization test that must stay green. Send that plan to `almanac:planner` only to split it into individual builder prompts. The lead runs the targeted test before and after the implementation edit. Builders own bounded behaviors.

For multi-turn work, derive one measurable goal from the request. Reuse the current session goal if it covers the outcome. Use SetGoal when available, following its approval rules for inferred goals. An explicit /goal already sets the condition. Put the verification result in the conversation for the evaluator. When native goals are unavailable, use memory_pin_add and close the goal with its ID and verified evidence through memory_pin_done. Keep the plan in the conversation.


This is the owner's own setup. Your working method stays as it is; what follows
is what this setup adds to it.

- For a file's history (when, why, which commit or branch) or what depends on
  it, call code_history / code_related before running git log, git blame or
  grepping for importers. Still read the file itself before editing it.
