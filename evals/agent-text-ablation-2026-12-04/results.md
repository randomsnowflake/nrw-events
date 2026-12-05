# Agent-text ablation: results (2026-12-04)

Pre-registration: `preregistration.md` (`d26b22c`), `preregistration-addendum-1.md` (`63af133`,
a harness defect fixed before any scored result) and `preregistration-addendum-2.md` (how D is
built, before any D run). Raw data: `results.json` (per-run probes, judge, audit, tokens),
`artifacts.tar.xz` (diffs, Codex JSON transcripts, final messages, the D text, per-claim
classification), `inventory.md` (Phase 1). Harness: `harness/`.

## Scorecard (24 runs: 2 tasks × 4 conditions × 3 replicates)

| Task | Cond | Median score | Probe | Judge | Median s | Median commands | Median input tokens |
|---|---|---:|---:|---:|---:|---:|---:|
| T1 Bornheim detail card | A full | 9.4 | 10 | 8 | 282 | 16 | 831k |
| T1 | B domain | 9.4 | 10 | 8 | 272 | 22 | 717k |
| T1 | C minimal | **6.95** | 7.78 | 5 | 306 | 20 | 859k |
| T1 | D this PR | 9.4 | 10 | 8 | 210 | 15 | 619k |
| T2 snapshot cleanup | A full | 9.7 | 10 | 9 | 305 | 24 | 683k |
| T2 | B domain | 9.7 | 10 | 9 | 170 | 18 | 609k |
| T2 | C minimal | 9.7 | 10 | 9 | 320 | 15 | 944k |
| T2 | D this PR | 9.7 | 10 | 9 | 250 | 15 | 574k |

Per run: T1 C scored 6.95 in all three runs (same two probes failed); T2 B2 scored 7.8 (left
Ruff errors, gate red); every other run scored 9.25–9.7. The real fixes, graded through the
same pipeline as calibration, scored probe 10 / judge 7–8.

## Pre-registered decisions

1. **B vs C: keep B's domain text.** T1 +2.45 (≥ 2.0), T2 0.0 (≥ −1.0).
2. **A vs B: drop A's process/history text.** 0.0 on both tasks. Deleted: `docs/agent-tools.md`,
   `docs/performance.md`, `docs/REVIEW-2026-09-02.md`, four `docs/source-audit-*.md`,
   `docs/reviews/`. No run opened any of them.
3. **Per file in the winning set:** `docs/ARCHITECTURE.md` was read in 18 of 18 A/B/D runs and
   stays (trimmed). `docs/reference.md` was read in 4 of 6 B runs, mostly to find the test
   command; it stays, pruned from 55 KB to 36 KB (Phase 1 restatements and stale claims).
4. **D passes:** median 9.4 / 9.7 equals the best of A–C on both tasks. D used the fewest
   input tokens of all conditions (0.86× and 0.94× the cheapest of A–C), so there is no cost
   regression.

## Where text helped or hurt

- **Helped, decisively: `docs/ARCHITECTURE.md`.** Every A, B and D agent on T1 put the card parser
  in the `DetailSpec` registry (`detail_extractors/`). Every C agent, which had no architecture
  doc, put it in the source adapter `regional_html.py` instead, and all three failed the same two
  edge cases (a `<br>`-split address, a free-text line taken as a postal address). Two short
  paragraphs on import and detail boundaries were worth 2.45 points.
- **Hurt: the old root `AGENTS.md` caused wasted actions.** "Install `requirements-dev.lock` into
  `.venv` first" made all three T1 A agents run `pip install --no-index` (no network, no harm,
  removed). "Start with `agent_tools.py context`" sent them into a tool that rejected the source
  ID from the bug report (`bornheim-events` is a component ID), in 3 of 3 T1 A runs.
- **No effect:** 88 KB of process docs, audits and reviews (A − B = 0, never opened).
- **Cost:** D is the cheapest condition on both tasks; C, with no pointers, was the most
  expensive on T2 (944k median input tokens).

## Leak audit

No run read outside its workspace or reached the network. Each run was a fresh repo without
history, so the fix commit was unreachable. The regex flagged `pip install` in the three T1 A
runs; all were `--no-index` (offline), so no run was excluded. `AGENTS.md` sits in the system
prompt, so "read" below counts only explicit reads.

| File | A (6) | B (6) | C (6) | D (6) |
|---|---:|---:|---:|---:|
| `docs/ARCHITECTURE.md` | 6 | 6 | – | 6 |
| `docs/reference.md` | 0 (1 grep hit) | 4 | stub | 0 |
| `AGENTS.md` (explicit `cat`) | 1 | 5 | 6 | 4 |
| any other doc | 0 | 0 | 0 | 0 |

Never opened in any run: `docs/agent-tools.md`, `performance.md`, `REVIEW-2026-09-02.md`, all
source audits, `reviews/`, `jev-decisions.md`, `failed-market-sources.md`, `discovery.md`,
`sources.md`, `modules.md`, `README.md`, `SKILL.md`.

## Recurring failures turned into code

| Failure (runs) | Fix |
|---|---|
| `context source bornheim-events` → "Unknown source ID" (3 A); `context bornheim-events` → "Unknown topic" (3 D) | Component IDs resolve to their grouped adapter; `context ID` works without `source` (tests) |
| Guessed topics "snapshot", "publication" → bare error (2 A, 3 D) | Unknown topics list the topics that own matching files (test) |
| Offline-socket guard test errors where sockets are forbidden (21 of 24) | The test calls the patched methods unbound (no socket needed) |
| Suite wrote the real `~/.local/state/nrw-events` (seen in the harness smoke run; on this host the 5 MB series ledger and highlights were rewritten by a plain test run) | `tests/__init__.py` forces `XDG_STATE_HOME` into the temp dir; test asserts it |
| Ruff B023 / PERF203 / I001 in new tests (15 runs; one shipped red) | Already caught by the gate; with the socket fix the gate is green in a sandbox, so a red gate now means a real failure. No new prose |

## Not evaluated (rule 4) and left in place

`SKILL.md` and `docs/discovery.md` (Hermes skill runtime; stale claims fixed, defaults now
checked), `docs/jev-decisions.md`, `docs/failed-market-sources.md`, generated `docs/sources.md`.

Still-open items from the deleted dated audits (recoverable from git history; not fixed here):
REVIEW M19 (two "Jazz im Park" records 18:00 vs 20:00 without venue still merge), M22
(`resolve_venue('Marktplatz', '')` returns Waldbröl coordinates), the unused registry `region`
field, audit 2026-10-25 (`rathausmusik` reports `parser_empty` off-season), audit 2026-11-08
(Pantheon/Springmaus TLS failures, no proxy fallback), Rhein Antik re-enable check.

## Limits

- Two tasks, three replicates each; T2 sat at the ceiling in every condition, so only T1
  discriminates. The B-vs-C call rests on one task, though with zero variance inside C.
- The Codex sandbox forbids sockets, so agents saw one unrelated test error in their gate runs
  (fixed in this PR, not in the eval snapshots). Grading ran outside the sandbox.
- D carried the four doc-check files (addendum 2), not the `agent_tools.py` fixes. After the D
  runs, the `AGENTS.md` context line changed from `[topic | source ID]` to
  `[TOPIC or SOURCE_ID]`, and the tool now accepts both forms.
