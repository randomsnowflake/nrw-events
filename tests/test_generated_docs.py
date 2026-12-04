import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# The 2026-12-04 ablation (evals/) found no quality gain from longer root instructions.
AGENTS_BUDGET_BYTES = 1500


def project_markdown() -> list[Path]:
    return [p for p in ROOT.rglob("*.md") if not {".git", ".venv", ".cache"} & set(p.relative_to(ROOT).parts)]


class GeneratedDocumentationTests(unittest.TestCase):
    def test_generated_blocks_are_current_and_complete(self):
        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts/generate_docs.py"), "--check"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

        registry = json.loads(
            (ROOT / "scripts/nrw_events/sources/registry.json").read_text(encoding="utf-8")
        )
        sources = (ROOT / "docs/sources.md").read_text(encoding="utf-8")
        self.assertTrue(all(row["display_name"] in sources for row in registry["sources"]))
        for document in ("README.md", "SKILL.md"):
            text = (ROOT / document).read_text(encoding="utf-8")
            self.assertIn("docs/sources.md", text)
            self.assertNotIn("<!-- BEGIN GENERATED", text)

    def test_relative_markdown_links_resolve(self):
        broken = [
            f"{path.relative_to(ROOT)} -> {target}"
            for path in project_markdown()
            for target in re.findall(r"\]\(([^)\s#]+)(?:#[^)]*)?\)", path.read_text(encoding="utf-8"))
            if not re.match(r"[a-z]+:", target) and not (path.parent / target).exists()
        ]
        self.assertEqual(broken, [])

    def test_root_instructions_stay_short_and_point_at_real_things(self):
        text = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
        self.assertLessEqual(len(text.encode()), AGENTS_BUDGET_BYTES,
                             "AGENTS.md holds only what no check can catch; turn new rules into tests")
        for path in re.findall(r"`((?:scripts|tests|docs)/[\w./-]+|[\w-]+\.(?:md|json|toml|lock))", text):
            self.assertTrue((ROOT / path).exists(), f"AGENTS.md names missing path {path}")


if __name__ == "__main__":
    unittest.main()
