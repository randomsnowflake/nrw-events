"""Condition overlays: each changes ONLY agent-facing text in a snapshot tree."""
import importlib.util
import json
import shutil
from pathlib import Path

# Constant in every condition: SKILL.md (Hermes skill runtime, test-required), docs/sources.md and docs/modules.md
# (generated, `generate_docs.py --check`), docs/task-map.json (tool input; its doc lists are pruned to existing files).
PROCESS_DOCS = ["docs/agent-tools.md", "docs/performance.md", "docs/REVIEW-2026-09-02.md", "docs/reviews",
                "docs/source-audit-2026-09-10.md", "docs/source-audit-2026-09-17.md",
                "docs/source-audit-2026-10-25.md", "docs/source-audit-2026-11-08.md"]
DOMAIN_DOCS = ["docs/ARCHITECTURE.md", "docs/reference.md", "docs/jev-decisions.md",
               "docs/failed-market-sources.md", "docs/discovery.md"]

B_ROOT = """# Importer agent instructions

- This is a separate repository from the website consumer (veranstaltungen-bonn.de). Never update the consumer's gitlink/ref until the importer commit exists.
- Ownership and layers: `docs/ARCHITECTURE.md`. Source policy, CLI and output contracts: `docs/reference.md` (load sections only when needed). AI/Jev decisions: `docs/jev-decisions.md`.
- `core.py`/`common.py` are compatibility facades. Change owning modules; sources return raw records, domain policy stays source-independent, and publication belongs to orchestration.
- Prefer declarative registry entries for standard iCal/JSON-LD/HTML sources. Preserve source-backed identity/provenance; never invent dates, prices, venues or descriptions.
- Regenerate inventories with `python3 scripts/generate_docs.py` after registry/module changes.
"""

C_ROOT = """# Agent instructions

- Separate repository from its website consumer; never bump the consumer's gitlink before the importer commit exists.
- Never invent dates, prices, venues or descriptions; keep source identity and provenance.
- Final gate: `bash scripts/test.sh --agent` (Ruff, Mypy, generated-docs check, tests with coverage).
"""

C_README = """# NRW Events

Standard-library Python importer for Bonn and surrounding NRW events.
Generated inventories: [sources](docs/sources.md), [modules](docs/modules.md).
"""


def _rm(root: Path, rel: str):
    p = root / rel
    if p.is_dir():
        shutil.rmtree(p)
    elif p.exists():
        p.unlink()


def _prune_task_map(root: Path):
    p = root / "docs/task-map.json"
    m = json.loads(p.read_text())
    for topic in m.values():
        topic["docs"] = [d for d in topic.get("docs", []) if (root / d).exists()]
    p.write_text(json.dumps(m, indent=2, ensure_ascii=False) + "\n")


FINAL = Path(__file__).with_name("final")  # frozen copy of the PR's text (condition D), filled in after A/B/C


def apply(cond: str, root: Path):
    if cond == "A":
        return
    if cond == "D":
        for rel in json.loads((FINAL / "deleted.json").read_text()):
            _rm(root, rel)
        for src in (FINAL / "tree").rglob("*"):
            if src.is_file():
                dst = root / src.relative_to(FINAL / "tree")
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(src, dst)
        return _prune_task_map(root)
    for rel in PROCESS_DOCS:
        _rm(root, rel)
    if cond == "B":
        (root / "AGENTS.md").write_text(B_ROOT)
    elif cond == "C":
        for rel in DOMAIN_DOCS:
            _rm(root, rel)
        # scripts/check_env_docs.py (run by tests/test_lint_gates.py) requires every env name in these two
        # files; C keeps only that tool input so the unchanged gate still passes.
        spec = importlib.util.spec_from_file_location("check_env_docs", root / "scripts/check_env_docs.py")
        checker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(checker)
        names = sorted(set().union(*(checker.environment_variables(p) for p in (root / "scripts/nrw_events").rglob("*.py"))))
        for rel in ("docs/reference.md", "docs/discovery.md"):
            (root / rel).write_text("# Environment variables\n\nSee `.env.example`.\n\n" + "\n".join(f"- `{n}`" for n in names) + "\n")
        (root / "AGENTS.md").write_text(C_ROOT)
        (root / "README.md").write_text(C_README)
    else:
        raise ValueError(cond)
    _prune_task_map(root)
