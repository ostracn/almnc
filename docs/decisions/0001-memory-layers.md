# 0001: Memory layers, and promotion only on a passing review

Date: 2026-12-04. Status: superseded by 0005-layers-as-data.md (2026-12-08). The build, review and promotion layers, `memory_review` and roles described below no longer exist; the store drops their tables at start. Kept as history.

## Problem

Sub-agent work was written into the same `node` table as the owner's conversations as soon as the sub-agent answered.
It was only marked `review = 'pending'`. Recall for a sub-agent searched it anyway (`roots=not sub`), and any lead
could sign it off with `memory_review` without running anything. Broken or unfinished work therefore came back into
later conversations as if it were known to be good, and builders kept building on it.

## Decision

almnc.db holds four layers. Each layer is its own tables.

| Layer | Tables | Written by |
|---|---|---|
| memory | `convo`, `node`, `detail`, `fact` and their FTS tables, for rows with `parent = 0` | the main thread |
| work | the same tables, for rows with `parent != 0`, plus `workedit` | promotion only |
| build | `attempt`, `buildconvo`, `buildnode`, `buildnode_fts`, `builddetail`, `buildedit` | sub-agents and main-thread edits |
| review | `review`, `reviewrun`, `moved` | the inspector's verdict |

- Every sub-agent exchange goes to **build**. It is never summarized, embedded or fact-extracted there, so no model
  calls are spent on work that may be dropped.
- Promotion happens when the inspector records a **PASS** for a full commit SHA. One transaction copies each build
  exchange of the matching attempts into work, records `old id -> new id` in `moved` (so an id printed earlier still
  reads), copies `buildedit` into `workedit`, and deletes the build rows. Summaries and embeddings then run on the
  promoted rows as they do for any other row.
- An attempt matches a verdict when it belongs to the inspector's session and its edited files meet the PR's changed
  files. If no attempt in the session edited any file, every open attempt in the session matches.
- A **FAIL** adds a strike to each matching attempt. At 3 strikes the attempt is dropped: its build rows go, and its
  review rows stay. At 6 strikes across one feature (in one session, with the same first line of the brief), the
  feature is marked `handoff`: it needs the owner.
- A fresh builder for a dropped feature is given the reviewer's failing runs (command, exit code, output) and one line
  per failed attempt. It is not given the reviewer's theories or the old builder's reasoning.
- An inspector verdict must carry `runs`: the commands it ran, with their exit codes and output. A verdict without
  any runs is refused.
- Who sees what comes from the role: `ALMNC_ROLE` (`lead`, `builder` or `reviewer`) when it is set. Otherwise the
  main thread is the lead, the inspector is the reviewer, and any other sub-agent is a builder.

| Role | memory | work | build | review |
|---|---|---|---|---|
| lead | yes | yes | open attempts, tagged unproven | yes |
| builder | yes | yes | no | failing runs for its feature, once an earlier attempt was dropped |
| reviewer | yes | no | no | no |

- `memory_review` no longer signs work off. It records the lead's note in the review layer, and only an inspector
  PASS promotes.
- The code memory (`codeedit`, `codesync`, `coderel`, `codepurpose`, the `code_history` and `code_related` tools, and
  `kind: "code"` search) is removed. In past conversations it was never used as intended, and `code_related` returned
  no links. Its one real use, knowing which files an agent edited, now lives in `buildedit` and `workedit`.

## Boundary with almux

almnc stores attempts, strikes, failing runs and verdicts, and exposes them. Starting a fresh builder on a new branch
after the third strike, and handing the work to the owner after the sixth, are almux's job, because only almux hosts
workers.

## Consequences

- Existing `pending` sub-agent conversations are moved to build on upgrade (`memory_version` 4). Ones already
  `reviewed` stay in work.
- Lessons now come from inspector verdicts: PASS notes on promoted work, and FAIL findings from the review layer.
- `node.id` values for work change on promotion. `moved` keeps the earlier ids readable through `memory_read`.
