"""Two January city tours also advertised by the carnival committee (2026-12-28)."""
from datetime import datetime
from itertools import permutations
from unittest import TestCase

from nrw_events import common, exhibition_runs, report
from nrw_events.duplicate_identity import events_are_duplicates
from nrw_events.identity import event_id
from nrw_events.sources import karneval_in_bonn
from nrw_events.validation import canonicalize_event

from tests.helpers import patch_window

_CITY = "https://www.bonn.de/veranstaltungskalender/veranstaltungen/hauptkalender/bonn-information/jecke-moehneverzaell"
_TITLE = "Stadtrundgang „Möhneverzäll – auf den Spuren der Weiberfastnacht“"
_FEST = (
    ("09", "49d29df7-fc91-4fe8-b1d5-66fa4f6327f0", _TITLE),
    ("16", "a78c03a4-885f-4c98-85c6-e29bd871d59f", _TITLE + " mit Empfang der Wäscherprinzessin"),
)


class MoehneverzaellTests(TestCase):
    def setUp(self):
        patch_window(self, datetime(2026, 12, 28), datetime(2027, 1, 24))
        # Source calendar card structure from 28 December. The organizer's
        # official city detail is represented by the verified public fields.
        cards = "".join(
            f'<article><h3 class="text-xl font-semibold">'
            f'<a href="/aktuell/termine/{uid}">{title}</a></h3>'
            f'<div class="mt-1 text-sm opacity-70">{day}.01.2027, 12:00 Uhr'
            '<span> · Treffpunkt Rathaus Beuel</span></div>'
            '<div class="md mt-3 "><p>Veranstalter: Bonn Information</p>'
            '<p>VVK: www.bonn.de/karneval</p></div></article>'
            for day, uid, title in _FEST
        )
        self.fest = [canonicalize_event(row) for row in karneval_in_bonn.events_from_html(cards)]
        self.city = []
        for day, _, _ in _FEST:
            row = common.make_event(
                "Karnevalistische Fußführung durch Beuel", datetime(2027, 1, int(day), 12),
                datetime(2027, 1, int(day), 14), "Start am Rathaus Beuel", "Bonn-Beuel",
                "Möhneverzäll: Rundgang vom Rathaus Beuel zum Heimatmuseum mit Empfang der Wäscherprinzessin.",
                _CITY, "Bonn.de Events", "Führung/Rundgang, Karneval", time_text="12:00–14:00",
                source_id="bonn-de-events", link_kind="detail", default_category_key="outdoor", category_locked=True,
            )
            row.update(venue_address="Friedrich-Breuer-Straße 68-70, 53225 Bonn",
                       organizer="Bonn Information", price="15,00 €")
            self.city.append(canonicalize_event(row))
        self.assertEqual([event_id(row) for row in self.fest], [
            "stadtrundgang-moehneverzaell-auf-den-spuren-der-weiberfa-f253ae6aac",
            "stadtrundgang-moehneverzaell-auf-den-spuren-der-weiberfa-0f1704115e",
        ])
        self.assertEqual([event_id(row) for row in self.city], [
            "karnevalistische-fussfuehrung-durch-beuel-18b493dfdc",
            "karnevalistische-fussfuehrung-durch-beuel-156511cdb1",
        ])

    def test_each_occurrence_keeps_organizer_schedule_and_both_links(self):
        # Location enrichment supplies a different address spelling;
        # one published calendar also displays a guessed 13:00 end on Jan 16.
        enriched = [canonicalize_event({**row.to_dict(),
            "venue_address": "Friedrich-Breuer-Straße 65, 53225 Bonn",
            "end_at": f"{row.start_date}T{clock}+01:00",
        }) for row, clock in zip(self.fest, ("14:00", "13:00"), strict=True)]
        for mirrors in (self.fest, enriched):
            for order in permutations([*self.city, *mirrors]):
                merged = report.deduplicate(list(order))
                self.assertEqual(len(merged), 2)
                for original, mirror in zip(self.city, mirrors, strict=True):
                    winner = next(row for row in merged if row.start_date == original.start_date)
                    self.assertEqual(event_id(winner), event_id(original))
                    self.assertEqual(winner.source_id, "bonn-de-events")
                    self.assertEqual(winner.end_at, original.end_at)
                    self.assertEqual(winner.price, original.price)
                    self.assertEqual(winner.venue_address, original.venue_address)
                    self.assertEqual(winner.description, original.description)
                    self.assertEqual(set(winner.source_links), {original.link, mirror.link})
                    self.assertIn(event_id(mirror), winner.previous_event_ids)
                    self.assertIn(event_id(mirror), winner.merged_event_ids)

    def test_published_run_redirects_both_committee_pages(self):
        # The city's two dates publish as one run; the retired pages must follow it.
        previous = {"events": [
            {**row.to_dict(), "event_id": event_id(row)} for row in (self.city[0], *self.fest)
        ]}
        run, = exhibition_runs.merge_exhibition_opening_days(
            report.deduplicate([*self.city, *self.fest]), previous,
        )
        self.assertEqual((run.start_date, run.end_date), ("2027-01-09", "2027-01-16"))
        self.assertEqual(len(run.daily_schedule), 2)
        self.assertLessEqual({event_id(row) for row in self.fest}, set(run.previous_event_ids))

    def test_other_dates_clocks_places_and_publishers_stay_separate(self):
        for original, mirror in zip(self.city, self.fest, strict=True):
            for change in (
                {"title": "Anderer Stadtrundgang"},
                {"city": "Köln"}, {"venue": "Rheinaue"},
                {"venue_address": "Friedrich-Breuer-Straße 999, 53225 Bonn"},
                {"end_at": f"{mirror.start_date}T15:00+01:00"},
                {"link": "https://karneval-in-bonn.de/aktuell/termine/other"},
                {"source_id": "sibling-calendar"},
                {"start_at": f"{mirror.start_date}T13:00+01:00", "time": "13:00"},
                {"date": "2027-01-23", "start_date": "2027-01-23", "end_date": "2027-01-23",
                 "start_at": "2027-01-23T12:00+01:00"},
            ):
                with self.subTest(change=change):
                    other = canonicalize_event({**mirror.to_dict(), **change})
                    self.assertFalse(events_are_duplicates(original, other))
                    self.assertFalse(events_are_duplicates(other, original))
                    self.assertEqual(len(report.deduplicate([original, other])), 2)
        self.assertFalse(events_are_duplicates(self.city[0], self.fest[1]))
        self.assertFalse(events_are_duplicates(self.city[1], self.fest[0]))
