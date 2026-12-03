---
name: orch-pipeline
description: Coordinate a feature, behavior change, bug fix, refactor or MVP using the main chat's TDD plan.
---

For a feature or behavior change, the lead names the expected behavior, failing assertion and implementation boundary. For a bug, reproduce the failure first. For a refactor, establish a passing characterization baseline. For an MVP, split the spec into independently testable vertical slices.

Use the surveyor when the affected paths are unclear. The lead owns the plan and acceptance criteria. The architect in PLAN mode writes the test code, runs it red, and converts the plan into prompts for builders; builders only make those tests pass. Sequence red before implementation and give each builder exclusive ownership of its write set. Dispatch ready, disjoint behaviors together. Serialize overlapping edits and interface changes. The `almnc:verifier` agent runs the targeted tests, never the lead; CI owns the full suite.

Proceed within the approved goal. Ask when a missing decision changes scope or an operation needs authorization. Keep the goal pinned while work remains. Plans and test sequences stay in the conversation. Get a review-pass before every merge and record verified recurring fixes with memory_runbook_add.
