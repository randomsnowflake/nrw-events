# Addendum 2: how condition D is built (before any D run)

Written after the A/B/C results and before any D run.

D applies the agent-facing text this PR ships: `AGENTS.md`, `README.md`, `SKILL.md`,
`docs/ARCHITECTURE.md`, `docs/reference.md`, `docs/discovery.md`, and the deleted process,
history and generated-module docs. The prune rule decides on those.

The PR also changes which docs the gate reads. `docs/modules.md` and the env table in
`docs/reference.md` are gone; `check_env_docs.py` now compares defaults. On the old bases the
unchanged gate would fail on the new text for reasons unrelated to the agent, as in addendum 1.
So D also carries the four files that define those doc checks: `scripts/generate_docs.py`,
`scripts/check_env_docs.py`, `tests/test_generated_docs.py`, `.env.example`.

D does not carry the PR's other code changes (`agent_tools.py` fixes, new boundary tests, the
test-suite state and socket fixes). The precheck must pass for D on both bases before any run.

The rule is unchanged: D passes if `median(D) ≥ max(median A, B, C) − 1.0` on both tasks.
