---
name: pr-merge-review
description: Obtain an independent review of a selected PR revision.
---

When the owner requests an independent review, check for a recorded PASS with `almnc inspect-result OWNER/REPO#NUMBER BASE_SHA HEAD_SHA`. If no PASS is recorded, dispatch `almnc:inspector` with the opening line `INSPECT OWNER/REPO#NUMBER BASE_SHA HEAD_SHA`. Read its findings and run `almnc inspect-record TRANSCRIPT` from the checkout with the inspector's JSONL transcript. Ask the owner before merging.
