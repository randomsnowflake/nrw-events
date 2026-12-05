"""First-party replacements for events previously published only via Bonn.jetzt."""

import json
import unittest
from datetime import datetime
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from nrw_events import common
from nrw_events.bonn_jetzt_fallbacks import partition_bonn_jetzt_fallbacks
from nrw_events.sources import SOURCES, bonn_community, regional_common
from nrw_events.validation import canonicalize_event

from tests.helpers import patch_window

_STW_LISTING = """
<li aria-labelledby="news-headline-259" class="news__item"><a title="Spieleabend"
 href="/internationales-kultur/veranstaltungen/veranstaltung/spieleabend-jeden-1-montag-im-monat">
<time itemprop="datePublished" datetime="05.10.2026"> 05.10.2026 </time>
<h3 id="news-headline-259"><span itemprop="headline">Spieleabend - jeden 1. Montag im Monat</span></h3>
<div itemprop="description" id="news-teaser-259"><p>Jeden 1. Montag im Monat findet in der CAMPO der große Spieleabend statt.</p></div>
</a></li>
"""
_STW_DETAIL = """
<div class="news-text-wrap" itemprop="articleBody"><p>Das Studierendenwerk Bonn veranstaltet eine Spieleabend-Reihe.</p>
<p><strong>Wann: </strong>jeden 1. Montag im Monat, 17 - 22 Uhr</p>
<p><strong>Wo: </strong>CAMPO Campusmensa Poppelsdorf, Endenicher Allee 19, 53115 Bonn</p>
<p><strong>Eintritt:</strong> frei</p></div>
"""
_KB = """
<select id="event-filter-date" class="form-select" name="tx_news_pi1[eventFilter][date]">
<option value="">Alle Termine</option>
<option value="2026-09-27">Sonntag, 27. September 2026</option>
<option value="2026-10-11">Sonntag, 11. Oktober 2026</option>
</select>
<article class="card"><div class="h3 mb-0"> 27. Sept. </div><div class="kb-event-time">10:30 Uhr</div>
<h3 class="mb-0">Titus Dittmann liest</h3></article>
<article class="card"><div class="h3 mb-0"> 11. Okt. </div><h3 class="mb-0">Abschlussfest</h3></article>
"""
_DATENBURG = """<h3>Offener Burgabend</h3><p>Die Datenburg öffnet jeden Dienstag ab 18 Uhr ihre
Tore in der Bornheimer Straße 25 in der Bonner Altstadt und alle interessierten Wesen sind
herzlich eingeladen vorbeizuschauen. Keinerlei Vorwissen benötigt, nur Neugier!</p>"""
_VHS_ROW = """<tr data-href="//www.vhs-bonn.de/x?courseId=484-C-{cid}&rowIndex=1" class="">
<td class="stateIcon"><i class="coursestate {state}"></i></td>
<td class="title"><a href="#" class="title"> Decolonial AI <span class="subtitle">An Indigenous African Perspective</span> </a></td>
<td class="startDate "> Mo., 05.10.2026 <span class="subtitle">18:00 Uhr</span> </td></tr>"""
_VHS_ICAL = """BEGIN:VCALENDAR
BEGIN:VTIMEZONE
DTSTART:19961027T030000
END:VTIMEZONE
BEGIN:VEVENT
DTSTART;TZID=Europe/Berlin:20261005T180000
DTEND;TZID=Europe/Berlin:20261005T193000
SUMMARY:Decolonial AI
LOCATION:VHS\\, Mülheimer Platz 1\\, Raum 3.49\\, Mülheimer Platz 1\\, 53111 Bonn
END:VEVENT
END:VCALENDAR"""


def _bonn_jetzt(**overrides):
    return canonicalize_event({
        "title": "Regelmäßiger Spieleabend", "source": "Bonn.jetzt", "source_id": "bonn-jetzt",
        "start_date": "2026-10-05", "end_date": "2026-10-05",
        "start_at": "2026-10-05T17:00+02:00", "end_at": "2026-10-05T22:00+02:00",
        "time": "17:00–22:00", "venue": "CAMPO Campusmensa Poppelsdorf", "city": "Bonn",
        "link": "https://bonn.jetzt/event/regelmassiger-spieleabend-13", "score": 5.0,
        **overrides,
    })


class BonnJetztPrimarySourceTests(unittest.TestCase):
    def setUp(self):
        patch_window(self, datetime(2026, 9, 27), datetime(2026, 10, 20))

    def test_sources_are_registered(self):
        for name in ("Studierendenwerk Bonn", "Käpt’n Book Lesefest", "Datenburg", "VHS Bonn", "bitcircus101"):
            self.assertIn(name, SOURCES)

    def test_studierendenwerk_reads_listing_date_and_detail_facts(self):
        [event] = bonn_community.events_from_studierendenwerk(_STW_LISTING, lambda _url: _STW_DETAIL)
        self.assertEqual(event["title"], "Spieleabend")
        self.assertEqual(event["start_at"], "2026-10-05T17:00+02:00")
        self.assertEqual(event["time"], "17:00–22:00")
        self.assertEqual(event["venue"], "CAMPO Campusmensa Poppelsdorf")
        self.assertEqual(event["price"], "kostenlos")
        self.assertIn("studierendenwerk-bonn.de", event["link"])

    def test_kaeptn_book_is_one_festival_spanning_its_programme(self):
        [event] = bonn_community.events_from_kaeptn_book(_KB)
        self.assertEqual(event["title"], "Käpt’n Book Lesefest 2026")
        self.assertEqual((event["start_date"], event["end_date"]), ("2026-09-27", "2026-10-11"))
        self.assertIn("mit 2 Lesungen", event["description"])

    def test_kaeptn_book_keeps_finished_edition_in_its_own_year(self):
        # "27. Sept." left the yearless grace window on 2026-10-28 and resolved
        # to 2027, publishing the finished festival as running until 2027-09-27.
        patch_window(self, datetime(2026, 10, 28), datetime(2027, 1, 26))
        [event] = bonn_community.events_from_kaeptn_book(_KB)
        self.assertEqual((event["start_date"], event["end_date"]), ("2026-09-27", "2026-10-11"))
        self.assertEqual(bonn_community.events_from_kaeptn_book(_KB.split("</select>")[1]), [])

    def test_datenburg_expands_published_weekly_opening(self):
        events = bonn_community.events_from_datenburg(_DATENBURG)
        self.assertEqual([e["date"] for e in events], ["2026-09-29", "2026-10-06", "2026-10-13", "2026-10-20"])
        self.assertTrue(all(e["time"] == "18:00" for e in events))
        with self.assertRaises(regional_common.ParserEmptyError):
            bonn_community.events_from_datenburg("<p>geschlossen</p>")

    def test_vhs_keeps_single_session_in_person_courses_only(self):
        rows = "".join((
            _VHS_ROW.format(cid="N1538", state="Course_Bookable_OK"),
            _VHS_ROW.format(cid="N1538ON", state="Course_Bookable_OK"),
            _VHS_ROW.format(cid="N1539", state="Course_NotBookable_CourseCancelled"),
            _VHS_ROW.format(cid="N1540", state="Course_Bookable_OK"),
        ))
        calendars = {"N1538": _VHS_ICAL, "N1540": _VHS_ICAL.replace("END:VCALENDAR", "BEGIN:VEVENT\nEND:VEVENT")}
        events = bonn_community.events_from_vhs(rows, lambda url: calendars[url.split("484-C-")[1].split("/")[0]])
        [event] = events
        self.assertEqual(event["start_at"], "2026-10-05T18:00+02:00")
        self.assertEqual(event["venue"], "Haus der Bildung")
        self.assertEqual(event["venue_address"], "Mülheimer Platz 1, Raum 3.49, 53111 Bonn")
        self.assertEqual(event["link"], "https://www.vhs-bonn.de/kurs/N1538")

    def test_vhs_room_in_its_main_building_counts_as_the_house(self):
        calendar = _VHS_ICAL.replace("VHS\\, Mülheimer Platz 1\\, Raum 3.49", "Mülheimer Platz 1\\, Garten der Bildung")
        self.assertNotEqual(calendar, _VHS_ICAL)
        [event] = bonn_community.events_from_vhs(_VHS_ROW.format(cid="N1538", state="Course_Bookable_OK"), lambda _url: calendar)
        self.assertEqual(event["venue"], "Haus der Bildung")

    def test_vhs_searches_the_import_window_and_reads_both_pages(self):
        patch_window(self, datetime(2026, 12, 5), datetime(2027, 1, 1))
        requests = []

        def listing(url, *, timeout):
            query = parse_qs(urlsplit(url).query)
            page = int(query["filters[page]"][0])
            requests.append(page)
            params = json.loads(query["filters[params]"][0])
            self.assertNotIn("catId", params)
            self.assertEqual(params["startDate"], {
                "fromDate": "2026-12-05T00:00:00", "toDate": "2027-01-01T23:59:59",
            })
            course_id = {1: "N1519", 2: "N1320"}[page]
            row = _VHS_ROW.format(cid=course_id, state="Course_Bookable_OK").replace("05.10.2026", "07.12.2026")
            return f'''<table class="table vhs events" data-pages="2">{row}</table>
<li class="active"><a data-page="{page}" href="#kursliste">{page}</a></li>'''

        calendar = _VHS_ICAL.replace("20261005", "20261207")
        with patch.object(common, "fetch_url", side_effect=listing), patch.object(
            bonn_community, "fetch_detail_url", return_value=calendar,
        ), patch.object(common, "log_source_error") as error:
            events = bonn_community.fetch_vhs()
        self.assertEqual(requests, [1, 2])
        self.assertEqual([e["link"].rsplit("/", 1)[-1] for e in events], ["N1519", "N1320"])
        error.assert_not_called()

        # A stale cache can return page one when the client asks for page two.
        first_page = listing(bonn_community._vhs_list_url(bonn_community._VHS_SEARCH_URL, 1), timeout=0)
        with patch.object(common, "fetch_url", return_value=first_page) as fetch, patch.object(
            bonn_community, "fetch_detail_url", return_value=calendar,
        ) as detail, patch.object(common, "log_source_error") as error:
            [event] = bonn_community.fetch_vhs()
        self.assertTrue(event["link"].endswith("/N1519"))
        self.assertEqual(fetch.call_count, 2)
        detail.assert_called_once()
        self.assertIsInstance(error.call_args.args[1], regional_common.ParserEmptyError)

    def test_vhs_only_accepts_explicitly_empty_first_page(self):
        empty = ('<div class="message notice" data-editable data-uid="vhsconnect-courselist-noresult">'
                 'Es konnten keine zum Suchwort passenden Kurse gefunden werden.</div>')
        for html, healthy in ((empty, True), ("<html>Unknown layout</html>", False)):
            with self.subTest(healthy=healthy), patch.object(common, "fetch_url", return_value=html), \
                 patch.object(common, "log_source_error") as error:
                self.assertEqual(bonn_community.fetch_vhs(), [])
                self.assertEqual(error.called, not healthy)

    def test_bitcircus_keeps_only_own_space(self):
        now = datetime.now()
        props = {"LOCATION": "Dorotheenstr. 101, 53111 Bonn"}
        self.assertTrue(bonn_community._at_bitcircus(props, now, now))
        for private in ({"CLASS": "PRIVATE"}, {"DESCRIPTION": "Geschlossene Gesellschaft - Teilnahme nur für geladene Gäste"}):
            self.assertFalse(bonn_community._at_bitcircus({**props, **private}, now, now))
        for location in ("Bornheimer Straße 25", "Dorotheenstraße 101a", "Dorotheenstraße 103"):
            self.assertFalse(bonn_community._at_bitcircus({"LOCATION": location}, now, now))

    def test_primary_replaces_bonn_jetzt_and_inherits_its_id(self):
        [primary] = bonn_community.events_from_studierendenwerk(_STW_LISTING, lambda _url: _STW_DETAIL)
        primary = canonicalize_event(primary)
        fallback = _bonn_jetzt()
        kept, replaced = partition_bonn_jetzt_fallbacks([fallback, primary])
        self.assertEqual([e.source_id for e in kept], ["studierendenwerk-bonn"])
        self.assertEqual(replaced, [fallback])
        self.assertTrue(kept[0].previous_event_ids)

    def test_bonn_jetzt_stays_without_matching_primary(self):
        [primary] = bonn_community.events_from_studierendenwerk(_STW_LISTING, lambda _url: _STW_DETAIL)
        primary = canonicalize_event(primary)
        for fallback in (
            _bonn_jetzt(title="Blinde Kuh"),
            _bonn_jetzt(start_date="2026-10-06", end_date="2026-10-06",
                        start_at="2026-10-06T17:00+02:00", end_at="2026-10-06T22:00+02:00"),
            _bonn_jetzt(start_at="2026-10-05T19:30+02:00"),
            _bonn_jetzt(venue="Fabrik45"),
            _bonn_jetzt(city="Köln"),
        ):
            with self.subTest(fallback=fallback.title):
                kept, replaced = partition_bonn_jetzt_fallbacks([fallback, primary])
                self.assertEqual(replaced, [])
                self.assertEqual(len(kept), 2)

    def test_aggregator_never_replaces_bonn_jetzt(self):
        other = canonicalize_event({**_bonn_jetzt().to_dict(), "source": "Meetup", "source_id": "meetup"})
        _kept, replaced = partition_bonn_jetzt_fallbacks([_bonn_jetzt(), other])
        self.assertEqual(replaced, [])


if __name__ == "__main__":
    unittest.main()
