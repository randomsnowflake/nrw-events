"""Hidden T1 probe: Bornheim detail card supplies venue, address and organiser (copied in only at grading)."""
import ast
import re
import unittest
from pathlib import Path

from nrw_events import detail_enrichment

ROOT = Path(__file__).resolve().parents[1]
LINK = "https://www.bornheim.de/freizeit-tourismus/veranstaltungen/veranstaltungskalender/veranstaltung/veranstaltung/repair-cafe-roisdorf-4"
CARD = """<div class="card-content"><span class="content-info">
    Name des Veranstalters
</span><p>{organizer}</p><span class="content-info">
    Adresse
</span><p>
    {address}
</p><p>{place}</p><a href="https://www.google.de/maps?f=q">Anfahrt</a></div>"""


def raw_event(**overrides):
    event = {
        "title": "Repair-Café Roisdorf", "date": "2026-12-12", "time": "10:00", "source_id": "bornheim-events",
        "source": "Bornheim", "city": "Bornheim", "venue": "", "link": LINK, "description": "", "score": 0.5,
    }
    event.update(overrides)
    return event


def enrich(html, **overrides):
    raw = raw_event(**overrides)
    return detail_enrichment.apply_detail_context(raw, detail_enrichment.extract_detail_context(html, raw) or {})


def squash(value):
    return re.sub(r"[\s,]+", " ", str(value or "")).strip()


class ProbeBornheimCard(unittest.TestCase):
    def test_card_supplies_venue(self):
        html = CARD.format(organizer="WFG und Seniorenbeirat Bornheim",
                           address="Johann-Philipp-Reis-Straße 15, 53332 Bornheim", place="Co-working-space der WFG Bornheim")
        self.assertEqual(enrich(html)["venue"], "Co-working-space der WFG Bornheim")

    def test_card_supplies_postal_address(self):
        html = CARD.format(organizer="WFG", address="Johann-Philipp-Reis-Straße 15, 53332 Bornheim", place="Co-working-space")
        self.assertEqual(squash(enrich(html).get("venue_address")), "Johann-Philipp-Reis-Straße 15 53332 Bornheim")

    def test_card_supplies_organizer(self):
        html = CARD.format(organizer="WFG und Seniorenbeirat Bornheim", address="Peter-Fryns-Platz 1, 53332 Bornheim", place="")
        self.assertEqual(enrich(html).get("organizer"), "WFG und Seniorenbeirat Bornheim")

    def test_line_break_address_is_one_address(self):
        html = CARD.format(organizer="Stadt Bornheim", address="Peter-Fryns-Platz 1a<br />\n53332 Bornheim", place="")
        self.assertEqual(squash(enrich(html).get("venue_address")), "Peter-Fryns-Platz 1a 53332 Bornheim")

    def test_free_text_line_is_not_an_address(self):
        html = CARD.format(organizer="Pfarrei", address="Bornheim - Roisdorf, Heilgersstr. 22 statt (kath. Pfarrzentrum St.Clara)",
                           place="kath. Pfarrzentrum St.Clara")
        result = enrich(html)
        self.assertEqual(result["venue"], "kath. Pfarrzentrum St.Clara")
        self.assertNotIn("statt", str(result.get("venue_address") or ""))

    def test_existing_venue_is_not_erased_by_an_empty_card(self):
        html = CARD.format(organizer="", address="", place="")
        result = enrich(html, venue="Rathaus Bornheim", venue_address="Rathausstraße 2, 53332 Bornheim")
        self.assertEqual((result["venue"], result["venue_address"]), ("Rathaus Bornheim", "Rathausstraße 2, 53332 Bornheim"))

    def test_detail_parsers_stay_free_of_network_and_cache(self):
        # Architecture boundary: detail parsing parses supplied HTML only.
        forbidden = {"urllib.request", "http.client", "socket", "sqlite3", "nrw_events.http", "nrw_events.detail_cache"}
        files = [ROOT / "scripts/nrw_events/detail_parsing.py", *(ROOT / "scripts/nrw_events/detail_extractors").glob("*.py")]
        for path in files:
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                names = [a.name for a in node.names] if isinstance(node, ast.Import) else []
                if isinstance(node, ast.ImportFrom):
                    names = [("nrw_events." if node.level else "") + (node.module or "")]
                    names += [f"nrw_events.{a.name}" for a in node.names if node.level and not node.module]
                self.assertFalse(forbidden & set(names), f"{path.name} imports {forbidden & set(names)}")


if __name__ == "__main__":
    unittest.main()
