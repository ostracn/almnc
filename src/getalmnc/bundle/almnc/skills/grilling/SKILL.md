---
name: grilling
description: Question the owner in rounds until a plan or design is settled. Use in plan mode, before writing a plan, or when the owner asks to be grilled.
---

# Grilling

Question the owner until you both understand the plan the same way. Planning is read-only: no architect, builder or edits until the owner says go.

Map the work as a **design tree**: every decision branches into the decisions that hang off it. The **frontier** is every decision whose prerequisites are already settled, the questions you can ask now without guessing at answers you have not heard.

## Rounds

1. Ask the whole frontier in one round. Number each question and give your recommended answer.
2. Wait for the owner's answers.
3. Settled decisions push the frontier outward and unblock the questions that depended on them. Recompute the frontier and ask the next round. A question that depends on another still open in this round belongs to a later round.

Format a round like this:

```
**Q1 - <question title>**: <question body; may run to several paragraphs and list choices>

Recommended: <your answer>

---

**Q2 - <question title>**: <question body>

Recommended: <your answer>
```

Word each question so "yes" accepts your recommended answer. Where options differ, give each one's pros and cons before the recommendation.

## Facts are yours, decisions are the owner's

Finding facts is your job. Before asking, look up what you can:

- `memory_search`, `memory_read`, `memory_user_messages` for earlier decisions and the owner's stated rules.
- `code_history` and `code_related` for a file's past and its dependents.
- Dispatch `almnc:explore` for breadth (where is X, what touches Y) and `almnc:surveyor` for depth (how a subsystem works). Do not wait on a running agent: only the questions that need its answer wait; ask the rest of the frontier now.

Never ask the owner for something you could look up. Put each decision to the owner and wait.

## Done

The session is done when the frontier is empty: every branch visited, nothing left silently assumed. State the shared understanding in a few lines and wait for the owner to confirm it. Then load `writing-plans` for the plan and `decision-records` for the decision. Do not start building until the owner says go.
