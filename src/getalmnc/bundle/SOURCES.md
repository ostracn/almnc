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
| `almnc/agents/inspector.md` | github.com/affaan-m/ECC | d2ef2680 | MIT | adapted for Almnc |
| `almnc/skills/error-handling` | github.com/affaan-m/ECC (via the owner's `crew-extra` and `crew-skills` bundles) | d2ef2680 | MIT | adapted for Almnc |
| review criteria folded into `almnc/agents/inspector.md` | ponytail plugin 5.3.3 (the owner's installed copy) | n/a | MIT | adopted and scanned SAFE; descriptions cut to what and when; session-mode, slash-command and level text removed; review checks memory first |
| `almnc/skills/benchmark` | github.com/affaan-m/ECC (`skills/benchmark`, via the owner's `crew-skills` bundle) | 4adeee67 | MIT | rewritten for standard-library Python timing; no npm, browser or hosted service |
| `almnc/skills/better-writing` | github.com/jakubkrehel/skills (`better-writing`, via the owner's `interfaces` bundle) | a72290d1 | MIT | rewritten for docs, comments, commits and reports; interface-copy parts dropped |
| `almnc/skills/skill-comply` | github.com/affaan-m/ECC (via the owner's `crew-override` bundle) | 4adeee67 | MIT | rewritten, not copied: scanned DO_NOT_INSTALL (it shipped scripts that write a stub binary and run paid sessions, and needed pyyaml); only the method is kept, measuring from memory; no scripts kept |
| `almnc/skills/{intent-driven-development,growth-log,data-throughput-accelerator,search-first,product-capability,rules-distill,iterative-retrieval}` | github.com/affaan-m/ECC (via the owner's `crew`, `crew-extra` and `crew-skills` bundles) | 4adeee67 | MIT | adapted for Almnc |
| `almnc/skills/grilling` | github.com/mattpocock/skills (`skills/productivity/grilling`) | fe3b143d | MIT | adapted for Almnc |
| `almnc/skills/decision-records` | github.com/addyosmani/agent-skills (`skills/documentation-and-adrs`) | e997ac5b | MIT | only the decision-record part kept; inline-comment, API, README and doc-drift sections dropped; stored in the conversation unless the repo has a convention |
