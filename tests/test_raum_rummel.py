import unittest
from datetime import datetime
from pathlib import Path

from nrw_events.market_source_fallbacks import partition_directory_fallbacks
from nrw_events.sources import SOURCES, raum_rummel, regional_common
from nrw_events.validation import validate_event

from tests.helpers import patch_window

FIXTURES = Path(__file__).parent / "fixtures" / "raum-rummel"
_KALK, _EHRENFELD, _MOONLIGHT = raum_rummel._MARKETS


class RaumRummelTests(unittest.TestCase):
    def setUp(self):
        patch_window(self, datetime(2026, 12, 23), datetime(2027, 1, 31))
        self.kalk = (FIXTURES / "koeln-kalk.html").read_text()
        self.moonlight = (FIXTURES / "moonlight-koeln.html").read_text()

    def test_registered(self):
        self.assertIs(SOURCES["Raum & Rummel"], raum_rummel.fetch)

    def test_market_reads_each_date_in_the_window_once(self):
        events = raum_rummel.events_from_page(self.kalk, *_KALK)
        self.assertEqual([event["date"] for event in events], ["2027-01-16", "2027-01-30"])
        event = events[0]
        self.assertEqual(event["time"], "11:00–16:00")
        self.assertEqual(event["price"], "5 €")
        self.assertEqual((event["venue"], event["venue_address"]), ("Abenteuerhallen Kalk", "Christian-Sünner-Straße 8"))
        self.assertEqual(event["category_key"], "market")

    def test_night_market_takes_only_the_date_with_a_year(self):
        [event] = raum_rummel.events_from_page(self.moonlight, *_MOONLIGHT)
        self.assertEqual((event["date"], event["time"], event["price"]), ("2027-01-09", "17:00–23:00", "5 €"))
        self.assertEqual(event["venue"], "Pattenhalle")

    def test_page_without_dates_is_healthy_only_when_it_says_so(self):
        undated = self.kalk.replace("ssec-title", "changed")
        with self.assertRaisesRegex(regional_common.ParserEmptyError, "date list"):
            raum_rummel.events_from_page(undated, *_KALK)
        self.assertEqual(raum_rummel.events_from_page(undated + "<h2>No events found</h2>", *_KALK), [])

    def test_another_hall_is_a_parser_error(self):
        with self.assertRaisesRegex(regional_common.ParserEmptyError, "hall"):
            raum_rummel.events_from_page(self.kalk, *_EHRENFELD)

    def test_market_replaces_the_marktcom_copy_of_the_same_day(self):
        def directory(date, title="dein Mädelsflohmarkt Köln Kalk"):
            return validate_event({
                "title": title, "source": "marktcom", "source_id": "marktcom",
                "date": date, "start_date": date, "end_date": date, "city": "Köln", "score": 1.0,
                "venue": title, "organizer": "Raum & Rummel GmbH",
            })

        primary = [validate_event(event) for event in raum_rummel.events_from_page(self.kalk, *_KALK)]
        elsewhere = directory("2027-01-16", "dein Mädelsflohmarkt Köln Ehrenfeld")
        kept, replaced = partition_directory_fallbacks([directory("2027-01-16"), directory("2027-01-17"), *primary])
        self.assertEqual(partition_directory_fallbacks([elsewhere, *primary])[1], [])
        self.assertEqual([event.start_date for event in replaced], ["2027-01-16"])
        self.assertEqual(sorted((event.start_date, event.source_id) for event in kept), [
            ("2027-01-16", "raum-rummel"), ("2027-01-17", "marktcom"), ("2027-01-30", "raum-rummel")])


if __name__ == "__main__":
    unittest.main()
