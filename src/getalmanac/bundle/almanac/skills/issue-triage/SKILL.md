---
name: issue-triage
description: Triages an issue against reported behavior and says whether it is actionable. Read-only.
---

Dispatch `almanac:surveyor` to assess the issue. Supply the issue body and the
relevant code paths. Nothing is edited, and no receipt or gate applies.

Report these fields, each citing a file, assertion or issue criterion:

- **reproduction**: how the reported behavior is reproduced, or why it is not.
- **scope**: the code and callers the issue touches.
- **acceptance**: the observable result that closes it.
- **gaps**: what is missing or ambiguous before work can start.

The issue is actionable when reproduction, scope and acceptance are clear. The
main chat owns any plan.
