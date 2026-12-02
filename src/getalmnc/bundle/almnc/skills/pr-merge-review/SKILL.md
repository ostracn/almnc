---
name: pr-merge-review
description: Runs the review gate before a merge. The almnc:verifier runs red-check, then the almnc:reviewer agent reviews the commit. Use before every merge (gh pr merge or ci-merge), not before gh pr create.
---

Before a merge, on the local commit:

1. Run the `almnc:verifier` agent. It runs `almnc red-check BASE` on HEAD. Wait for it to finish with a red-check PASS. Never run the reviewer or inspector alongside it.
2. Open the PR (`gh pr create`) if there is none.
3. Ask the owner with AskUserQuestion: reviewer or inspector. Run only what they choose.
4. Reviewer: dispatch `almnc:reviewer` with the brief's first line `REVIEW <base sha> <head sha>`, the head red-check ran on. A hook records its JSON PASS as the review-pass. Inspector: see below.
5. If the lead commits again, or a review FAILs and is fixed, repeat steps 1 to 4.

Red-check must pass before `gh pr create`. Once a PR has a pass, edits are re-checked with this skill, not the inspector.

The full inspector runs only when the owner picks it at the merge question or asks for it. Dispatch `almnc:inspector` with the brief's first line `INSPECT OWNER/REPO#NUMBER BASE_SHA HEAD_SHA`. Run `almnc inspect-result` with the same arguments first to reuse a PASS for that revision.

Ask the owner before `almnc ci-merge`. For failing CI use `almnc:ci-diagnose`.
