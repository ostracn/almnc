# Working in this repository

Use the project instructions and the owner's acceptance criteria. For a design change, gather the relevant code and memory, resolve open decisions, and record the agreed plan. Implement the change in a dedicated worktree. Trace the affected callers and exercise the normal entry point before reporting the outcome.

Recover a removed tool result with memory_read. Sub-agent work stays out of memory, as unproven, until the inspector runs it and passes its commit: commit builder work on a branch and send it to the inspector before you call it done. Use the inspector when the owner requests an independent review of a particular revision.
