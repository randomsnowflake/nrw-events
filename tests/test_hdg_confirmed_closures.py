"""Reviewed holiday closures must not expand into bookable weekly museum tours."""

from datetime import datetime
from unittest import TestCase

from nrw_events.identity import event_id
from nrw_events.sources import haus_der_geschichte

from tests.helpers import patch_window

# The museum's weekly public-tour section, checked 28 December 2026. The
# separate visitor-information page documents the three dated closures.
_PUBLIC_TOURS = """
<h4>Begleitungen zur Wechselausstellung „Nach Hitler“</h4>
<p><strong>Öffentliche Begleitungen</strong><br>
Am Donnerstag, Samstag und Sonntag jeweils um 15 Uhr.<br>
Eine Anmeldung ist erforderlich:
<a href="https://bonn-ticket.hdg.de/#/museum/2">zum Buchungsportal</a></p>
<h4>Begleitungen im Museumsgarten</h4>
<p><strong>Öffentliche Begleitungen</strong><br>
Samstag und Sonntag, jeweils um 14:30 Uhr.<br>
Eine Anmeldung ist erforderlich:
<a href="https://bonn-ticket.hdg.de/#/exhibition/11">zum Buchungsportal</a></p>
"""


class HdGConfirmedClosureTests(TestCase):
    def test_new_year_weekly_occurrences_exclude_closed_new_years_eve(self):
        patch_window(self, datetime(2026, 12, 28), datetime(2027, 1, 10))
        events = haus_der_geschichte.guided_tours_from_html(_PUBLIC_TOURS)
        self.assertEqual(
            [row["start_date"] for row in events if row["title"] == "Öffentliche Begleitung „Nach Hitler“"],
            ["2027-01-02", "2027-01-03", "2027-01-07", "2027-01-09", "2027-01-10"],
        )
        self.assertEqual(
            [row["start_date"] for row in events if row["title"] == "Öffentliche Begleitung im Museumsgarten"],
            ["2027-01-02", "2027-01-03", "2027-01-09", "2027-01-10"],
        )
        self.assertTrue(all(row["source_id"] == "haus-der-geschichte-begleitungen" for row in events))
        self.assertEqual(len({event_id(row) for row in events}), len(events))
        self.assertTrue(all(row["price"] == "kostenlos" for row in events))

    def test_carnival_thursday_closure_preserves_nearby_actual_weekly_days(self):
        patch_window(self, datetime(2027, 2, 1), datetime(2027, 2, 11))
        events = haus_der_geschichte.guided_tours_from_html(_PUBLIC_TOURS)
        self.assertEqual(
            [row["start_date"] for row in events if row["title"] == "Öffentliche Begleitung „Nach Hitler“"],
            ["2027-02-06", "2027-02-07", "2027-02-11"],
        )
        self.assertNotIn("2027-02-08", {row["start_date"] for row in events})

    def test_dated_closures_do_not_turn_into_general_weekday_or_holiday_rules(self):
        patch_window(self, datetime(2026, 12, 28), datetime(2027, 2, 11))
        # Deliberate synthetic schedule exercises Monday/Friday independently
        # of the currently advertised dates; New Year's Day is confirmed open.
        html = _PUBLIC_TOURS.replace("Am Donnerstag, Samstag und Sonntag", "Am Montag, Donnerstag, Freitag, Samstag und Sonntag")
        events = haus_der_geschichte.guided_tours_from_html(html)
        days = {row["start_date"] for row in events if row["title"] == "Öffentliche Begleitung „Nach Hitler“"}
        self.assertTrue({"2026-12-31", "2027-02-04", "2027-02-08"}.isdisjoint(days))
        self.assertTrue({"2027-01-01", "2027-01-04", "2027-02-01", "2027-02-11"}.issubset(days))
