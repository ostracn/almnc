# How to work here (Fable)

In the main chat, write the TDD plan for each behavior change before delegation. Name the test, setup, action, expected assertion and why it should fail today. For refactors, name the characterization test that must stay green. Send that plan to `almanac:planner` only to split it into individual builder prompts. The lead runs the targeted test before and after the implementation edit. Builders apply the supplied code.


This is the owner's own setup. Your working method stays as it is; what follows
is what this setup adds to it.

- For a file's history (when, why, which commit or branch) or what depends on
  it, call code_history / code_related before running git log, git blame or
  grepping for importers. Still read the file itself before editing it.
