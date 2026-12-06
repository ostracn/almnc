# 0002: A host passes its profile and role; almnc keeps the usage

## Decision

A host such as almux sends `profile` and `role` on each `rewrite` call to `almnc worker`. almnc scopes the startup listings by them and keeps the usage history in its own store. almnc never reads the host's database.

## Why

The startup layers decide what to shorten from recent usage. almux records that usage per profile and role. almnc recorded it per project only, from the `library` table built from imported conversations. Reading almux's `startup_usage` table directly would tie almnc to almux's internal format. Passing two names keeps the interface small.

## What changes

1. **Protocol.** `rewrite` accepts `role` next to `profile`. Both become `ctx.profile` and `ctx.role` before any layer runs.
2. **Usage table.** `host_usage(profile, role, project, agent, kind, lane, name, updated)` in almnc.db. After each rewrite that has a profile and is part of a conversation thread, every tool use in the request is recorded: the tool, and the skill or agent type it names. A row is written once (insert or ignore), so a lane counts as recent from when it first used a name. These are almux's rules.
3. **`library.recently_used`.** With a scope, it counts the last N lanes of `host_usage` for that profile, role, project, agent type and kind. Without one, it reads `library` exactly as before, so `almnc serve` is unchanged.
4. **Cache keys.** The per-day snapshots (`_daily`) include profile and role when they are set, so one profile's pins never show in another profile's listing.
5. **Project key.** With a profile, usage and the per-day snapshots are keyed on the request's working directory, as almux keys them, not on almnc's project key. So two worktrees of one repo stay separate, as they do in almux.

## Not decided here

These block the side-by-side comparison in almux, not this change:
- whether a `rewrite` call carries the session's own rewrite settings (almux merges `policy.rewrite` over its defaults; almnc uses its global config)
- that almnc runs more layers than almux's copy (strip, library, sysprefix)
- memory recall: almux's worker inserts its own recall, sized by role

## Removal

almux keeps its own copy until the almnc path has run side by side and agreed.
