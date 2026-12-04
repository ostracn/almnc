---
name: skill-comply
description: Measure whether a skill, rule or agent definition is actually followed, from past conversations; use to check that agents follow what they were given, or after changing such a file.
---

Check what happened, not what the file says should happen, by reading past work.

Targets: a skill (`SKILL.md`), a rule (a `.md` of mandatory steps), or an agent
definition (here the question is only whether it gets invoked when expected).

## 1. Write the spec

- Read the target file in full.
- List the expected steps in order, 3 to 8, each one observable.
- For each step write the tool call that shows it happened, for example
  `Bash` running a build, `Edit` on the named source file, or a
  `Task` call naming the agent.
- Mark steps the file calls optional. Do not count them as skipped.
- Show the spec to the owner before going on. A wrong spec makes every
  later number wrong.

## 2. Evidence from past work

- `memory_search` for conversations where the skill or agent was used: its
  name, a phrase from its output, or the agent name. Try more than one word and
  `project: "all"` if the first search is empty.
- `memory_read` with `full=true` for each hit, to get its tool calls. Skip
  conversations where the target was not triggered; say how many.
- Check each conversation against the spec, by rule and not by judgment:
  - followed: the step's tool call is present, after the steps before it;
  - out of order: present, but before a step that should come first;
  - skipped: absent from the whole conversation.
- Match on tool name, command text and file path only. Never quote or
  paraphrase user text in the report; refer to conversations by id.
- Under 5 usable conversations, say the sample is too small to trust.

## 3. Report

A table per spec step:

| Step | Followed | Out of order | Skipped |
|---|---|---|---|

- Counts per step, then the compliance rate: conversations that
  followed every required step in order, over those where the target applied.
- List which conversation ids fall in each column.
- Name the worst step (lowest followed count).
- Give the smallest wording change to the target that would fix it: one
  sentence moved, an ambiguous verb made exact, or a step given a check it can
  be seen by. Do not edit the target unless asked.

State what you did not measure: steps with no visible tool call, and cases
where the target never triggered.
