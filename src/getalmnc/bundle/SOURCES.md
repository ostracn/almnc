# Bundled skills and agents

The one plugin kept in this package, `almnc` (its skills and the inspector), is loaded into every session with
`--plugin-dir` (turn it off, with your own bundle, by `almnc config set bundle.enabled false`).
To install additional skills, use
`almnc skill add --bundle`, and they are kept in `<almnc home>/bundle/`, each
with a row in that folder's own `SOURCES.md`.

| Folder | From | Commit | Licence | Changed |
|---|---|---|---|---|
| `almnc` | written here | n/a | MIT | the `adopt` skill and the manifest |
| `almnc/skills/find-skills` | github.com/vercel-labs/skills (`skills/find-skills`) | 57217cf8 | MIT (its `LICENSE` kept beside it) | description leads with what it does; installs go through `adopt` instead of `npx skills add`; search kept |
| `almnc/agents/inspector.md` and `almnc/skills/pr-merge-review` | github.com/affaan-m/ECC | d2ef2680 | MIT | adapted for Almnc |
| `almnc/skills/error-handling` | github.com/affaan-m/ECC (via the owner's `crew-extra` and `crew-skills` bundles) | d2ef2680 | MIT | adapted for Almnc |
| review criteria folded into `almnc/agents/inspector.md` | ponytail plugin 5.3.3 (the owner's installed copy) | n/a | MIT | adopted and scanned SAFE; descriptions cut to what and when; session-mode, slash-command and level text removed; review checks memory first |
| `almnc/skills/{verification-loop,eval-harness}` | github.com/affaan-m/ECC (via the owner's `crew` and `crew-skills` bundles) | 4adeee67 | MIT | scanned (instructor CAUTION 46 for a read-only Bash list and a sample answer, the rest SAFE); safety boilerplate cut; skill links pointed at almnc skills; each names the almnc command it runs |
| `almnc/skills/pr-merge-review` (added sections) | github.com/affaan-m/ECC (`agents/{refactor-cleaner,code-architect,docs-lookup,build-error-resolver,commit-reviewer}.md`, `skills/{coding-standards,documentation-lookup,code-tour,security-review,issue-review,security-bounty-hunter,santa-method,production-audit}`, via the owner's bundles) and the owner's `security-audit` bundle | 4adeee67 | MIT | adapted for Almnc |
| `almnc/skills/benchmark` | github.com/affaan-m/ECC (`skills/benchmark`, via the owner's `crew-skills` bundle) | 4adeee67 | MIT | rewritten for standard-library Python timing; no npm, browser or hosted service |
| `almnc/skills/better-writing` | github.com/jakubkrehel/skills (`better-writing`, via the owner's `interfaces` bundle) | a72290d1 | MIT | rewritten for docs, comments, commits and reports; interface-copy parts dropped |
| `almnc/skills/git-workflow`, `almnc/skills/skill-comply` | github.com/affaan-m/ECC (via the owner's `crew-override` bundle) | 4adeee67 | MIT | rewritten, not copied: both scanned DO_NOT_INSTALL (git-workflow teaches force-push and hard reset; skill-comply ships scripts that write a stub binary and run paid sessions, and needs pyyaml). git-workflow now holds this repo's commit rules and puts destructive commands behind the owner's approval; skill-comply keeps only the method, measuring from memory first and running `almnc eval` only with approval; no scripts kept |
| `almnc/skills/{intent-driven-development,orch-pipeline,growth-log,data-throughput-accelerator,search-first,product-capability,rules-distill,iterative-retrieval}` | github.com/affaan-m/ECC (via the owner's `crew`, `crew-extra` and `crew-skills` bundles) | 4adeee67 | MIT | adapted for Almnc |
| `almnc/skills/orch-pipeline` | github.com/caldoai/skills (via the owner's `untangle` bundle) | f3cf4777 | MIT | adapted for Almnc |
| `almnc/skills/grilling` | github.com/mattpocock/skills (`skills/productivity/grilling`) | fe3b143d | MIT | adapted for Almnc |
| `almnc/skills/writing-plans` | github.com/obra/superpowers (`skills/writing-plans`) | 22f0b463 | MIT | rewired: header gains Out of scope; checklist items carry title, done-check, files, status and author and plans are append-only; plan written in the conversation; superpowers sub-skills, plan path, worktree skill and execution choice removed |
| `almnc/skills/decision-records` | github.com/addyosmani/agent-skills (`skills/documentation-and-adrs`) | e997ac5b | MIT | only the decision-record part kept; inline-comment, API, README and doc-drift sections dropped; stored in the conversation unless the repo has a convention |
