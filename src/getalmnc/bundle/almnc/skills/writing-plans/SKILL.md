---
name: writing-plans
description: Write a task-by-task plan for a multi-step change after the owner confirms the design. Use in plan mode, before any building.
---

# Writing plans

Write the plan for an engineer who has not seen this codebase or this conversation. They write idiomatic code once they know the exact interface and the exact test. What they cannot know is what was decided: which files, names and signatures, which values, and which tests prove each task. Document those. Tasks are small, test-first and committed often.

Planning is read-only. The plan is written in the conversation; no architect, builder or edit starts until the owner says go. Use it after `grilling` has reached a shared understanding. Write the decision with `decision-records`.

## Scope check

If the work covers several independent subsystems, split it into one plan per subsystem. Each plan must produce working, testable software on its own.

## File structure

Before the tasks, list the files to create or change and what each is responsible for. Follow the patterns already in the codebase; find them with `code_related` and an `almnc:explore` or `almnc:surveyor` report. Files that change together live together; split by responsibility.

## Task size

A task is the smallest unit that carries its own test cycle and is worth a separate review. Fold setup, config and docs into the task that needs them. Split only where a reviewer could reject one task and approve its neighbour. Each task ends with something independently testable.

## Plan header

Every plan starts with this:

```markdown
# <Feature name> plan

**Goal:** <one sentence>

**Architecture:** <two or three sentences on the approach>

## Global Constraints

<The project-wide requirements, one line each, with exact values: version floors, dependency limits, naming and copy rules, the owner's rules.>

## Review Focus

<Up to five inputs or failure modes the design implies but no task's tests cover, most likely first, each with the behavior a reasonable person expects. Add the test that pins each one to the task that owns the code.>

## Out of scope

<What was left out on purpose.>
```

## Task structure

```markdown
### Task N: <component>

**Files:**
- Create: `exact/path/file.py`
- Modify: `exact/path/existing.py:123-145`
- Test: `tests/test_file.py`

**Interfaces:**
- Consumes: <what this task uses from earlier tasks, with exact signatures>
- Produces: <what later tasks rely on: names, parameter and return types>

- [ ] **Step 1: Write the failing test** (`test_name`, with its assertions)
  Done when: the test fails with <the expected message>.
- [ ] **Step 2: Implement `function(arg: Type) -> Result` in `exact/path/file.py`**
  Done when: `python -m unittest tests.test_file.FileTest.test_name` passes.
- [ ] **Step 3: Commit**
  Done when: the commit exists on the branch; name its SHA.
```

A task's implementer sees only their own task, so the Interfaces block is how they learn the names neighbouring tasks use.

## What a step holds

A step is done when the implementer can write exactly one reasonable thing from it, no more.

- A test step: the test's name and its assertions, with the exact values.
- A code step: the signature, the file and any pinned values. The implementer writes the body; give one only for an algorithm the signature and tests do not decide.
- A verification step: the command and the output that means it passed.
- A reference to another task: use that task's Interfaces block; do not repeat its code.

A plan longer than the code it describes has written the code. A line that decides nothing ("handle edge cases", "add validation") is the opposite failure.

## The checklist

Every task and step is a checklist item. Each item states:

- **Title**: what it is.
- **Done-check**: the evidence that closes it: a commit SHA, a verifier or inspector record, or a CI run.
- **Files**: the paths it touches.
- **Status**: open, done, stale or blocked.
- **Author**: the agent type and thread that wrote it.

Plans are append-only. Never remove an item. To replace one, mark the old item stale and add a new item that names what it replaces. Mark an item done only when its done-check evidence exists, not when someone says it is.

## Self-review

After writing the plan, check it against the design with fresh eyes. This is your own check, not a dispatch.

1. **Coverage**: each requirement points to a task. List any gap.
2. **Step scan**: each step lets the implementer write exactly one thing. Fix steps that decide nothing and steps that carry a function body the signature already decides.
3. **Consistency**: names and signatures in later tasks match those defined earlier.
4. **Review Focus**: each listed failure mode has a test in a task.
5. **Proportion**: a plan several times longer than the design is a transcript; cut bodies back to signatures, test names and assertions.

Fix what you find and move on.

## Handoff

Show the plan to the owner and ask whether it captures what they want. Wait for go. After go, the build phase runs from the plan: the architect writes the failing tests and builder briefs, builders implement, the verifier checks, then PR and inspector.
