"""Render the Phase 1 inventory (claim classes per file) with the action this PR took."""
import json, os
from pathlib import Path

A = Path(os.environ["TMPDIR"]) / "ablate-nrw"
OUT = Path(os.environ["EVAL_DIR"])
ACTION = {
    "AGENTS.md": "rewritten 2,400 → 888 B (budget + path test); judgment lines only",
    "README.md": "shrunk; stale `pip install -e '.[dev]'` and Actions lines removed",
    "SKILL.md": "kept (Hermes skill runtime, rule 4); module-inventory link removed",
    "docs/ARCHITECTURE.md": "kept (read in 12/12 A/B runs; its absence cost C 2.45 points on T1); generated-docs and migration-gate sections removed",
    "docs/agent-tools.md": "deleted (A vs B: no gain; never opened); stale log path",
    "docs/performance.md": "deleted (A vs B: no gain; never opened)",
    "docs/jev-decisions.md": "kept: not evaluated (rule 4)",
    "docs/failed-market-sources.md": "kept: not evaluated (rule 4)",
    "docs/modules.md": "deleted with its generator: restated `ls scripts/nrw_events` and was incomplete",
    "docs/sources.md": "kept (generated; read by the skill and agent_tools)",
    "docs/reference.md": "pruned 55,197 → ~36 KB: env table (→ `.env.example` + default check), project layout, tests, stale source/registration sections",
    "docs/discovery.md": "kept (skill runtime, rule 4); stale source list, defaults and dev-only sections removed; defaults now checked",
    "docs/REVIEW-2026-09-02.md": "deleted (history; A vs B: no gain; never opened); open items listed in results.md",
    "docs/source-audit-2026-09-10.md": "deleted (history; never opened)",
    "docs/source-audit-2026-09-17.md": "deleted (history; never opened)",
    "docs/source-audit-2026-10-25.md": "deleted (history; never opened); open item in results.md",
    "docs/source-audit-2026-11-08.md": "deleted (history; never opened); open item in results.md",
    "docs/reviews/seo-entity-dedup-20261115.md": "deleted (history; never opened)",
}
files = json.loads((A / "classify-1.json").read_text())["files"] + json.loads((A / "classify-2.json").read_text())["files"]
out = ["# Phase 1 inventory: agent-facing text (base `c5fb4a8`)", "",
       "Claim classes: R = restates code/config/layout, E = enforced by an existing check, X = enforceable but",
       "unchecked, J = irreducible judgment, H = historical record, S = stale or wrong. Two read-only reviewers",
       "split each file into claims and checked them against the code; per-claim detail is in `inventory.json`.", "",
       "| File | Bytes | R | E | X | J | H | S | Action in this PR |", "|---|---:|---:|---:|---:|---:|---:|---:|---|"]
tot = dict(b=0, R=0, E=0, X=0, J=0, H=0, S=0)
for f in files:
    c = f["counts"]
    tot["b"] += f["bytes"]
    for k in "REXJHS":
        tot[k] += c.get(k, 0)
    out.append(f"| `{f['path']}` | {f['bytes']:,} | " + " | ".join(str(c.get(k, 0)) for k in "REXJHS") + f" | {ACTION.get(f['path'], '')} |")
out.append(f"| **Total** | **{tot['b']:,}** | " + " | ".join(f"**{tot[k]}**" for k in "REXJHS") + " | |")
(OUT / "inventory.md").write_text("\n".join(out) + "\n")
(OUT / "inventory.json").write_text(json.dumps(files, ensure_ascii=False, indent=1) + "\n")
print("\n".join(out))
