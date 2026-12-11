import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from nrw_events import common
from nrw_events.normalization import resolve_venue
from nrw_events.sources import SOURCE_IDS, SOURCES, uni_bonn
from nrw_events.validation import validate_event

from tests.helpers import patch_window

CHOIR_URL = (
    "https://www.uni-bonn.de/de/veranstaltungen/"
    "sommerkonzert-internationaler-chor-1"
)
FIXTURES = Path(__file__).parent / "fixtures" / "uni-bonn"
ICAL = (FIXTURES / "calendar.ics").read_text(encoding="utf-8")
DETAIL_HTML = (FIXTURES / "choir-detail.html").read_text(encoding="utf-8")
IFB_FIXTURES = Path(__file__).parent / "fixtures" / "institut-francais-bonn"
IFB_CINECLUB_URL = "https://www.ifb.uni-bonn.de/kultur/veranstaltungen/cineclub-petite-nature"


class UniBonnSourceTests(unittest.TestCase):
    def test_explicit_workshop_format_survives_shared_validation(self):
        # https://www.uni-bonn.de/de/veranstaltungen/mastering-the-art-of-sales-part-1-4 (2026-10-22)
        html = '<div class="content-item"><div class="item-title">Veranstaltungsformat</div><div class="item-value">Workshop</div></div>'
        event = uni_bonn._merge_context({
            "title": "Mastering the Art of Sales Part 1", "description": "Bring your product to market.",
            "start_date": "2026-11-12", "end_date": "2026-11-12", "city": "Bonn",
            "venue": "Transfer Center enaCom", "source": "Universität Bonn", "source_id": "uni-bonn",
            "link": "https://www.uni-bonn.de/de/veranstaltungen/mastering-the-art-of-sales-part-1-4",
            "category_key": "market", "category_reason": "market:description=market", "category_confidence": 0.6,
            "score": 1.0, "distance_km": 0,
        }, uni_bonn._parse_detail_context(html))
        [corrected] = uni_bonn._correct_categories([event])
        validated = validate_event(corrected)
        self.assertEqual(validated.category_key, "workshop")
        self.assertEqual(validated.category_reason, "source:locked-default:workshop")
        self.assertNotIn("event_format", corrected)

    def test_explicit_exhibition_and_talk_outrank_programme_prose(self):
        for event_format, description, expected in (
            ("Ausstellung", "Digitale Erschließung des Nachlasses.", "exhibition"),
            ("Vortrag", "Dieser Vortrag begleitet eine Ausstellung.", "talk"),
        ):
            with self.subTest(event_format=event_format):
                [event] = uni_bonn._correct_categories([{
                    "title": "Karl Simrock und die Grimms", "description": description,
                    "event_format": event_format, "start_date": "2026-11-22", "end_date": "2026-11-22",
                    "venue": "Universitätsmuseum Bonn", "city": "Bonn", "source": "Universität Bonn",
                    "source_id": "uni-bonn", "link": "https://www.uni-bonn.de/de/veranstaltungen/simrock",
                    "score": 1.0, "distance_km": 0,
                }])
                self.assertEqual(validate_event(event).category_key, expected)

    def test_missing_or_other_formats_do_not_force_workshop(self):
        for format_, key in (("", "market"), ("Markt", "market"), ("Vortrag", "talk"), ("Ausstellung", "exhibition")):
            with self.subTest(format=format_):
                [event] = uni_bonn._correct_categories([{
                    "title": "Campus event", "description": "Public programme", "event_format": format_, "category_key": key,
                }])
                self.assertEqual(event["category_key"], key)
                self.assertNotIn("event_format", event)

    def setUp(self):
        patch_window(self, datetime(2026, 7, 19), datetime(2026, 8, 2))

    def test_official_calendar_enriches_choir_event_with_detail_venue(self):
        requested = []

        def fake_fetch(url, **_kwargs):
            requested.append(url)
            if url == uni_bonn._ICAL_URL:
                return ICAL
            if url == CHOIR_URL:
                return DETAIL_HTML
            raise AssertionError(f"unexpected URL {url}")

        with patch.dict("os.environ", {"NRW_EVENTS_DETAIL_CACHE_TTL_HOURS": "0"}), \
                patch.object(common, "fetch_url_with_brightdata_fallback", side_effect=fake_fetch):
            events = uni_bonn.fetch()

        self.assertEqual(len(events), 1)
        event = events[0]
        self.assertEqual(event["title"], "Internationaler Chor: Sommerkonzert")
        self.assertEqual(event["date"], "2026-07-20")
        self.assertEqual(event["time"], "20:00–21:15")
        self.assertEqual(event["start_at"], "2026-07-20T20:00+02:00")
        self.assertEqual(event["end_at"], "2026-07-20T21:15+02:00")
        self.assertEqual(
            event["venue"],
            "Hörsaalzentrum Campus Poppelsdorf, Hörsaal 1",
        )
        self.assertEqual(event["city"], "Bonn")
        self.assertIn("Liedern aus aller Welt", event["description"])
        self.assertEqual(event["price"], "kostenlos")
        self.assertEqual(event["link"], CHOIR_URL)
        self.assertEqual(event["source"], "Universität Bonn")
        self.assertEqual(event["source_id"], "uni-bonn")
        self.assertEqual(event["category_key"], "concert")
        self.assertEqual(requested, [uni_bonn._ICAL_URL, CHOIR_URL])

    def test_calendar_transport_uses_allowlisted_403_fallback(self):
        with patch.object(
            common,
            "fetch_url_with_brightdata_fallback",
            return_value="BEGIN:VCALENDAR\nEND:VCALENDAR",
        ) as fetch:
            body = uni_bonn._fetch_calendar(uni_bonn._ICAL_URL, timeout=7)

        self.assertIn("BEGIN:VCALENDAR", body)
        fetch.assert_called_once_with(
            uni_bonn._ICAL_URL,
            allowed_hosts=("www.uni-bonn.de",),
            fallback_statuses=(403, 408, 429, 500, 502, 503, 504),
            fallback_on_timeout=True,
            required_body_markers=("BEGIN:VCALENDAR",),
            timeout=7,
        )

    def test_detail_transport_uses_the_same_allowlisted_fallback(self):
        url = "https://www.uni-bonn.de/de/veranstaltungen/beispiel"
        with patch.object(common, "fetch_detail_url", return_value="<html></html>") as fetch:
            body = uni_bonn._fetch_detail(url)

        self.assertEqual(body, "<html></html>")
        self.assertTrue(fetch.call_args.kwargs["brightdata_fallback"])
        self.assertEqual(fetch.call_args.kwargs["allowed_hosts"], ("www.uni-bonn.de",))
        self.assertIn(403, fetch.call_args.kwargs["fallback_statuses"])
        self.assertEqual(fetch.call_args.kwargs["retry_attempts"], 1)
        self.assertLess(fetch.call_args.kwargs["timeout"], 15)

    def test_detail_failure_keeps_complete_ical_record(self):
        with patch.object(common, "log_source_error"):
            events = uni_bonn._enrich_details(
                [{
                    "title": "Campus event",
                    "description": "Description from iCal",
                    "venue": "",
                    "link": "https://www.uni-bonn.de/de/veranstaltungen/campus-event",
                }],
                detail_fetcher=lambda _url: (_ for _ in ()).throw(TimeoutError("detail timeout")),
            )

        self.assertEqual(events[0]["description"], "Description from iCal")
        self.assertEqual(events[0]["venue"], "")

    def test_mixed_free_and_paid_admission_preserves_all_price_tiers(self):
        price = "Freier Eintritt für Mitglieder; 2,00 Euro ermäßigt; 3,00 Euro regulär"

        event = uni_bonn._merge_context(
            {"title": "Campus event", "description": "Öffentliche Veranstaltung"},
            {"price": price},
        )

        self.assertEqual(event["price"], price)

    def test_long_duration_is_only_kept_for_exhibitions(self):
        start = datetime(2026, 6, 18, 18)

        self.assertFalse(uni_bonn._valid_duration(
            {"SUMMARY": "Juneteenth Lecture", "DESCRIPTION": "Public lecture"},
            start,
            datetime(2026, 12, 6, 21, 30),
        ))
        self.assertTrue(uni_bonn._valid_duration(
            {"SUMMARY": "Kunstkammer", "DESCRIPTION": "Neue Sonderausstellung"},
            start,
            datetime(2027, 5, 27),
        ))

    def test_events_only_for_students_or_researchers_are_dropped(self):
        def detail(*groups):
            values = "".join(f"<p>{group}</p>" for group in groups)
            return (
                '<div class="content-item"><div class="item-title"><span>Zielgruppen</span></div>'
                f'<div class="item-value">{values}</div></div>'
            )

        pages = {
            "internal": detail("Studierende", "Wissenschaftler*innen"),
            "staff": detail("Wissenschaftler*innen"),
            "public": detail("Studierende", "Alle Interessierten"),
            "children": detail("Wissenschaftler*innen", "Kinder und Jugendliche"),
            "unlabelled": "<p>Keine Angaben</p>",
        }
        events = [
            uni_bonn._merge_context({"title": key}, uni_bonn._parse_detail_context(html))
            for key, html in pages.items()
        ]

        kept = uni_bonn._public_events(events)

        self.assertEqual([event["title"] for event in kept], ["public", "children", "unlabelled"])
        self.assertTrue(all("target_groups" not in event for event in kept))

    def test_detail_context_deduplicates_identical_venue_and_room(self):
        html = """
        <div class="content-item"><div class="item-title">Ort</div>
        <div class="item-value">Zoom (Link wird später veröffentlicht)</div></div>
        <div class="content-item"><div class="item-title">Raum</div>
        <div class="item-value">Zoom</div></div>
        """

        self.assertEqual(
            uni_bonn._parse_detail_context(html)["venue"],
            "Zoom (Link wird später veröffentlicht)",
        )

    def test_welcome_days_categories_are_talks_not_cinema_or_sports(self):
        event = {
            "title": "Welcome Days: Info Wohnraum",
            "description": "Informationen und Fragerunde",
            "category": "International Office,Welcome Days,Studierende",
            "category_key": "cinema",
        }

        uni_bonn._correct_categories([event])

        self.assertEqual(event["category_key"], "talk")

    def test_detail_parser_keeps_nested_markup_and_reorders_address_first_location(self):
        html = """
        <div class="content-item">
          <div class="item-title">Ort:</div>
          <div class="item-value">
            Brühler Str. 7, 53119 Bonn, <strong>Transfer Center enaCom</strong>
          </div>
        </div>
        """

        context = uni_bonn._parse_detail_context(html)

        self.assertEqual(
            context["venue"],
            "Transfer Center enaCom, Brühler Str. 7, 53119 Bonn",
        )

    def test_detail_parser_reads_parenthesised_address_with_pipe(self):
        # uni-bonn.de "Abendveranstaltung: Ein Funken Pluriversum", format since 2026-10-01.
        html = """
        <div class="content-item">
          <div class="item-title">Ort:</div>
          <div class="item-value">Universitätsclub Bonn (Konviktstraße 9 | 53113 Bonn)</div>
        </div>
        """

        venue = uni_bonn._parse_detail_context(html)["venue"]

        self.assertEqual(venue, "Universitätsclub Bonn, Konviktstraße 9, 53113 Bonn")
        resolved = resolve_venue(venue, "Bonn")
        self.assertEqual((resolved.venue, resolved.venue_address), ("Universitätsclub Bonn", "Konviktstraße 9, 53113 Bonn"))

    def test_parenthesised_address_keeps_place_ahead_of_room(self):
        # uni-bonn.de "Bildet Banden!": the address inside the place name is not a street-first value.
        html = """
        <div class="content-item"><div class="item-title">Ort</div>
        <div class="item-value">Zentrales Gleichstellungsbüro der Universität Bonn (Maximilianstraße 22, 53111 Bonn)</div></div>
        <div class="content-item"><div class="item-title">Raum</div><div class="item-value">5. OG</div></div>
        """

        self.assertEqual(
            uni_bonn._parse_detail_context(html)["venue"],
            "Zentrales Gleichstellungsbüro der Universität Bonn, Maximilianstraße 22, 53111 Bonn, 5. OG",
        )

    def test_reviewed_hands_on_series_are_workshops(self):
        events = [
            {
                "title": "Cake Baking Evening",
                "description": (
                    "Backe gemeinsam mit anderen Studierenden leckere Kuchen "
                    "und tauscht Rezepte aus."
                ),
                "category": "International Office,Campus International,Internationaler Club",
                "category_key": "other",
            },
            {
                "title": "Game Design Studio Session - Part 16",
                "description": (
                    "Spieleentwickler*innen stellen Spielideen vor, probieren Prototypen "
                    "aus und entwickeln analoge Spielformate weiter."
                ),
                "category": "Games Community,Innovationen",
                "category_key": "other",
            },
        ]

        uni_bonn._correct_categories(events)

        self.assertEqual([event["category_key"] for event in events], ["workshop", "workshop"])
        self.assertTrue(all(event["category_confidence"] == 1.0 for event in events))
        self.assertTrue(all(event["category_reason"] == "source:workshop" for event in events))

    def test_unrelated_social_and_game_events_are_not_forced_to_workshop(self):
        events = [
            {
                "title": "Chit-Chat Lounge",
                "description": "Gemeinsam andere Studierende kennenlernen.",
                "category": "International Club",
                "category_key": "activities",
            },
            {
                "title": "Public Game Night",
                "description": "Spiele ausprobieren und andere Menschen treffen.",
                "category": "Games Community",
                "category_key": "activities",
            },
        ]

        uni_bonn._correct_categories(events)

        self.assertEqual([event["category_key"] for event in events], ["activities", "activities"])

    def test_place_leading_with_the_room_puts_the_building_first(self):
        # uni-bonn.de "Das neue Schiedsgericht NS-Raubgut", 22.10.2026.
        html = (
            '<div class="content-item"><div class="item-title"><span>Ort</span></div>'
            '<div class="item-value"><span>Auditorium, Kunstmuseum Bonn Helmut-Kohl-Allee 2, D – 53113 Bonn</span></div></div>'
            '<div class="content-item"><div class="item-title"><span>Raum</span></div>'
            '<div class="item-value"><span>Auditorium</span></div></div>'
        )
        venue = uni_bonn._parse_detail_context(html)["venue"]

        self.assertEqual(venue, "Kunstmuseum Bonn Helmut-Kohl-Allee 2, D – 53113 Bonn, Auditorium")
        self.assertEqual(resolve_venue(venue, "Bonn").venue, "Kunstmuseum Bonn")

    def test_source_is_registered_with_stable_id(self):
        self.assertIs(SOURCES["Universität Bonn"], uni_bonn.fetch)
        self.assertEqual(SOURCE_IDS["Universität Bonn"], "uni-bonn")


class InstitutFrancaisSourceTests(unittest.TestCase):
    def setUp(self):
        patch_window(self, datetime(2026, 10, 1), datetime(2026, 10, 31))

    def test_plone_calendar_reads_venue_from_detail_and_drops_download_entry(self):
        requested = []

        def fake_fetch(url, **_kwargs):
            requested.append(url)
            if url == uni_bonn._IFB_ICAL_URL:
                return (IFB_FIXTURES / "calendar.ics").read_text(encoding="utf-8")
            if url == IFB_CINECLUB_URL:
                return (IFB_FIXTURES / "cineclub-detail.html").read_text(encoding="utf-8")
            raise AssertionError(f"unexpected URL {url}")

        with patch.dict("os.environ", {"NRW_EVENTS_DETAIL_CACHE_TTL_HOURS": "0"}), \
                patch("nrw_events.http.fetch_url", side_effect=fake_fetch):
            events = uni_bonn.fetch_institut_francais()

        self.assertEqual([event["title"] for event in events], ["Cinéclub: Petite nature"])
        event = events[0]
        self.assertEqual(event["start_at"], "2026-10-14T19:00+02:00")
        self.assertEqual(event["end_at"], "2026-10-14T20:45+02:00")
        self.assertEqual(
            event["venue"],
            "Institut français Bonn, Adenauerallee 35, 53113 Bonn, Robert-Schuman-Saal (UG)",
        )
        self.assertEqual(event["price"], "kostenlos")
        self.assertEqual(event["link"], IFB_CINECLUB_URL)
        self.assertEqual(event["source_id"], "institut-francais-bonn")
        self.assertEqual(event["category_key"], "cinema")
        self.assertEqual(requested, [uni_bonn._IFB_ICAL_URL, IFB_CINECLUB_URL])

    def test_address_only_place_leads_with_the_room_name(self):
        html = (
            '<div class="content-item"><div class="item-title"><span>Ort</span></div>'
            '<div class="item-value"><span>Colmantstraße 14-16, 53115 Bonn</span></div></div>'
            '<div class="content-item"><div class="item-title"><span>Raum</span></div>'
            '<div class="item-value"><span>LVR Landesmuseum bis Mediathek des Institut français Bonn'
            '</span></div></div>'
        )
        self.assertEqual(
            uni_bonn._parse_detail_context(html)["venue"],
            "LVR Landesmuseum bis Mediathek des Institut français Bonn, Colmantstraße 14-16, 53115 Bonn",
        )

    def test_source_is_registered_with_stable_id(self):
        self.assertIs(SOURCES["Institut français Bonn"], uni_bonn.fetch_institut_francais)
        self.assertEqual(SOURCE_IDS["Institut français Bonn"], "institut-francais-bonn")


if __name__ == "__main__":
    unittest.main()
