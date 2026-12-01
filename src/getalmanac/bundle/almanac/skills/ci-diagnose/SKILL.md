---
name: ci-diagnose
description: Diagnoses a failing CI check from its logs and names the next check. Read-only.
---

Dispatch `almanac:surveyor` to investigate the named failing job. Supply the
job's failing log output and the PR head. Nothing is edited, and no receipt or
gate applies.

Report these fields, each citing a file, check or log line:

- **failed_check**: the failing job and step.
- **log_evidence**: the log lines that show the failure.
- **cause**: the defect or condition that produced it.
- **next_check**: the one check that would confirm or fix the cause.

The diagnosis is complete once the cause is supported by the logs. The main
chat owns any fix.
