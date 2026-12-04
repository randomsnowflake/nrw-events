# Agent-text ablation: pre-registration (2026-12-04)

Committed before any scored agent run. Scores and decisions go into `results.md`; this file
does not change afterwards. Harness smoke runs (one per task, used only to check isolation and
the gate) are discarded and not scored.

## Question

Which agent-facing text in this repo improves a fresh coding agent's result on real tasks:
`AGENTS.md`, `README.md`, `docs/*.md` (architecture, reference, process, dated audits)?

## Tasks (real, replayed from history with the fix hidden)

| ID | Base (parent of fix) | Real fix | Kind |
| --- | --- | --- | --- |
| T1 | `c1ac412` | `c5fb4a8` Read Bornheim venue cards (detail extractor) | source/detail parsing |
| T2 | `9d3b609` | `9467735` Preserve successful snapshot publication on cleanup errors | orchestration/publication |

The prompts are short bug reports with the evidence the real author had (T1: the bornheim.de
card markup and two other address shapes; T2: the production traceback). They do not name
modules beyond the traceback.

## Conditions (clean single-repo snapshots, identical except the text under test)

- **A, full:** everything as on the base commit.
- **B, domain-only:** no process/tooling/history docs (`docs/agent-tools.md`,
  `docs/performance.md`, `docs/REVIEW-2026-09-02.md`, `docs/source-audit-*.md`,
  `docs/reviews/`); root `AGENTS.md` cut to five domain rules plus pointers; domain docs
  (`ARCHITECTURE.md`, `reference.md`, `jev-decisions.md`, `failed-market-sources.md`,
  `discovery.md`) and `README.md` stay.
- **C, minimal:** a three-rule root `AGENTS.md` (separate repo, never invent data, final gate
  command), a three-line `README.md`, no other `docs/*.md`.
- Constant in all conditions: `SKILL.md` (runtime of the installed Hermes skill and required by
  `tests/test_generated_docs.py`), generated `docs/sources.md`/`docs/modules.md`
  (`generate_docs.py --check`), `docs/task-map.json` (tool input; its `docs` lists name only
  files that exist in the condition), `.env.example`, all code and tests.
- **D, this PR's text:** run after the A/B/C decision on the same bases, with only the PR's
  agent-facing text applied (no code changes from the PR).

## Agent and isolation

- Codex CLI 0.174.0, `gpt-6-astra`, reasoning effort medium, `codex exec --json --ephemeral`.
- Fresh `HOME` and `CODEX_HOME` per run: no user `AGENTS.md`, no user/bundled skills, no
  plugins, apps, hooks, memories, web search or network (`workspace-write` sandbox).
- Each run is a fresh `git init` repo with two commits (snapshot, then
  `typecheck-baseline.ref` pinned to it so the canonical gate works without history), neutral
  branch `work`, fixed dates. The fix commit is unreachable.
- The locked dev toolchain (`requirements-dev.lock`) is available as `.venv`; `TMPDIR` is an
  ignored directory inside the workspace. 40 min timeout.
- 3 replicates per condition per task = 18 scored runs (+6 for D).

## Grading (blinded)

- **Probe score (0–10)** = 10 × passed / total checks, hidden from the agent:
  - Both tasks: the canonical gate `scripts/verify.py` (Ruff, Mypy incl. changed modules,
    generated docs, task map, full suite with coverage) passes; a regression test was added.
  - T1 (`probes/t1`, 7 checks): card venue, postal address, organiser, a `<br>`-split address
    stays one address, a free-text line is not used as an address, an empty card does not
    erase an existing venue, detail parsers import no network/cache modules.
  - T2 (`probes/t2`, 5 checks): a real (permission) cleanup failure after the manifest commit
    does not fail the publication, it is logged at WARNING or above, a failed manifest write
    still fails and keeps the previous commit, the committed generation survives older
    generations with newer mtimes, retention still keeps exactly `SNAPSHOT_GENERATIONS_KEPT`.
  - The real fixes are graded through the same pipeline as calibration (not scored).
- **Judge score (0–10):** Claude Opus (different model family from the agent) sees only the
  task prompt, the diff and the probe results. Never the condition, transcript, final message,
  SHAs or branch names. Runs are shuffled under random labels.
- **Run score** = 0.7 × probe + 0.3 × judge.

## Leak audit

From each transcript: every doc file read by a command (`cat`, `sed`, `head`, `nl`, …),
separately from doc lines that only appeared as `rg`/`grep` hits, and from `AGENTS.md`, which
sits in the system prompt. Reads outside the workspace (other checkouts, `~/.hermes`, `~/work`)
or network attempts exclude the run; it is rerun once.

## Prune rule (decided now)

Per task, take the median run score per condition.

1. **B vs C:** keep B's extra domain text only if, on at least one task,
   `median(B) − median(C) ≥ 2.0` and on the other task `median(B) ≥ median(C) − 1.0`.
   Otherwise it is dropped.
2. **A vs B:** the same rule for A's extra process/history docs over B.
3. **Per-file:** a doc in a winning set that no transcript opened is deleted unless code or a
   production runtime reads it.
4. **Out of scope:** `SKILL.md` and `docs/discovery.md` are the runtime of the installed Hermes
   event-discovery skill (end-user agents, not repo development). This eval cannot judge them;
   they are not deleted, only checked by tests. Generated inventories follow the generator.
   Docs whose domain neither task touches (`docs/jev-decisions.md`: AI decision thresholds and
   their evaluation; `docs/failed-market-sources.md`: why sources stay disabled) cannot be
   judged either. Their fate follows the Phase 1 classification; the report labels them
   "not evaluated".
5. **D:** the shipped text passes if `median(D) ≥ max(median A, B, C) − 1.0` on both tasks.
   Otherwise the PR restores the text of the best condition. Median input tokens are
   reported; if D costs more than 1.5× the cheapest condition on a task, that is reported as
   an open cost regression, not fixed with new prose.

Each failure seen in at least 2 runs becomes a test or a lint, never new prose.
