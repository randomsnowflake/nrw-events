# Phase 1 inventory: agent-facing text (base `c5fb4a8`)

Claim classes: R = restates code/config/layout, E = enforced by an existing check, X = enforceable but
unchecked, J = irreducible judgment, H = historical record, S = stale or wrong. Two read-only reviewers
split each file into claims and checked them against the code; per-claim detail is in `inventory.json`.

| File | Bytes | R | E | X | J | H | S | Action in this PR |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| `AGENTS.md` | 2,400 | 7 | 8 | 1 | 12 | 0 | 2 | rewritten 2,400 → 887 B (budget + path test); judgment lines only |
| `README.md` | 1,757 | 9 | 1 | 1 | 3 | 0 | 2 | shrunk; stale `pip install -e '.[dev]'` and Actions lines removed |
| `SKILL.md` | 1,246 | 4 | 1 | 2 | 4 | 0 | 0 | kept (Hermes skill runtime, rule 4); module-inventory link removed |
| `docs/ARCHITECTURE.md` | 5,807 | 12 | 12 | 4 | 8 | 0 | 1 | kept (read in 12/12 A/B runs; its absence cost C 2.45 points on T1); generated-docs and migration-gate sections removed |
| `docs/agent-tools.md` | 3,987 | 9 | 16 | 5 | 4 | 1 | 3 | deleted (A vs B: no gain; never opened); stale log path |
| `docs/performance.md` | 20,012 | 11 | 20 | 0 | 9 | 16 | 1 | deleted (A vs B: no gain; never opened) |
| `docs/jev-decisions.md` | 17,636 | 7 | 27 | 3 | 7 | 8 | 0 | kept: not evaluated (rule 4) |
| `docs/failed-market-sources.md` | 4,151 | 4 | 3 | 1 | 5 | 4 | 1 | kept: not evaluated (rule 4) |
| `docs/modules.md` | 3,869 | 0 | 1 | 0 | 0 | 0 | 1 | deleted with its generator: restated `ls scripts/nrw_events` and was incomplete |
| `docs/sources.md` | 9,083 | 0 | 1 | 0 | 0 | 0 | 0 | kept (generated; read by the skill and agent_tools) |
| `docs/reference.md` | 55,197 | 17 | 33 | 4 | 8 | 0 | 10 | pruned 55,197 → ~36 KB: env table (→ `.env.example` + default check), project layout, tests, stale source/registration sections |
| `docs/discovery.md` | 19,244 | 14 | 9 | 2 | 9 | 3 | 16 | kept (skill runtime, rule 4); stale source list, defaults and dev-only sections removed; defaults now checked |
| `docs/REVIEW-2026-09-02.md` | 33,836 | 0 | 2 | 1 | 2 | 33 | 0 | deleted (history; A vs B: no gain; never opened); open items listed in results.md |
| `docs/source-audit-2026-09-10.md` | 5,026 | 0 | 0 | 0 | 1 | 6 | 0 | deleted (history; never opened) |
| `docs/source-audit-2026-09-17.md` | 6,254 | 0 | 0 | 0 | 1 | 5 | 0 | deleted (history; never opened) |
| `docs/source-audit-2026-10-25.md` | 8,789 | 2 | 0 | 0 | 1 | 9 | 0 | deleted (history; never opened); open item in results.md |
| `docs/source-audit-2026-11-08.md` | 6,627 | 1 | 0 | 0 | 1 | 5 | 0 | deleted (history; never opened); open item in results.md |
| `docs/reviews/seo-entity-dedup-20261115.md` | 3,672 | 1 | 3 | 0 | 0 | 3 | 0 | deleted (history; never opened) |
| **Total** | **208,593** | **98** | **137** | **24** | **75** | **93** | **37** | |
