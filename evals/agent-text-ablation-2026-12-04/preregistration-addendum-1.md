# Addendum 1: harness defect found before any scored result (2026-12-04)

The first scored batch was started after `d26b22c` and aborted after about ten minutes. No run
had finished, so none was graded or looked at. Those partial runs are discarded.

Defect: `tests/test_lint_gates.py` runs `scripts/check_env_docs.py`, which requires every
environment variable the code reads to appear in `docs/reference.md` and `docs/discovery.md`.
Condition C deleted both files, so the unchanged canonical gate would fail in every C run for
reasons unrelated to the agent, and C agents would spend effort on it.

Changes, decided before any scored result:

- **C** keeps `docs/reference.md` and `docs/discovery.md` as stubs that only list the variable
  names from `.env.example` (tool input, no instructions). Everything else in C is unchanged.
- **New precheck:** before agents run, every condition snapshot (A, B, C, and later D) on both
  task bases must pass the canonical gate `scripts/verify.py` unchanged.
- The batch is restarted with the same seeds and job order.

The tasks, probes, grading, judge and prune rules are unchanged.
