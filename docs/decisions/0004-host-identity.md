# 0004: Host pane identity

Status: superseded by 0005-layers-as-data.md (2026-12-08). Attempts, features and the `identity` table were removed; The `identity` table, attempt linking and verdict matching were removed; `rewrite` still copies `identity` onto the request record (`ctx.stats["identity"]`, src/getalmnc/worker.py) and saves nothing else. Kept as history.

A `rewrite` call to `almnc worker` may carry `identity`, the pane that sent the request:

    {"role": "builder", "session": "s2", "parent": "s1", "lead": "s1", "feature": "login-pool", "attempt": 2,
     "profile": "default", "project": "C:/repo", "config_home": "C:/home"}

almnc keeps the string fields it knows and `attempt` when it is a positive integer, and ignores an identity without
`session`. It is added to the request's record (`identity`) and saved in the `identity` table of almnc.db.

- A child pane (its `lead` is another session) with a `feature` files its edits and its sub-agents' build records
  under the attempt for that feature, the lead's session and `attempt` (column `try`), not under its own
  `lead edits`.
- A verdict filed from a session with a saved identity matches the open attempts of its `feature` and `attempt`.
  When none is open it falls back to the session, then the project, as before.

Without `identity` nothing changes.
