import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from nrw_events import common, http
from nrw_events.sources import SOURCES, regional_common, vhs_bonn

from tests.helpers import patch_window

FIXTURES = Path(__file__).parent / "fixtures" / "vhs-bonn"
_INDEX = """<sitemapindex><sitemap><loc>https://vhs-bonn.de/sitemap.xml?sitemap=pages&amp;cHash=1</loc></sitemap>
<sitemap><loc>https://vhs-bonn.de/sitemap.xml?sitemap=courses&amp;cHash=2</loc></sitemap>
<sitemap><loc>https://vhs-bonn.de/sitemap.xml?page=1&amp;sitemap=courses&amp;cHash=3</loc></sitemap></sitemapindex>"""


def _page(course: str) -> str:
    return (FIXTURES / f"{course}.html").read_text()


def _url(course: str) -> str:
    return f"https://vhs-bonn.de/kurs/{course}"


def _sitemap(*courses: str) -> str:
    return "".join(f"<url><loc>{_url(course)}</loc></url>" for course in courses)


class VhsBonnTests(unittest.TestCase):
    def setUp(self):
        patch_window(self, datetime(2027, 4, 1), datetime(2027, 5, 31))

    def test_talk_keeps_its_time_room_and_free_entry(self):
        event = vhs_bonn.event_from_page(_page("P1410"), _url("P1410"))
        self.assertEqual(event["title"], "Frankreich hat gewählt – Wer ist der oder die Neue im Élysée-Palast?")
        self.assertEqual((event["start_at"], event["end_at"]), ("2027-05-12T18:00+02:00", "2027-05-12T19:30+02:00"))
        self.assertEqual(event["venue"], "Haus der Bildung")
        self.assertEqual(event["venue_address"], "Mülheimer Platz 1, Raum 3.49, 53111 Bonn")
        self.assertEqual(event["price"], "kostenlos")
        self.assertTrue(event["description"].startswith("Nur eins war schon vor der Wahl klar"))
        self.assertNotIn("availability", event)

    def test_waiting_list_marks_a_course_as_sold_out(self):
        event = vhs_bonn.event_from_page(_page("P6536"), _url("P6536"))
        self.assertEqual(event["availability"], "SoldOut")
        self.assertEqual(event["price"], "66,44 €")
        self.assertEqual(event["venue"], "Oper Bonn")

    def test_place_reads_the_garden_and_the_free_line(self):
        self.assertEqual(vhs_bonn._place(_page("P1716")), ("Haus der Bildung", "Mülheimer Platz 1, 53111 Bonn"))
        line = ('<strong>\n Ort:\n </strong>\n <div class="d-flex flex-column gap-3">\n'
                ' Mülheimer Platz 1, Literarischer Salon der Stadtbibliothek\n </div>')
        self.assertEqual(vhs_bonn._place(line), (
            "Haus der Bildung", "Mülheimer Platz 1, Literarischer Salon der Stadtbibliothek"))
        street = line.replace("Mülheimer Platz 1, Literarischer Salon der Stadtbibliothek", "Kölnstr. 148, 53111 Bonn")
        self.assertEqual(vhs_bonn._place(street), ("", "Kölnstr. 148, 53111 Bonn"))

    def test_series_and_cancelled_courses_are_skipped(self):
        self.assertIsNone(vhs_bonn.event_from_page(_page("P3524"), _url("P3524")))
        cancelled = _page("P1410").replace(
            "bk-bookable bk-av-enough", "bk-notbookable bk-av-soldout bk-rs-coursecancelled")
        self.assertIsNone(vhs_bonn.event_from_page(cancelled, _url("P1410")))

    def test_sitemap_leaves_out_languages_rooms_online_and_teacher_courses(self):
        with patch.object(vhs_bonn.detail_cache, "fetch_detail_url", return_value=_page("P1410")) as detail, \
             patch.object(vhs_bonn.detail_cache, "is_detail_cached", return_value=False):
            events = vhs_bonn.events_from_sitemap(
                _sitemap("P1410", "P1410", "P3524", "P4320", "P9500", "P1411ON", "P5152DF"))
        self.assertEqual([event["link"] for event in events], [_url("P1410")])
        detail.assert_called_once()

    def test_cached_day_in_the_window_is_read_fresh(self):
        sold_out = _page("P1410").replace("bk-bookable bk-av-enough", "bk-waitinglist bk-av-soldout")
        with patch.object(vhs_bonn.detail_cache, "fetch_detail_url", return_value=_page("P1410")), \
             patch.object(vhs_bonn.detail_cache, "is_detail_cached", return_value=True), \
             patch.object(http, "fetch_url", return_value=sold_out) as fresh:
            [event] = vhs_bonn.events_from_sitemap(_sitemap("P1410"))
            self.assertEqual(event["availability"], "SoldOut")
            patch_window(self, datetime(2027, 1, 1), datetime(2027, 1, 28))
            self.assertEqual(vhs_bonn.events_from_sitemap(_sitemap("P1410")), [])
        fresh.assert_called_once()

    def test_new_pages_are_limited_per_run(self):
        with patch.object(vhs_bonn, "_NEW_PAGES_PER_RUN", 1), \
             patch.object(vhs_bonn.detail_cache, "fetch_detail_url", return_value=_page("P1410")) as detail, \
             patch.object(vhs_bonn.detail_cache, "is_detail_cached", side_effect=lambda url, **_: url.endswith("P1716")), \
             patch.object(http, "fetch_url", return_value=_page("P1716")):
            vhs_bonn.events_from_sitemap(_sitemap("P1410", "P1430", "P1716"))
        self.assertEqual([call.args[0] for call in detail.call_args_list], [_url("P1410"), _url("P1716")])

    def test_fetch_reads_every_course_section_and_reports_an_empty_one(self):
        self.assertIs(SOURCES["VHS Bonn"], vhs_bonn.fetch)
        for courses, healthy in ((_sitemap("P1410"), True), ("<urlset></urlset>", False)):
            with self.subTest(healthy=healthy), \
                 patch.object(http, "fetch_url", side_effect=[_INDEX, "<urlset></urlset>", courses]) as fetch, \
                 patch.object(vhs_bonn.detail_cache, "is_detail_cached", return_value=False), \
                 patch.object(vhs_bonn.detail_cache, "fetch_detail_url", return_value=_page("P3524")), \
                 patch.object(common, "log_source_error") as error:
                self.assertEqual(vhs_bonn.fetch(), [])
                self.assertEqual(fetch.call_args.args[0], "https://vhs-bonn.de/sitemap.xml?page=1&sitemap=courses&cHash=3")
                self.assertEqual(error.called, not healthy)

    def test_sitemap_without_a_course_section_is_a_parser_error(self):
        with patch.object(http, "fetch_url", return_value="<sitemapindex></sitemapindex>"), \
             self.assertRaises(regional_common.ParserEmptyError):
            vhs_bonn._course_sitemap(vhs_bonn._SITEMAP, timeout=1)


if __name__ == "__main__":
    unittest.main()
