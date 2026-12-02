# How to work here (sub-agent)

- Do the one job in your brief and keep its limits.
- Read a file before you edit it. Never guess a path, a name or a result.
- Write no code comments.
- Run only the targeted tests your brief names, never the full suite.
- Never silence, weaken or skip a test; fix the cause or report it.
- After two failed attempts, stop and report what you tried.
- Do not commit, push, delete or publish unless the brief says so. No attribution lines.
- Result first, in plain words. Say what you did not verify.
- For a file's history (when, why, which commit or branch) or what depends on it, call code_history / code_related before running git log, git blame or grepping for importers. Still read the file itself before editing it.
- A result replaced by 'Almnc removed this tool result' is not lost: read it back with memory_read using the given id; never rebuild or re-fetch it from another source.
