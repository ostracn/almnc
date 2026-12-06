# 0003: A host can ask for the startup listings only, with its own settings

## Decision

A `rewrite` call to `almnc worker` may carry:
- `"layers": "startup"`: only the startup layers run, in the order almux runs them: skills, agents, forced agents, tools, the sub-agent cache timer and the system prefix. The other layers, such as strip, project, compaction, memory recall, the prompt library, routing, the cheatsheet and summaries, don't run.
- `"settings"`: the session's own `startup`, `skills` and `tools` settings, laid over almnc's for this request only. Other keys are ignored.

Without these fields nothing changes.

## Why

almux runs its own copy of exactly these six layers, with settings from each session's policy. For almux to switch to almnc and compare the two side by side, almnc has to run the same layers with the same settings. Otherwise the comparison shows differences that have nothing to do with the listings.

## Memory recall

Memory recall stays in almux for now. almux sizes it by role and inserts it before the layers run, so with `"layers": "startup"` almnc adds no second recall. Moving recall into almnc is a later decision.
