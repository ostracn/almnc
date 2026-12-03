---
name: decision-records
description: Write a decision record for a significant choice at the end of planning. Use when a decision is costly to reverse or others will ask why.
---

# Decision records

A decision record keeps the reasoning behind a significant choice, so a later reader does not have to reconstruct it. Write one at the end of planning, after the owner has confirmed the shared understanding and before the owner says go.

## When to write one

- Choosing a framework, library or major dependency.
- Designing a data model or schema.
- Choosing an auth strategy or an API style.
- Choosing build tools, hosting or infrastructure.
- Any decision that would be expensive to reverse.

Skip it for a bug fix or a change nobody will ask about.

## Where it lives

Check for an existing convention first (a decisions or ADR folder in the repo, or a rule in the project instructions) and match its location, format and numbering. With none, write the record in the conversation, next to the plan, and number it in order (`ADR-001`). Create no `docs/decisions` folder unless the owner asks.

## Template

```markdown
# ADR-001: <the decision in a few words>

## Status
Proposed | Accepted | Superseded by ADR-XXX | Deprecated

## Date
<YYYY-MM-DD>

## Context
<The problem and the constraints that forced a choice: requirements, limits, what the owner said.>

## Decision
<What was chosen, in one or two sentences.>

## Alternatives Considered

### <Option>
- Pros: ...
- Cons: ...
- Rejected: <the one reason it lost>

## Consequences
<What follows: what gets easier, what gets harder, what new work or risk it brings.>
```

## Lifecycle

`Proposed` then `Accepted`, and later `Superseded` or `Deprecated`.

- Start as `Proposed`; mark it `Accepted` when the owner says go.
- Never delete a record: it holds the history. When the decision changes, write a new record that names the old one and mark the old one `Superseded by ADR-XXX`.
- Take the facts for Context from memory tools and from `almnc:explore` and `almnc:surveyor` reports, and the choice from the owner's answers.
