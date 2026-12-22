import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from nrw_events import common, config, detail_cache, run_state
from nrw_events.deduplication import deduplicate
from nrw_events.retention_policy import _publication_filter_reason
from nrw_events.sources import studiobuehne_siegburg
from nrw_events.validation import canonicalize_event

from tests.helpers import patch_window

FIXTURES = Path(__file__).parent / "fixtures" / "studiobuehne-siegburg"
PLAY = "https://www.theaterseite.de/spielplan/vorstellung/"


def _page(url, **_kwargs):
    return (FIXTURES / f"{url.rstrip('/').rsplit('/', 1)[-1]}.html").read_text(encoding="utf-8")


class StudiobuehneSiegburgTests(unittest.TestCase):
    def setUp(self):
        patch_window(self, datetime(2026, 12, 22), datetime(2027, 6, 30))
        self.listing = (FIXTURES / "spielplan.html").read_text(encoding="utf-8")

    def _events(self, html=None, fetcher=_page):
        with patch.object(detail_cache, "fetch_detail_url", side_effect=fetcher) as fetch:
            events = studiobuehne_siegburg.events_from_html(html or self.listing)
        self.fetches = fetch.call_count
        return events

    def test_reads_every_performance_with_play_link_place_and_availability(self):
        events = self._events()
        self.assertEqual(
            [(e["start_at"][:16], e["title"], e["venue"], e["venue_address"], e["category_key"], e.get("availability", "")) for e in events],
            [
                ("2026-12-31T19:00", "Dinner for One", "Kranz Parkhotel", "Mühlenstraße 32-44, 53721 Siegburg", "stage", "SoldOut"),
                ("2027-01-15T19:30", "Der Tatortreiniger Folge 2", "Studiobühne Siegburg", "Grimmelsgasse 4, 53721 Siegburg", "stage", "SoldOut"),
                ("2027-01-22T19:30", "Der Tatortreiniger Folge 2", "Studiobühne Siegburg", "Grimmelsgasse 4, 53721 Siegburg", "stage", ""),
                ("2027-02-21T11:00", "Robin Hood", "Studiobühne Siegburg", "Grimmelsgasse 4, 53721 Siegburg", "stage", ""),
                ("2027-03-04T19:30", "Chor.Klang.Bühne", "Studiobühne Siegburg", "Grimmelsgasse 4, 53721 Siegburg", "concert", ""),
            ],
        )
        self.assertEqual(self.fetches, 7)  # one page per play plus one booking page per bookable date
        # The regular tier, never the voluntary 45 € "Verantwortung" or the 0 € ALG2 ticket.
        self.assertEqual([event["price"] for event in events], ["", "", "30,00 €", "15,00 €", "15,00 €"])
        canonical = [canonicalize_event(event) for event in events]
        self.assertEqual([event.admission["amount"] for event in canonical], [None, None, 30, 15, 15])
        self.assertEqual({(event.venue_latitude, event.venue_longitude) for event in canonical[1:]}, {(50.7992058, 7.2086819)})
        self.assertEqual(events[0]["link"], f"{PLAY}dinner-for-one/")
        self.assertIn("Sherwood Forest", events[3]["description"])
        self.assertNotIn("Schulen", events[3]["description"])
        for event in events:
            # Robin Hood's "Kindheit"/"Familie" copy would otherwise fall below the score floor.
            self.assertEqual(_publication_filter_reason(canonicalize_event(event), config.RuntimeConfig()), "", event["title"])

    def test_unreadable_play_page_keeps_the_date_but_claims_no_venue(self):
        with patch.object(run_state, "log_source_error") as log:
            events = self._events(fetcher=OSError("down"))
        self.assertEqual(len(events), 5)
        self.assertEqual({event["venue"] for event in events}, {""})
        self.assertIn("Kranz Parkhotel", events[0]["description"])  # the listing's own teaser
        self.assertEqual(log.call_count, 7)

    def test_a_cancelled_date_is_not_published_as_scheduled(self):
        # Constructed: no cancelled row was online on 2026-12-22.
        html = self.listing.replace(
            '<button class="btn btn-default" disabled="disabled">Ausverkauft</button>',
            '<button class="btn btn-default" disabled="disabled">Abgesagt</button>', 1,
        )
        events = self._events(html)
        self.assertEqual([event["status"] for event in events], ["cancelled"] + ["scheduled"] * 4)

    def test_only_a_listing_without_any_date_is_a_healthy_season_break(self):
        for html, errors in (
            ('<div class="theater listing"><ul class="plays-overview"></ul></div>', 0),
            (self.listing.replace("table-row", "renamed"), 1),
        ):
            with self.subTest(errors=errors), patch.object(common, "fetch_url", return_value=html), \
                    patch.object(common, "log_source_error") as log:
                self.assertEqual(studiobuehne_siegburg.fetch(), [])
                self.assertEqual(log.call_count, errors)

    def test_city_calendar_copies_fold_into_the_theatres_own_record(self):
        own = [canonicalize_event(event) for event in self._events()]

        def copy(title, day, hour, venue, slug):
            event = common.make_event(
                title, datetime.fromisoformat(f"{day}T{hour}"), None, venue, "Siegburg",
                # Concert and festival wording outscores the theatre's own row.
                "Theaterabend mit Konzert, Musik und Festival in Siegburg.",
                f"https://events.siegburg.de/Veranstaltungen/{slug}.html", "Siegburg", "", 1.0, hour, source_id="siegburg",
            )
            return canonicalize_event(event)

        copies = [
            copy("Dinner for One", "2026-12-31", "19:00", "Kranz Parkhotel", "Dinner-for-One"),
            copy("Der Tatortreiniger - Folge 2", "2027-01-22", "19:30", "Studiobühne Siegburg im Kaufhof", "Der-Tatortreiniger-Folge-2"),
        ]
        self.assertGreater(copies[1].score, own[2].score)
        for rows in (own + copies, copies + own):
            result = deduplicate(rows)
            self.assertEqual({event.source for event in result}, {"Studiobühne Siegburg"})
            self.assertEqual(len(result), 5)
            self.assertTrue(all(event.link.startswith(PLAY) for event in result))


if __name__ == "__main__":
    unittest.main()
