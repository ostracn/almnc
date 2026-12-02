---
name: pr-merge-review
description: Runs the review gate before a merge. The almnc:verifier runs red-check, then the almnc:reviewer agent reviews the commit. Use before every merge (gh pr merge, almnc inspect-merge or ci-merge), not before gh pr create.
---

Before a merge, on the local commit:

1. Run the `almnc:verifier` agent. It runs `almnc red-check BASE` on HEAD.
2. Run `almnc review-count HEAD`. 0 -> dispatch the reviewer; the dispatch raises a permission prompt where the owner allows it or picks the inspector. 1 -> no question: choose yourself, the inspector for a new feature or many files edited, else the reviewer. A FAIL counts as 1 but merge needs a PASS on the exact head, so fix findings and re-review; commits touching only files named in findings keep the count at 1, any other commit resets it to 0. The inspector is always allowed when the owner asks.
3. Dispatch the `almnc:reviewer` agent with the brief's first line `REVIEW <base sha> <head sha>`. The head must be the commit red-check ran on.
4. A hook records the reviewer's JSON PASS as the review-pass. The lead runs no command.
5. If the lead commits again, repeat steps 1 to 3. A FAIL means fix it, then repeat steps 1 to 3.

Red-check must pass before `gh pr create`. Once a PR has a pass, edits are re-checked with this skill, not the inspector.

The full inspector runs only when the owner picks it at the merge question or asks for it. Dispatch `almnc:inspector` with the brief's first line `INSPECT OWNER/REPO#NUMBER BASE_SHA HEAD_SHA`. Run `almnc inspect-result` with the same arguments first to reuse a PASS for that revision. When the owner authorizes delivery, `almnc inspect-merge OWNER/REPO#NUMBER` merges pinned to the passed head.

Ask the owner before `almnc ci-merge`. For failing CI use `almnc:ci-diagnose`.
