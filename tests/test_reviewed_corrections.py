import json
import unittest
from datetime import date
from pathlib import Path

from nrw_events import reviewed_corrections

_REGISTRY = Path(reviewed_corrections.__file__).parent / "sources" / "registry.json"


class ReviewedCorrectionsTests(unittest.TestCase):
    def test_reviewed_entries_expire_instead_of_reaching_future_editions(self):
        self.assertTrue(
            reviewed_corrections.active_entries(
                "bonn_press_primary_urls", date(2026, 9, 1),
            )
        )
        self.assertEqual(
            reviewed_corrections.active_entries(
                "bonn_press_primary_urls", date(2027, 1, 1),
            ),
            (),
        )

    def test_disabled_press_parser_keeps_no_active_corrections(self):
        # Only fetch_press_festivals applies these facts; once it is disabled they
        # vanish silently from the feed (Moltkeplatz lost its type on 2026-11-27).
        sources = json.loads(_REGISTRY.read_text(encoding="utf-8"))["sources"]
        press = next(source for source in sources if source["id"] == "bonn-district-festivals")
        if not press.get("disabled_reason"):
            self.skipTest("press parser is enabled")
        for group in ("bonn_press_overrides", "bonn_press_occurrence_corrections", "bonn_press_withheld_occurrences"):
            with self.subTest(group=group):
                self.assertEqual(reviewed_corrections.active_entries(group, date.today()), ())

    def test_unknown_group_is_empty(self):
        self.assertEqual(
            reviewed_corrections.active_entries("unknown", date(2026, 1, 1)),
            (),
        )


if __name__ == "__main__":
    unittest.main()
