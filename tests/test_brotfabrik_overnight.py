"""The Brotfabrik programme API omits the overnight end on New Year's Eve."""

import json
import unittest
from datetime import datetime
from unittest.mock import patch

from nrw_events import run_state
from nrw_events.identity import event_id
from nrw_events.sources import bonn_venues as source
from nrw_events.validation import canonicalize_event

# Relevant fields from alleVer.php (2026-12-23), ID 48080, and the
# original detail heading at https://www.brotfabrik-theater.de/silvester-2/.
ITEM = {
    "ID": "48080",
    "Titel": "Silvester @Brotfabrik",
    "Beschreibung": "Infos und Tickets auf der Theater Seite",
    "Ort": "",
    "Datum": "2026-12-31",
    "Uhrzeit": "20:00:00",
    "Url": "https://www.brotfabrik-theater.de/silvester-2/",
    "Gewerk": "Theater",
    "Datumbis": "0000-00-00",
}
HEADING = '<h3 class="wp-block-heading">31. Dezember 2026<br>Einlass: 20.00 Uhr<br>Ende: 05.00 Uhr</h3>'
HTML = f'<div class="entry-content" itemprop="text"><h2>@Brotfabrik</h2>{HEADING}<p><strong><em>Party</em></strong></p></div><footer></footer>'


class BrotfabrikOvernightTests(unittest.TestCase):
    def test_fetch_preserves_identity_and_rolls_end_into_next_year(self):
        with patch.object(run_state, "TODAY", datetime(2026, 12, 23)), patch.object(run_state, "END_DATE", datetime(2027, 1, 19)):
            [before] = source.events_from_brotfabrik_items([ITEM])
            with patch.object(source.common, "fetch_url", return_value=json.dumps([ITEM])), patch.object(source.common, "fetch_detail_url", return_value=HTML):
                [after] = source._fetch_brotfabrik()
        self.assertEqual(before["time"], "20:00")
        self.assertFalse(before["end_at"])
        fixed = canonicalize_event(after)
        self.assertEqual(fixed["time"], "20:00–05:00")
        self.assertEqual(fixed["start_at"], "2026-12-31T20:00+01:00")
        self.assertEqual(fixed["end_at"], "2027-01-01T05:00+01:00")
        self.assertEqual(fixed["end_date"], "2027-01-01")
        self.assertEqual(event_id(before), "silvester-brotfabrik-93b17f0bc3")
        self.assertEqual(event_id(after), event_id(before))
        self.assertEqual(after["category_key"], before["category_key"])

    def test_only_matching_unambiguous_heading_provides_end(self):
        [event] = source.events_from_brotfabrik_items([ITEM])
        variants = (
            HTML.replace("31. Dezember", "30. Dezember"),
            HTML.replace("20.00 Uhr", "19.00 Uhr"),
            HTML.replace("Ende: 05.00 Uhr", "Beginn: 05.00 Uhr"),
            HTML.replace("05.00 Uhr", "20.00 Uhr"),
            HTML.replace("05.00 Uhr", "25.00 Uhr"),
            HTML.replace(HEADING, HEADING + HEADING.replace("05.00", "06.00")),
        )
        for html in variants:
            with self.subTest(html=html):
                self.assertEqual(source._brotfabrik_theatre_context(html, event), {})
        already_timed = {**event, "end_at": "2027-01-01T03:00+01:00", "end_date": "2027-01-01"}
        self.assertEqual(source._brotfabrik_theatre_context(HTML, already_timed), {})
        same_day = source._brotfabrik_theatre_context(HTML.replace("05.00 Uhr", "22.30 Uhr"), event)
        self.assertEqual(same_day["schedule"]["end_at"], "2026-12-31T22:30+01:00")
