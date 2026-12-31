import json
import unittest
from datetime import datetime
from unittest.mock import patch

from nrw_events import common, run_state
from nrw_events.health import SourceResult
from nrw_events.retention_policy import _retention_labels
from nrw_events.sources import (
    SOURCES,
    bonn,
    bonn_venues,
    bonnjetzt,
    bundeskunsthalle,
    haus_der_geschichte,
    kunstmuseum_bonn,
    regional_feeds,
    regional_ionas4,
    regional_tourism,
    requested_venues,
)

from tests.helpers import patch_window


class SourceParserTests(unittest.TestCase):
    def setUp(self):
        self.bonn_cache_env = patch.dict(
            "os.environ", {"NRW_EVENTS_DETAIL_CACHE_TTL_HOURS": "0"}
        )
        self.bonn_cache_env.start()
        bonn._reset_detail_context_cache()
        patch_window(self, datetime(2026, 6, 9), datetime(2026, 6, 21))

    def tearDown(self):
        bonn._reset_detail_context_cache()
        self.bonn_cache_env.stop()
    def test_bonn_events_json_tolerates_appended_server_log_noise(self):
        raw = '[{"title":"Bonner Konzert","category":["Musik/Konzert"],"startDate":"2026-06-12 20:00:00","endDate":"2026-06-12 22:00:00","locationName":"Harmonie","locationAddress":"Frongasse 28, 53121 Bonn","link":"https://www.bonn.de/event.php"}[2026-06-30T09:50:55.650330+02:00] sitekit-logger.ALERT: disk full'

        events = bonn._loads_event_items(raw)

        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["title"], "Bonner Konzert")

    def test_bonn_events_json_merges_rss_when_json_is_truncated(self):
        json_payload = '[{"title":"Bonner Konzert","category":["Musik/Konzert"],"startDate":"2026-06-12 20:00:00","endDate":"2026-06-12 22:00:00","locationName":"Harmonie","locationAddress":"Frongasse 28, 53121 Bonn","link":"https://www.bonn.de/event.php"}[2026-06-30T09:50:55.650330+02:00] sitekit-logger.ALERT: disk full'
        rss_payload = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
  <item><title>Eintritt frei: Ausstellung im Stadtmuseum</title><link>https://www.bonn.de/rss-event.php</link><pubDate>Fri, 12 Jun 2026 00:00:00 +0200</pubDate></item>
</channel></rss>"""

        def fake_fetch(url, *args, **kwargs):
            return rss_payload if "sp%3Aout=rss" in url else json_payload

        with patch("nrw_events.common.fetch_url", side_effect=fake_fetch), \
             patch("nrw_events.sources.bonn._venue_points", return_value={}):
            events = bonn.fetch_events_json()

        self.assertEqual([event["source"] for event in events], ["Bonn.de Events", "Bonn.de Events"])
        self.assertEqual(events[1]["title"], "Eintritt frei: Ausstellung im Stadtmuseum")
        self.assertEqual(events[1]["price"], "kostenlos")

    def test_bonn_events_skip_paginated_listings_by_default(self):
        requested = []

        def fake_fetch(url, *args, **kwargs):
            requested.append(url)
            if "sp%3Aout=rss" in url:
                return '<?xml version="1.0"?><rss version="2.0"><channel></channel></rss>'
            return "[]"

        with patch("nrw_events.common.fetch_url", side_effect=fake_fetch), \
             patch("nrw_events.sources.bonn._venue_points", return_value={}):
            bonn.fetch_events()

        # RSS and the first (empty) RSS window page: no calendar listing pagination,
        # and no request to the retired citykey JSON feed.
        self.assertEqual(len(requested), 2)
        self.assertFalse(any("citykey/events-json.php" in url for url in requested))
        self.assertFalse(any("sp%3Aout" not in url and "veranstaltungskalender.php" in url for url in requested))

    def test_bonn_events_json_preserves_free_admission_category(self):
        payload = [
            {
                "title": "SSF Bonn Play Stations Spiel und Spaß im Sportpark Nord",
                "description": "",
                "category": ["Bonn", "Sport", "Familien/Kinder", "Kostenlos"],
                "startDate": "2026-06-12 12:00:00",
                "endDate": "2026-06-12 17:00:00",
                "locationName": "Sportpark Nord",
                "locationAddress": "Kölnstr 250, 53117, Bonn",
                "link": "https://www.bonn.de/play-stations.php",
                "hasStartTime": True,
                "hasEndTime": True,
            },
            {
                "title": "Rallye im Botanischen Garten",
                "description": "",
                "category": ["Bonn", "Ferienaktion", "Kostenlos"],
                "startDate": "2026-06-13 14:00:00",
                "endDate": "2026-06-13 16:00:00",
                "locationName": "Haus der Jugend",
                "locationAddress": "Reuterstr. 100, 53129, Bonn",
                "link": "https://www.bonn.de/rallye.php",
                "hasStartTime": True,
                "hasEndTime": True,
            },
            {
                "title": "Limes-Geburtstag",
                "description": "Es werden kostenlose Führungen angeboten.",
                "category": ["Bonn", "Bonn-Information", "Kultur", "Tourismus", "Kostenlos"],
                "startDate": "2026-06-14 11:00:00",
                "endDate": "2026-06-14 16:00:00",
                "locationName": "Präsentationsfläche",
                "locationAddress": "Graurheindorfer Straße 10, 53111, Bonn",
                "link": "https://www.bonn.de/limes.php",
                "hasStartTime": True,
                "hasEndTime": True,
            },
        ]

        with patch("nrw_events.common.fetch_url", return_value=__import__("json").dumps(payload)), \
             patch("nrw_events.sources.bonn._venue_points", return_value={}):
            events = bonn.fetch_events_json()

        self.assertEqual([event["title"] for event in events], [
            "SSF Bonn Play Stations Spiel und Spaß im Sportpark Nord",
            "Rallye im Botanischen Garten",
            "Limes-Geburtstag",
        ])
        self.assertEqual([event["price"] for event in events], ["kostenlos", "kostenlos", "kostenlos"])
        self.assertEqual(events[0]["category_key"], "sports")
        self.assertEqual(events[1]["category_key"], "kids")
        self.assertEqual(events[2]["category_key"], "outdoor")
        self.assertTrue(all(event["score"] >= 0.4 for event in events))

    @patch.dict("os.environ", {"NRW_EVENTS_BONN_CALENDAR_LISTINGS": "1"})
    def test_bonn_events_read_calendar_listing_without_citykey_json(self):
        listing_payload = """
<nav class="SP-Pagination" data-sp-pagination="{&quot;max&quot;:1}"></nav>
<article class="SP-Teaser">
  <a class="SP-Teaser__inner" href="/veranstaltungskalender/veranstaltungen/hauptkalender/extern/kostenloser-Eintritt-Sundowner-Bar.php">
    <span class="SP-Kicker__text">Ausstellung | Fest/Festival</span>
    <div class="SP-Scheduling"><span><span class="SP-Scheduling__date">12.06.2026</span></span></div>
    <h1 class="SP-Teaser__headline">kostenloser Eintritt: Sundowner Bar auf dem Dach der Bundeskunsthalle</h1>
  </a>
</article>
<article class="SP-Teaser">
  <a class="SP-Teaser__inner" href="/veranstaltungskalender/veranstaltungen/hauptkalender/extern/Taste-Of-Woodstock-Musik-im-Park.php">
    <span class="SP-Kicker__text">Musik/Konzert</span>
    <div class="SP-Scheduling"><span><span class="SP-Scheduling__date">12.06.2026</span><span class="SP-Scheduling__time"> 19:00 Uhr</span></span></div>
    <h1 class="SP-Teaser__headline">Taste Of Woodstock - Musik im Park</h1>
  </a>
</article>
<article class="SP-Teaser">
  <a class="SP-Teaser__inner" href="/veranstaltungskalender/veranstaltungen/hauptkalender/extern/Seniorentreff-Gesund-und-Fit-im-Alter-.php">
    <span class="SP-Kicker__text">Treffen/Austausch</span>
    <div class="SP-Scheduling"><span><span class="SP-Scheduling__date">12.06.2026</span><span class="SP-Scheduling__time"> 14:00 Uhr</span></span></div>
    <h1 class="SP-Teaser__headline">Seniorentreff &quot;Gesund und Fit im Alter&quot;</h1>
  </a>
</article>
""" + "".join(
            f"""
<article class="SP-Teaser">
  <a class="SP-Teaser__inner" href="/veranstaltungskalender/veranstaltungen/hauptkalender/extern/bonner-konzert-{index}.php">
    <span class="SP-Kicker__text">Musik/Konzert</span>
    <div class="SP-Scheduling"><span><span class="SP-Scheduling__date">12.06.2026</span><span class="SP-Scheduling__time"> 19:00 Uhr</span></span></div>
    <h1 class="SP-Teaser__headline">Bonner Konzert {index}</h1>
  </a>
</article>
"""
            for index in range(17)
        )

        json_payload = __import__("json").dumps([{
            "title": "Seniorentreff \"Gesund und Fit im Alter\"",
            "description": "",
            "category": ["Treffen/Austausch", "Kostenlos"],
            "startDate": "2026-06-12 14:00:00",
            "endDate": "2026-06-12 17:00:00",
            "locationName": "Fachstelle Alter und Pflege",
            "locationAddress": "Flemingstraße 2, 53123 Bonn",
            "link": "https://www.bonn.de/veranstaltungskalender/veranstaltungen/hauptkalender/extern/Seniorentreff-Gesund-und-Fit-im-Alter-.php",
            "hasStartTime": True,
            "hasEndTime": True,
        }])
        rss_payload = '<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel></channel></rss>'
        fetched_urls = []

        def fake_fetch(url, *args, **kwargs):
            fetched_urls.append(url)
            if "events-json" in url:
                return json_payload
            if "sp%3Aout=rss" in url:
                return rss_payload
            if "veranstaltungskalender.php" in url:
                return listing_payload
            if "Seniorentreff-Gesund-und-Fit-im-Alter" in url:
                return '<div data-sp-table class="SP-Paragraph"><p>Gedächtnistraining, seniorengerechte Bewegung und Anregungen für Ernährung, Kultur und Zeitgeschehen, Gesellschaftsspiele und Kaffeezeit.</p></div>'
            if "/veranstaltungskalender/veranstaltungen/" in url:
                return '<div class="SP-ArticleHeader__intro">Konzert in Bonn.</div>'
            raise AssertionError(f"unexpected URL {url}")

        with patch("nrw_events.common.fetch_url", side_effect=fake_fetch), \
             patch("nrw_events.sources.bonn._venue_points", return_value={}):
            events = bonn.fetch_events()

        titles = [event["title"] for event in events]
        self.assertIn("Sundowner Bar auf dem Dach der Bundeskunsthalle", titles)
        self.assertIn("Taste Of Woodstock - Musik im Park", titles)
        self.assertIn('Seniorentreff "Gesund und Fit im Alter"', titles)
        self.assertTrue(all(event["source"] == "Bonn.de Events" for event in events))
        senior_meeting = next(event for event in events if event["title"] == 'Seniorentreff "Gesund und Fit im Alter"')
        self.assertEqual(senior_meeting["start_at"], "2026-06-12T14:00+02:00")
        self.assertFalse(any("events-json" in url for url in fetched_urls))
        self.assertTrue(any("sp%3Aout=rss" in url for url in fetched_urls))

    @patch.dict("os.environ", {"NRW_EVENTS_BONN_CALENDAR_LISTINGS": "1"})
    def test_bonn_events_falls_back_when_only_free_listing_has_coverage(self):
        free_listing_payload = """
<nav class="SP-Pagination" data-sp-pagination="{&quot;max&quot;:1}"></nav>
""" + "".join(
            f"""
<article class="SP-Teaser">
  <a class="SP-Teaser__inner" href="/veranstaltungskalender/veranstaltungen/hauptkalender/extern/free-event-{index}.php">
    <span class="SP-Kicker__text">Musik/Konzert</span>
    <div class="SP-Scheduling"><span><span class="SP-Scheduling__date">12.06.2026</span></span></div>
    <h1 class="SP-Teaser__headline">Eintritt frei: Free Event {index}</h1>
  </a>
</article>
"""
            for index in range(20)
        )
        json_payload = __import__("json").dumps([{
            "title": "Paid Concert",
            "description": "Abendkonzert mit Eintritt",
            "category": ["Musik/Konzert"],
            "startDate": "2026-06-12 20:00:00",
            "endDate": "2026-06-12 22:00:00",
            "locationName": "Harmonie",
            "locationAddress": "Frongasse 28, 53121 Bonn",
            "link": "https://www.bonn.de/paid-concert.php",
            "hasStartTime": True,
            "hasEndTime": True,
        }])
        empty_listing_payload = '<nav class="SP-Pagination" data-sp-pagination="{&quot;max&quot;:1}"></nav>'
        empty_rss_payload = '<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel></channel></rss>'

        def fake_fetch(url, *args, **kwargs):
            if "events-json" in url:
                return json_payload
            if "sp%3Aout=rss" in url:
                return empty_rss_payload
            if "categories%5B1530%5D" in url:
                return free_listing_payload
            if "veranstaltungskalender.php" in url:
                return empty_listing_payload
            if "/veranstaltungskalender/veranstaltungen/" in url:
                return '<div class="SP-ArticleHeader__intro">Kostenloses Event in Bonn.</div>'
            raise AssertionError(f"unexpected URL {url}")

        with patch("nrw_events.common.fetch_url", side_effect=fake_fetch), \
             patch("nrw_events.sources.bonn._venue_points", return_value={}):
            events = bonn.fetch_events()

        titles = [event["title"] for event in events]
        self.assertIn("Free Event 0", titles)
        self.assertNotIn("Paid Concert", titles)  # citykey JSON is retired

    def test_bonn_calendar_listing_recovers_non_extern_municipal_events(self):
        patch_window(self, datetime(2026, 7, 9), datetime(2026, 7, 11))
        html = """
<article class="SP-Teaser SP-Teaser--illustrated">
  <a class="SP-Teaser__inner SPbg-accent--before" rel="bookmark" href="/veranstaltungskalender/veranstaltungen/hauptkalender/musikschule/sommerkonzert-des-bonner-jugendsinfonieorchesters-und-der-string-academy.php">
    <span class="SP-Kicker__text">Musik/Konzert</span>
    <div class="SP-Scheduling"><span><span class="SP-Scheduling__date">10.07.2026</span><span class="SP-Scheduling__time"> 18:00 Uhr</span></span></div>
    <h1 class="SP-Teaser__headline">Sommerkonzert</h1>
    <div class="SP-Teaser__abstract">Die String Academy und das Bonner Jugendsinfonieorchester laden zum gemeinsamen Sommerkonzert ein.</div>
  </a>
</article>
"""

        events = bonn._calendar_listing_events_from_html(html, "Bonn.de Events")

        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["title"], "Sommerkonzert")
        self.assertEqual(events[0]["date"], "2026-07-10")
        self.assertEqual(events[0]["time"], "18:00")
        self.assertEqual(events[0]["category"], "Musik/Konzert")
        self.assertIn("musikschule/sommerkonzert", events[0]["link"])

    def test_bonn_detail_context_extracts_sparse_page_description_and_venue(self):
        html = """
<div class="SP-ArticleHeader__intro SP-Intro"><p>Sonderausstellung im Arithmeum</p></div>
<div data-sp-table class="SP-Paragraph">
  <p>Die Ausstellung zeigt historische Rechenschieber und Vermessung.</p>
</div>
<script id="EventSerializer-1" type="application/ld+json">
{"@context":"http://schema.org","@type":"Event","name":"Um drei Ecken gedacht","location":[{"@type":"Place","name":"Arithmeum - rechnen einst und heute","address":{"@type":"PostalAddress","addressLocality":"Bonn"}}]}
</script>
"""

        context = bonn._parse_detail_context(html)

        self.assertIn("Sonderausstellung im Arithmeum", context["description"])
        self.assertIn("Die Ausstellung zeigt", context["description"])
        self.assertEqual(context["venue"], "Arithmeum - rechnen einst und heute")
        self.assertEqual(context["city"], "Bonn")

    def test_bonn_events_json_repairs_venue_name_in_address_locality(self):
        # Exact citykey feed shape from 2026-09-26: the CMS puts the venue
        # where the town belongs ("..., 53111, Stadthaus").
        payload = [{
            "hasStartTime": True,
            "hasEndTime": True,
            "uid": 338786,
            "title": "Martinslaternen-Ausstellung im Stadthaus",
            "description": "Farbenfrohe Martinslaternen aus Bonner Schulen und Kindergärten sind im Foyer des Stadthauses zu sehen.",
            "link": "https://www.bonn.de/veranstaltungskalender/veranstaltungen/hauptkalender/eigene-veranstaltungen/martinslaternen-Ausstellung-im-foyer-des-stadthauses.php",
            "locationName": "Stadthaus",
            "locationAddress": "Berliner Platz 2, 53111, Stadthaus",
            "category": ["Bonn", "Ausstellungen", "Familien", "Kostenlos"],
            "startDate": "2026-06-12 08:00:00",
            "endDate": "2026-06-12 18:00:00",
        }]

        with patch("nrw_events.common.fetch_url", return_value=__import__("json").dumps(payload)), \
             patch("nrw_events.sources.bonn._venue_points", return_value={}):
            [event] = bonn.fetch_events_json(include_fallbacks=False, enrich_details=False)

        self.assertEqual(event["city"], "Bonn")
        self.assertEqual(event["venue"], "Stadthaus")
        self.assertEqual(event["venue_address"], "Berliner Platz 2, 53111, Bonn")

    def test_bonn_detail_context_repairs_venue_name_in_address_locality(self):
        html = """
<script type="application/ld+json">
{"@context":"http://schema.org","@type":"Event","name":"Martinslaternen-Ausstellung im Foyer des Stadthauses","location":[{"@type":"Place","name":"Stadthaus","description":"Bundesstadt Bonn","address":{"@type":"PostalAddress","postalCode":"53111","addressLocality":"Stadthaus","addressCountry":"DE","streetAddress":"Berliner Platz 2"}}]}
</script>
"""

        context = bonn._parse_detail_context(html)

        self.assertEqual(context["venue"], "Stadthaus")
        self.assertEqual(context["city"], "Bonn")
        self.assertEqual(context["venue_address"], "Berliner Platz 2, 53111 Bonn")

    def test_bonn_address_locality_keeps_real_towns(self):
        for address, town in (
            ("Hans-Arp-Allee 1, 53424, Remagen", "Remagen"),
            ("Beethovenstraße 21, 53773, Hennef (Sieg)", "Hennef (Sieg)"),
            ("Kölnstr 250, 53117, Bonn", "Bonn"),
        ):
            with self.subTest(address=address):
                self.assertEqual(bonn._address_locality(address), (town, address))

    def test_kult41_events_manager_blocks_create_events(self):
        patch_window(self, datetime(2026, 7, 1), datetime(2026, 7, 31))
        html = """
<div class="em-event em-item ">
  <div class="em-item-info">
    <h3 class="em-item-title"><a href="https://kult41.de/events/spiele-tumult-7">Spiele-Tumult</a></h3>
    <div class="em-event-meta em-item-meta">
      <div class="em-item-meta-line em-event-date em-event-meta-datetime">
        <span class="em-icon-calendar em-icon"></span>05.07.26
      </div>
      <div class="em-item-meta-line em-event-time em-event-meta-datetime">
        <span class="em-icon-clock em-icon"></span>15:00 - 20:00
      </div>
      <div class="em-item-meta-line em-event-time em-event-meta-datetime">
        <span class="em-icon-ticket em-icon"></span>Eintritt: €
      </div>
      <div class="em-item-meta-line em-item-taxonomy em-event-categories">
        <a href="https://kult41.de/events/categories/kulturcafe">Kulturcafe</a>
      </div>
    </div>
    <div class="em-item-desc">Der Spiele-Tumult im Kult41 ist zurück.</div>
  </div>
</div>
"""

        events = bonn_venues.events_from_kult41(html)

        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["title"], "Spiele-Tumult")
        self.assertEqual(events[0]["date"], "2026-07-05")
        self.assertEqual(events[0]["time"], "15:00–20:00")
        self.assertEqual(events[0]["venue"], "KULT41")
        self.assertEqual(events[0]["price"], "")

    def test_rhein_in_flammen_publishes_only_the_bonn_leg(self):
        patch_window(self, datetime(2026, 4, 1), datetime(2026, 12, 31))
        # Trimmed from https://www.rhein-in-flammen.com/ — the shared navigation
        # lists every host town of the festival series.
        html = """
<ul>
  <li><a href="/bonn/bonn.html">Bonn<small> - 2. Mai 2026</small></a></li>
  <li><a href="/spay-koblenz/spay-koblenz.html">Spay Koblenz<small> - 8. August 2026</small></a></li>
  <li><a href="/oberwesel/oberwesel.html">Oberwesel<small> - 12. Sept. 2026</small></a></li>
</ul>
"""

        events = bonn_venues.events_from_rhein_in_flammen(html)

        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["title"], "Rhein in Flammen Bonn")
        self.assertEqual(events[0]["city"], "Bonn")
        self.assertEqual(events[0]["start_date"], "2026-05-02")
        self.assertEqual(events[0]["end_date"], "2026-05-02")
        self.assertEqual(events[0]["category_key"], "festival")
        self.assertEqual(
            events[0]["link"], "https://www.rhein-in-flammen.com/bonn/bonn.html"
        )
        self.assertTrue(events[0]["description"])

    def test_rhein_in_flammen_bonn_requires_explicit_pause_for_healthy_empty(self):
        # Trimmed from the festival homepage: 2028 is not an event date.
        link = '<a href="/bonn/bonn.html">Bonn<small> - 2028</small></a>'
        notice = (
            'Eine Veränderung gibt es 2027 in Bonn: Nach dem 40-jährigen Jubiläum im Mai 2026 '
            'legt Rhein in Flammen in der Bundesstadt eine einjährige Pause ein. '
            'Ab 2028 soll die Veranstaltung mit einem neuen Konzept zurückkehren.'
        )
        html = link + notice + '</html>'

        def bonn_job(jobs):
            return next(job for job in jobs if job.url == bonn_venues._RHEIN_IN_FLAMMEN_URL).fetch()

        for body, year, failed in (
            (html, 2027, False),
            (link + '</html>', 2027, True),
            (notice + '</html>', 2027, True),
            (link + notice, 2027, True),
            (html, 2028, True),
        ):
            with self.subTest(body=body, year=year), \
                 patch.object(bonn_venues.components, 'run', side_effect=bonn_job), \
                 patch.object(common, 'fetch_url', return_value=body), \
                 patch.object(common, '_record_endpoint') as record, \
                 patch.object(common, 'log_source_error') as error:
                patch_window(self, datetime(year, 1, 1), datetime(year, 1, 9))
                self.assertEqual(bonn_venues.fetch(), [])
                self.assertEqual(record.call_args.kwargs['parser_empty'], failed)
                self.assertEqual(error.called, failed)

    def test_rhein_in_flammen_ignores_navigation_without_a_date(self):
        patch_window(self, datetime(2026, 4, 1), datetime(2026, 12, 31))
        html = '<li><a href="/bonn/bonn.html">Bonn<small> - Termin folgt</small></a></li>'

        self.assertEqual(bonn_venues.events_from_rhein_in_flammen(html), [])

    def test_repair_cafes_calendar_articles_create_events_with_coords(self):
        patch_window(self, datetime(2026, 7, 1), datetime(2026, 7, 31))
        html = """
<article class='calendar-event future-event'>
  <h3 class='event-title summary'><button>Repair Café Venusberg &amp; Ippendorf</button></h3>
  <p><span class='mc-start-time dtstart'>
    <time class='value-title' datetime='2026-07-04T10:00:00+02:00'>10:00</time>
  </span><span class='end-time dtend'>
    <time class='value-title' datetime='2026-07-04T14:00:00+02:00'>14:00</time>
  </span></p>
  <div class='longdesc description'><h3>Repair Café im ev. Gemeindezentrum</h3></div>
  <div class="mc-location"><strong class="location-label"><a href="#"><span></span>Repaircafe Venusberg &amp; Ippendorf</a></strong>
    <a href='https://maps.google.com/maps?z=16&amp;daddr=50.699421N,7.093095E'>Karte<span> Repaircafe Venusberg &amp; Ippendorf</span></a>
  </div>
  <p class='mc-details'><a href='https://www.repaircafesbonn.de/mc-events/repair-cafe-venusberg-ippendorf/?mc_id=2171'>Weiterlesen</a></p>
</article>
"""

        events = bonn_venues.events_from_repair_cafes(html)

        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["title"], "Repair Café Venusberg & Ippendorf")
        self.assertEqual(events[0]["date"], "2026-07-04")
        self.assertEqual(events[0]["time"], "10:00–14:00")
        self.assertEqual(events[0]["venue"], "Repaircafe Venusberg & Ippendorf")
        self.assertEqual(events[0]["price"], "kostenlos")
        self.assertEqual(events[0]["admission_basis"], "implicit")
        self.assertGreater(events[0]["distance_km"], 0)

    def test_repair_cafes_exclude_internal_calendar_category(self):
        patch_window(self, datetime(2026, 12, 1), datetime(2026, 12, 31))
        card = """
<article id='mc_calendar_18_5404-calendar-5404' class='calendar-event future-event {category}'>
  <h3 class='event-title summary'><button>{title}</button></h3>
  <time class='value-title' datetime='2026-12-18T18:00:00+01:00'>18:00</time>
</article>
"""
        html = card.format(category="mc_primary_intern mc_intern", title="Weihnachtsessen Bonner Repair Cafés")
        html += card.format(category="mc_primary_werkstatt", title="Repair Café")

        self.assertEqual([event["title"] for event in bonn_venues.events_from_repair_cafes(html)], ["Repair Café"])

    def test_repair_cafes_calendar_uses_local_clocks_despite_broken_offsets(self):
        patch_window(self, datetime(2026, 10, 1), datetime(2026, 10, 31))
        for day, supplied_offset, expected_offset in (
            ("2026-10-06", "+7200:00", "+02:00"),
            ("2026-10-27", "+7200:00", "+01:00"),
            ("2026-10-27", "+02:00", "+01:00"),
        ):
            with self.subTest(day=day, supplied_offset=supplied_offset):
                html = f"""
<article class='calendar-event future-event'>
  <h3 class='event-title summary'><button>Holzarbeiten und Drechseln</button></h3>
  <time class='value-title' datetime='{day}T15:00:00{supplied_offset}'>15:00</time>
  <span class='end-time dtend'><time datetime='{day}T18:00:00{supplied_offset}'>18:00</time></span>
  <div class='longdesc description'>Immer Dienstag ab 15 Uhr.</div>
  <div class='mc-location'><strong class='location-label'><a href='#'><span></span>Repair Café MVA Bonn</a></strong></div>
  <p class='mc-details'><a href='https://www.repaircafesbonn.de/mc-events/holzarbeiten/?mc_id=4774'>Weiterlesen</a></p>
</article>
"""
                events = bonn_venues.events_from_repair_cafes(html)
                self.assertEqual(len(events), 1)
                self.assertEqual(events[0]["time"], "15:00–18:00")
                self.assertEqual(events[0]["start_at"], f"{day}T15:00{expected_offset}")
                self.assertEqual(events[0]["end_at"], f"{day}T18:00{expected_offset}")

    def test_repair_cafes_calendar_skips_holiday_cards_without_a_date(self):
        html = """
<article class='calendar-event future-event'>
  <h3 class='event-title summary'><button>Deutsche Einheit</button></h3>
  <div class='longdesc description'></div>
  <p class='mc-details'><a href='https://www.repaircafesbonn.de/mc-events/deutsche-einheit/'>Weiterlesen</a></p>
</article>
"""

        self.assertEqual(bonn_venues.events_from_repair_cafes(html), [])

    def test_brotfabrik_today_program_creates_events(self):
        patch_window(self, datetime(2026, 7, 4), datetime(2026, 7, 4))
        html = """
<section id="programm">
  Kontaktimprovisation / Kommunikation durch Berührung Bib | 14:00 Uhr 04.07.2026
  LaClinicA: Sin cepillo de dientes Theater | 20:00 Uhr 04.07.2026
</section>
"""

        events = bonn_venues.events_from_brotfabrik(html)

        self.assertEqual(
            [event["title"] for event in events],
            [
                "Kontaktimprovisation / Kommunikation durch Berührung",
                "LaClinicA: Sin cepillo de dientes",
            ],
        )
        self.assertEqual([event["time"] for event in events], ["14:00", "20:00"])

    def test_brotfabrik_api_items_create_events_and_preserve_cancelled(self):
        patch_window(self, datetime(2026, 7, 4), datetime(2026, 7, 6))
        items = [
            {
                "Titel": "Hofkultur am 04.07. entfällt",
                "Beschreibung": "Am 04.07.2026 muss die Hofkultur leider ausfallen.",
                "Ort": "",
                "Datum": "2026-07-04",
                "Uhrzeit": "18:00:00",
                "Url": "",
                "Gewerk": "Hofkultur",
                "Datumbis": "0000-00-00",
            },
            {
                "Titel": "LaClinicA: Sin cepillo de dientes",
                "Beschreibung": "Infos und Tickets auf der Theater Seite",
                "Ort": "",
                "Datum": "2026-07-04",
                "Uhrzeit": "20:00:00",
                "Url": "https://www.brotfabrik-theater.de/sin-cepillo-de-dientes/",
                "Gewerk": "Theater",
                "Datumbis": "0000-00-00",
            },
        ]

        events = bonn_venues.events_from_brotfabrik_items(items)

        self.assertEqual(len(events), 2)
        self.assertEqual(events[0]["status"], "cancelled")
        self.assertEqual(events[1]["title"], "LaClinicA: Sin cepillo de dientes")
        self.assertEqual(events[1]["date"], "2026-07-04")
        self.assertEqual(events[1]["link"], "https://www.brotfabrik-theater.de/sin-cepillo-de-dientes/")

    def test_brotfabrik_empty_course_rows_take_copy_from_course_api(self):
        patch_window(self, datetime(2026, 11, 1), datetime(2026, 11, 30))
        empty = "<html><body><p><font><br></font></p></body></html>"
        courses = [
            {"IDD_ext": "4497", "KTITEL": "Tango Argentino", "KUTITEL": "Anfänger ohne Vorkenntnisse",
             "KTEXT": empty, "KLEITER": "Harald Rotter", "KLEITER_TEXT": empty,
             "Anzahl": "8", "Price": "160", "Price_R": "112"},
            {"IDD_ext": "4499", "KTITEL": "Tango Argentino ", "KTEXT": "<p>Tango Argentino ist ein Improvisationstanz.</p>"},
        ]
        fetched = []

        def fetch(url, **kwargs):
            fetched.append(url)
            return json.dumps(courses)

        row = {"Titel": "Tango Argentino", "Beschreibung": empty, "Ort": "", "Datum": "2026-11-02",
               "Uhrzeit": "21:00:00", "Url": "https://bildungswerk-brotfabrik.de/workshops/?IDT=4497",
               "Gewerk": "Bib", "Datumbis": "0000-00-00"}
        with patch.object(bonn_venues.common, "fetch_url", side_effect=fetch):
            fetcher = bonn_venues._brotfabrik_detail_fetcher()
            events = bonn_venues.events_from_brotfabrik_items([row, {**row, "Uhrzeit": "19:30:00"}], detail_fetcher=fetcher)

        self.assertEqual(len(fetched), 1)
        description = events[0]["description"]
        self.assertIn("Improvisationstanz", description)
        self.assertIn("Anfänger ohne Vorkenntnisse", description)
        self.assertIn("Harald Rotter", description)
        self.assertIn("160 Euro", description)
        self.assertEqual(events[0]["description_source"], "scraped")

    def test_brotfabrik_api_skips_marabu_rows_owned_by_marabu_calendar(self):
        patch_window(self, datetime(2026, 11, 1), datetime(2026, 11, 30))
        fetched = []
        row = {
            "Titel": "Radio 350 Hertz",
            "Beschreibung": "",
            "Ort": "Brotfabrik Bonn",
            "Datum": "2026-11-08",
            "Uhrzeit": "11:00:00",
            "Url": "https://www.theater-marabu.de/stueck/350-hertz/",
            "Gewerk": "Marabu",
            "Datumbis": "0000-00-00",
        }
        events = bonn_venues.events_from_brotfabrik_items(
            [row, {**row, "Titel": "Kinoabend", "Url": "", "Gewerk": "Kino"}],
            detail_fetcher=lambda url: fetched.append(url) or "",
        )

        self.assertEqual([event["title"] for event in events], ["Kinoabend"])
        self.assertEqual(fetched, [])

    def test_botanical_garden_event_links_create_events(self):
        patch_window(self, datetime(2026, 7, 1), datetime(2026, 7, 31))
        html = """
<a href="https://www.botgart.uni-bonn.de/de/ihr-besuch/veranstaltungen/2026/freundeskreis/teegarten-26">
  Exkursion Sonntag, 05.07.2026 11:00 Uhr Tschanara: Teegartenführung mit Teeverkostung
</a>
"""

        events = bonn_venues.events_from_botgart(html)

        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["title"], "Tschanara: Teegartenführung mit Teeverkostung")
        self.assertEqual(events[0]["date"], "2026-07-05")
        self.assertEqual(events[0]["source"], "Botanische Gärten Bonn")

    def test_bonner_muenster_music_pages_create_events(self):
        patch_window(self, datetime(2026, 7, 1), datetime(2026, 7, 31))
        html = """
<li class="list-entry teaser-tile tile-col col-12">
  <div class="teaser type-event">
    <a href="/detail/Orgelvesper-mit-Anthony-Halliday-2026.07.23/?instancedate=1784829600000">
      Bonner Münsterbasilika : Orgelvesper mit Anthony Halliday
    </a>
    <h3 class="headline">Bonner Münsterbasilika : Orgelvesper mit Anthony Halliday</h3>
    <a href="/detail/Orgelvesper-mit-Anthony-Halliday-2026.07.23/?instancedate=1784829600000">
      Do. 23. Juli 2026 20:00 - 21:30 Eintritt frei
    </a>
  </div>
</li>
"""

        events = bonn_venues.events_from_bonner_muenster(html)

        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["title"], "Orgelvesper mit Anthony Halliday")
        self.assertEqual(events[0]["venue"], "Bonner Münsterbasilika")
        self.assertEqual(events[0]["time"], "20:00–21:30")

    def test_vox_bona_empty_response_does_not_extend_rhein_in_flammen_bonn_outage(self):
        runner = "Bonn venue calendars"
        prior = {
            "source_results": {runner: {"event_source_ids": ["vox-bona", "kult41"]}},
            "retained_sources": [{"source_id": "rhein-in-flammen-bonn", "runner_source": runner}],
        }
        result = SourceResult(source=runner)
        run_state.set_source_context(result)
        self.addCleanup(run_state.set_source_context, None)
        url = bonn_venues._VOX_BONA_ICAL
        result.endpoint(url, status=200, content_type="text/html", bytes=0)
        with patch.object(common, "fetch_url", return_value=""):
            result.finish(bonn_venues._fetch_vox_bona())
        self.assertEqual(_retention_labels({runner: result}, prior)[0], {"vox-bona"})
        self.assertEqual(result.warnings[0]["error_type"], "ParserEmptyError")
        self.assertEqual(result.endpoints[url]["source_id"], "vox-bona")
        self.assertTrue(result.endpoints[url]["parser_empty"])
        self.assertEqual(result.endpoints[url]["attempts"], 1)

    def test_vox_bona_zero_bytes_needs_current_empty_upcoming_list(self):
        patch_window(self, datetime(2026, 12, 15), datetime(2027, 1, 11))
        page = '''<html><script data-js="tribe-events-view-data" type="application/json">
{"slug":"list","next_url":"","events":[],"url":"https://vox-bona.de/kalender/liste/",
"today":"2026-12-15 00:00:00","messages":{"notice":["Es sind keine anstehenden Veranstaltungen vorhanden."]}}
</script><article class="tribe-events-calendar-latest-past__event">VOX BONA Adventskonzert</article></html>'''
        url = bonn_venues._VOX_BONA_ICAL
        self.addCleanup(run_state.set_source_context, None)
        for listing, size, healthy in (
            (page, 0, True), (page, 12, False), (page.replace("</html>", ""), 0, False),
            (page.replace("2026-12-15", "2026-12-14"), 0, False),
            (page.replace('"events":[]', '"events":[873]'), 0, False),
            (page.replace("latest-past", "list"), 0, False),
            (page.replace("keine anstehenden", "anstehende"), 0, False),
        ):
            result = SourceResult(source="Bonn venue calendars")
            run_state.set_source_context(result)
            result.endpoint(url, status=200, content_type="text/html", bytes=size)
            with patch.object(common, "fetch_url", side_effect=["x" * size, listing]) as read:
                result.finish(bonn_venues._fetch_vox_bona())
            self.assertEqual(result.endpoints[url]["parser_empty"], not healthy)
            self.assertEqual(bool(result.warnings), not healthy)
            self.assertEqual(read.call_count, 1 if size else 2)
            if healthy:
                self.assertEqual(read.call_args.args[0], "https://vox-bona.de/kalender/")
                self.assertFalse(_retention_labels({result.source: result}, {})[0])

    def test_vox_bona_ical_skips_non_regional_tour_dates(self):
        patch_window(self, datetime(2026, 7, 1), datetime(2026, 12, 31))
        ical = """
BEGIN:VCALENDAR
BEGIN:VEVENT
DTSTART:20260712T160000
DTEND:20260712T180000
SUMMARY:Felix Mendelssohn Bartholdy · ELIAS
LOCATION:Kreuzkirche Bonn, An der Evangelischen Kirche, Bonn
URL:https://vox-bona.de/kalender/elias/
END:VEVENT
BEGIN:VEVENT
DTSTART:20261204T190000
SUMMARY:VOX BONA zu Gast in Stuttgart: Stunde der Kirchenmusik
LOCATION:Stiftskirche Stuttgart, Stiftstraße 12, Stuttgart
URL:https://vox-bona.de/kalender/stuttgart/
END:VEVENT
END:VCALENDAR
"""

        with patch("nrw_events.common.fetch_url", return_value=ical):
            events = bonn_venues._fetch_vox_bona()

        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["title"], "Felix Mendelssohn Bartholdy · Elias")
        self.assertEqual(events[0]["source_id"], "vox-bona")

        result = SourceResult(source="Bonn venue calendars")
        run_state.set_source_context(result)
        self.addCleanup(run_state.set_source_context, None)
        tour_only = "BEGIN:VCALENDAR" + ical.split("END:VEVENT", 1)[1]
        with patch.object(common, "fetch_url", return_value=tour_only):
            self.assertEqual(bonn_venues._fetch_vox_bona(), [])
        self.assertFalse(result.warnings)
        self.assertFalse(result.endpoints[bonn_venues._VOX_BONA_ICAL]["parser_empty"])

    def test_ecmaps_tiles_create_events_from_dated_destination_one_cards(self):
        html = """
        <div class="tile tile--one-quarter tile--single-height">
          <a href="/event/street-food-festival-eitorf" class="tile__link">
            <div class="tile__addon">
              <span class="tile__label-text tile__addon-icon-label">13.06.2026</span>
            </div>
            <p class="typo-m header__line header__head"> Street Food Festival Eitorf </p>
            <span class="icontext__text">Sekundarschule Eitorf, Eitorf</span>
          </a>
        </div>
        """

        events = common.events_from_ecmaps_tiles(
            html, "Naturregion Sieg", "Naturregion Sieg",
            "natur outdoor markt kultur", 0.9, "https://naturregion-sieg.de")

        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["title"], "Street Food Festival Eitorf")
        self.assertEqual(events[0]["date"], "2026-06-13")
        self.assertEqual(events[0]["venue"], "Sekundarschule Eitorf")
        self.assertEqual(events[0]["city"], "Eitorf")
        self.assertEqual(events[0]["link"], "https://naturregion-sieg.de/event/street-food-festival-eitorf")

    def test_wp_event_manager_listing_uses_location_city_and_event_time(self):
        html = """
        <div class="event_listing">
          <a href="https://www.ruhr-guide.de/veranstaltung/open-air-am-rhein/" class="wpem-event-action-url">
            <div class="wpem-event-title">
              <h3 class="wpem-heading-text">Open Air am Rhein</h3>
            </div>
            <div class="wpem-event-date-time">
              <span class="wpem-event-date-time-text">
                17.06.2026 @ 19:00 - 17.06.2026 @ 22:30
              </span>
            </div>
            <div class="wpem-event-location">
              <span class="wpem-event-location-text">Düsseldorf, Rheinufer</span>
            </div>
          </a>
        </div>
        """

        events = common.events_from_wp_event_manager_listing(
            html, "Ruhr-Guide", "events ruhrgebiet nrw konzert kultur", 0.65)

        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["title"], "Open Air am Rhein")
        self.assertEqual(events[0]["date"], "2026-06-17")
        self.assertEqual(events[0]["time"], "19:00–22:30")
        self.assertEqual(events[0]["city"], "Düsseldorf")

    def test_ical_prefers_ionas_event_page_from_attachment_over_homepage_url(self):
        ical = """
BEGIN:VCALENDAR
BEGIN:VEVENT
DTSTART:20260612T190000
DTEND:20260612T235900
SUMMARY:Jazzig in die Ferne swingen
DESCRIPTION:Jazz in 7 Sprachen
LOCATION:Haus Helvetia
URL:https://wachtberg-evangelisch.de/
ATTACH;FMTTYPE=image/jpeg;X-COPYRIGHT="Grafik: Ioanna Giannaki":https://www.wachtberg.de/kalender/veranstaltungen/terminformulare/2026/06-juni/2026-06-12-jazzig-in-die-ferne-swingen/grafik.jpg?cid=toj.828s
CATEGORIES:Jazz
END:VEVENT
END:VCALENDAR
"""

        with patch("nrw_events.common.fetch_url", return_value=ical):
            events = common.fetch_ical("https://www.wachtberg.de/kalender/event.ics", "Wachtberg", "Wachtberg")

        self.assertEqual(len(events), 1)
        self.assertEqual(
            events[0]["link"],
            "https://www.wachtberg.de/kalender/veranstaltungen/terminformulare/2026/06-juni/2026-06-12-jazzig-in-die-ferne-swingen/",
        )

    def test_bundeskunsthalle_uses_individual_exhibition_detail_links(self):
        html = """
<section>
  <h2>Peter Hujar<br>Eyes Open in the Dark</h2>
  <h3><span>27 February to 23 August 2026</span></h3>
  <a href="/en/hujar" aria-label="This button will take you to the exhibition page with further information." class="btn">More Information</a>
  <a href="https://bundeskunsthalle.ticketfritz.de/Shop/Index/tagesticket/28596">Buy Tickets</a>
</section>
"""

        with patch("nrw_events.common.fetch_url", return_value=html):
            events = bundeskunsthalle.fetch()

        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["title"], "Peter Hujar Eyes Open in the Dark")
        self.assertEqual(events[0]["link"], "https://www.bundeskunsthalle.de/en/hujar")

    def test_bundeskunsthalle_preserves_inline_title_spans_without_word_gaps(self):
        html = """
<section>
  <h2>Amazônia<br><span>I</span>ndigenous<span> W</span>orlds</h2>
  <h3><span>13 March to 9 August 2026</span></h3>
  <a href="/en/amazonia" aria-label="This button will take you to the exhibition page with further information.">More Information</a>
</section>
"""

        with patch("nrw_events.common.fetch_url", return_value=html):
            events = bundeskunsthalle.fetch()

        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["title"], "Amazônia Indigenous Worlds")

    def test_bundeskunsthalle_event_api_keeps_every_primary_series_occurrence(self):
        patch_window(self, datetime(2026, 7, 13), datetime(2026, 7, 26))
        search_page = """
<form id="event-search-form" data-api-search-url="/events-api/search-results">
  <input type="hidden" name="tx[eventToken]" value="fresh-token">
  <input type="date" name="tx[startDate]" value="">
  <input type="date" name="tx[endedBeforeDate]" value="">
</form>
"""
        api_content = """
<article class="card style--pink">
  <div class="badge badge--free">Kostenlos</div>
  <div class="badge badge--booked">Ausgebucht</div>
  <h3><a href="https://www.bundeskunsthalle.de/veranstaltungen/detail/10136">
    Sundowner Bar
    <span class="events__card__date">Mi., 15. Juli, 18 – 22 Uhr</span>
  </a></h3>
  <div class="hover-content"><p>Elektronische Musik, kühle Drinks und Fingerfood mit Blick über Bonn.</p></div>
</article>
<article class="card style--pink">
  <div class="badge badge--free">Kostenlos</div>
  <h3><a href="https://www.bundeskunsthalle.de/veranstaltungen/detail/10137">
    Sundowner Bar
    <span class="events__card__date">Mi., 22. Juli, 18 – 22 Uhr</span>
  </a></h3>
  <div class="hover-content"><p>Elektronische Musik, kühle Drinks und Fingerfood mit Blick über Bonn.</p></div>
</article>
<article class="card style--pink">
  <div class="badge badge--free">Kostenlos</div>
  <h3><a href="https://www.bundeskunsthalle.de/veranstaltungen/detail/10137">
    Sundowner Bar
    <span class="events__card__date">Mi., 22. Juli, 18 – 22 Uhr</span>
  </a></h3>
  <div class="hover-content"><p>Elektronische Musik, kühle Drinks und Fingerfood mit Blick über Bonn.</p></div>
</article>
"""

        def fake_fetch(url, *args, **kwargs):
            return search_page if url.endswith("/veranstaltungen") else ""

        with patch("nrw_events.common.fetch_url", side_effect=fake_fetch), \
             patch("nrw_events.common.post_form", return_value={"data": {"content": api_content}}) as post_form:
            events = bundeskunsthalle.fetch()

        sundowner = [event for event in events if event["title"] == "Sundowner Bar"]
        self.assertEqual(len(sundowner), 2)
        self.assertEqual([event["date"] for event in sundowner], ["2026-07-15", "2026-07-22"])
        self.assertTrue(all(event["time"] == "18:00–22:00" for event in sundowner))
        self.assertTrue(all(event["price"] == "kostenlos" for event in sundowner))
        self.assertEqual([event.get("availability") for event in sundowner], ["SoldOut", None])
        self.assertTrue(all(event["source"] == "Bundeskunsthalle" for event in sundowner))
        self.assertEqual(
            [event["link"] for event in sundowner],
            [
                "https://www.bundeskunsthalle.de/veranstaltungen/detail/10136",
                "https://www.bundeskunsthalle.de/veranstaltungen/detail/10137",
            ],
        )
        fields = dict(post_form.call_args.args[1])
        self.assertEqual(fields["tx[startDate]"], "2026-07-13")
        self.assertEqual(fields["tx[endedBeforeDate]"], "2026-07-26")
        self.assertTrue(post_form.call_args.kwargs["retry_safe"])


    def test_date_for_window_rolls_over_new_year(self):
        from nrw_events.sources import regional_common as rc

        # Late-December run: a January date must resolve to the coming year,
        # not the year that is ending (which would be dropped as stale).
        patch_window(self, datetime(2026, 12, 28), datetime(2027, 1, 4))
        self.assertEqual(rc.date_for_window(3, 1), datetime(2027, 1, 3))
        # A mid-year run keeps the current year.
        patch_window(self, datetime(2026, 6, 9), datetime(2026, 6, 21))
        self.assertEqual(rc.date_for_window(15, 6), datetime(2026, 6, 15))

    def test_regional_range_dates_handles_compact_start_without_year(self):
        from nrw_events.sources import regional_common as rc

        start, end = rc.range_dates("06.07. – 10.07.2026")

        self.assertEqual(start, datetime(2026, 7, 6))
        self.assertEqual(end, datetime(2026, 7, 10))

    def test_regional_range_dates_ignores_earlier_registration_deadline(self):
        from nrw_events.sources import regional_common as rc

        start, end = rc.range_dates("Sommerfest 15.08.2026 Anmeldung bis 01.08.2026")

        self.assertEqual(start, datetime(2026, 8, 15))
        self.assertIsNone(end)

    def test_numeric_yearless_dates_and_ranges_use_the_report_window(self):
        from nrw_events.sources import regional_common as rc

        patch_window(self, datetime(2026, 2, 1), datetime(2026, 9, 30))
        self.assertEqual(
            common.parse_date("12.03.", reference_date=common.TODAY),
            datetime(2026, 3, 12),
        )
        self.assertEqual(
            rc.range_dates("12. – 14.03.2026"),
            (datetime(2026, 3, 12), datetime(2026, 3, 14)),
        )
        self.assertEqual(
            rc.range_dates("12.–14.09."),
            (datetime(2026, 9, 12), datetime(2026, 9, 14)),
        )

    def test_ionas4_uses_public_calendar_when_item_has_no_detail_website(self):
        events = regional_ionas4._events_from_items(
            [
                {
                    "title": "Boule auf der Insel Grafenwerth",
                    "start": "2026-06-12T14:00",
                    "end": "2026-06-12T17:00",
                    "website": "",
                    "location": {"name": "Insel Grafenwerth"},
                    "category": {"name": "Sport"},
                    "tags": [],
                }
            ],
            "Bad Honnef",
            "https://meinbadhonnef.de/kalender/veranstaltungen/",
            0.98,
        )

        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["link"], "https://meinbadhonnef.de/kalender/veranstaltungen/")

    def test_unkel_rss_preserves_the_event_detail_url(self):
        import xml.etree.ElementTree as ET

        item = ET.fromstring("""
<item>
  <title>Konzert am Salmenfang</title>
  <link>https://rhein.info/veranstaltungen/konzert-am-salmenfang/</link>
  <description>20.06.2026&lt;br/&gt;Unkel&lt;br/&gt;Konzert am Rhein</description>
</item>
""")

        event = regional_feeds._event_from_unkel_item(item)

        self.assertIsNotNone(event)
        self.assertEqual(
            event and event["link"],
            "https://rhein.info/veranstaltungen/konzert-am-salmenfang/",
        )

    def test_ahrtal_shapehub_uses_event_detail_url_for_cards(self):
        html = """
<a href="/de/events/stale-detail/eventtermin.html" class="shapehub-card-link">
  <div class="shapehub-date-badge">20.06.2026</div>
  <div class="shapehub-card-title">Ahrtal Konzert</div>
  <span>Ahrweiler</span>
</a>
"""

        events = regional_tourism._events_from_shapehub(
            html,
            "Ahrtal",
            "https://www.ahrtal.com",
            "https://www.ahrtal.com/de/events",
            "Ahrweiler",
            "ahrtal kultur konzert",
            0.86,
        )

        self.assertEqual(len(events), 1)
        self.assertEqual(
            events[0]["link"],
            "https://www.ahrtal.com/de/events/stale-detail/eventtermin.html",
        )

    def test_ahrtal_shapehub_uses_explicit_detail_topics_for_food(self):
        html = """
<a href="/de/events/seafood-bbq/eventtermin.html" class="shapehub-card-link">
  <div class="shapehub-date-badge">20.06.2026</div>
  <div class="shapehub-card-title">Seafood BBQ</div>
  <li class="shapehub-location-line"><span>Bad Neuenahr-Ahrweiler</span></li>
</a>
"""
        detail = """
<nav>Wein &amp; Kulinarik</nav>
<div class="shapehub-detail-description">
  Genieße Seafood-Spezialitäten mit einer Weinbegleitung.
</div>
<div class="shapehub-accordion-item">
  <div class="shapehub-accordion-header">Genuss</div>
  <div class="shapehub-accordion-content"><ul><li>Kulinarik</li></ul></div>
</div>
<div class="shapehub-accordion-item">
  <div class="shapehub-accordion-header">Weinerlebnis</div>
  <div class="shapehub-accordion-content"><ul><li>Wein-Events</li></ul></div>
</div>
"""

        [event] = regional_tourism._events_from_shapehub(
            html,
            "Ahrtal",
            "https://www.ahrtal.com",
            "https://www.ahrtal.com/de/events",
            "Ahrweiler",
            "ahrtal wein wanderung führung kultur ausstellung",
            0.86,
            detail_fetcher=lambda _url: detail,
        )

        self.assertEqual(event["category_key"], "food")
        self.assertEqual(event["category_label"], "Food & Genuss")
        self.assertIn("source_category=genuss", event["category_reason"])

    def test_ahrtal_shapehub_ignores_unscoped_navigation_topics(self):
        html = """
<a href="/de/events/resilienzforum/eventtermin.html" class="shapehub-card-link">
  <div class="shapehub-date-badge">20.06.2026</div>
  <div class="shapehub-card-title">Resilienzforum</div>
  <span>Ahrweiler</span>
</a>
"""
        detail = """
<nav>Wein &amp; Kulinarik</nav>
<div class="shapehub-detail-description">Offener Austausch.</div>
<div class="shapehub-accordion-header-extra">Genuss</div>
"""

        [event] = regional_tourism._events_from_shapehub(
            html,
            "Ahrtal",
            "https://www.ahrtal.com",
            "https://www.ahrtal.com/de/events",
            "Ahrweiler",
            "ahrtal wein wanderung führung kultur ausstellung",
            0.86,
            detail_fetcher=lambda _url: detail,
        )

        self.assertEqual(event["category_key"], "other")

    def test_ahrtal_explicit_food_topic_does_not_override_concert_title(self):
        html = """
<a href="/de/events/weingut-konzert/eventtermin.html" class="shapehub-card-link">
  <div class="shapehub-date-badge">20.06.2026</div>
  <div class="shapehub-card-title">Konzert im Weingut</div>
  <span>Ahrweiler</span>
</a>
"""
        detail = """
<div class="shapehub-detail-description">Live-Musik mit Band.</div>
<div class="shapehub-accordion-item">
  <div class="shapehub-accordion-header">Genuss</div>
  <div class="shapehub-accordion-content"><ul><li>Kulinarik</li></ul></div>
</div>
"""

        [event] = regional_tourism._events_from_shapehub(
            html,
            "Ahrtal",
            "https://www.ahrtal.com",
            "https://www.ahrtal.com/de/events",
            "Ahrweiler",
            "ahrtal wein wanderung führung kultur ausstellung",
            0.86,
            detail_fetcher=lambda _url: detail,
        )

        self.assertEqual(event["category_key"], "concert")

    def test_ahrtal_shapehub_prefers_card_location_over_region_in_title(self):
        html = """
<a href="/de/events/resilient/eventtermin.html" class="shapehub-card-link">
  <div class="shapehub-date-badge">15.06.2026</div>
  <div class="shapehub-card-title">Gemeinsam resilient im Ahrtal</div>
  <li class="shapehub-card-content-icon-line shapehub-location-line">
    <svg></svg><span>Sinzig</span>
  </li>
</a>
"""

        events = regional_tourism._events_from_shapehub(
            html,
            "Ahrtal",
            "https://www.ahrtal.com",
            "https://www.ahrtal.com/de/events",
            "Ahrweiler",
            "ahrtal kultur",
            0.86,
        )

        self.assertEqual(events[0]["city"], "Sinzig")
        self.assertEqual(events[0]["venue"], "")

    def test_ahrtal_shapehub_uses_listing_for_same_day_cards(self):
        html = """
<a href="/de/events/detail-removed-on-event-day/eventtermin.html" class="shapehub-card-link">
  <div class="shapehub-date-badge">09.06.2026</div>
  <div class="shapehub-card-title">Ahrtal Führung heute</div>
  <span>Ahrweiler</span>
</a>
"""

        events = regional_tourism._events_from_shapehub(
            html,
            "Ahrtal",
            "https://www.ahrtal.com",
            "https://www.ahrtal.com/de/events",
            "Ahrweiler",
            "ahrtal kultur",
            0.86,
        )

        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["link"], "https://www.ahrtal.com/de/events")

    def test_bonn_sport_page_teasers_create_dated_events(self):
        html = """
<li class="SP-TeaserList__item"><article class="SP-Teaser SP-Teaser--textual SP-Teaser--hasFeatureIcons">
  <a class="SP-Teaser__inner SPbg-accent--before" rel="bookmark"
     href="/veranstaltungskalender/veranstaltungen/hauptkalender/extern/Fahrradexkursion-durch-das-Klimaviertel-Bonn.php?p=sig%3Aabc">
    <div class="SP-Teaser__text"><header class="SP-Teaser__header">
      <div class="SP-Teaser__kicker SP-Kicker"><span class="SP-Kicker__text">Aktion/Workshop | Fortbildung</span></div>
      <div class="SP-Scheduling SP-Teaser__scheduling SPc-accent"><span><span class="SP-Scheduling__date">13.06.2026</span><span class="SP-Scheduling__time"> 12:00 Uhr</span></span></div>
      <h1 class="SP-Teaser__headline">Fahrradexkursion durch das Klimaviertel Bonn</h1>
    </header></div>
  </a>
</article></li>
"""

        events = bonn.events_from_sport_teasers(html)

        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["title"], "Fahrradexkursion durch das Klimaviertel Bonn")
        self.assertEqual(events[0]["date"], "2026-06-13")
        self.assertEqual(events[0]["time"], "12:00")
        self.assertEqual(
            events[0]["link"],
            "https://www.bonn.de/veranstaltungskalender/veranstaltungen/hauptkalender/extern/Fahrradexkursion-durch-das-Klimaviertel-Bonn.php",
        )
        self.assertEqual(events[0]["source"], "Bonn.de Sports")
        self.assertEqual(
            bonn._clean_event_href(
                "/event.php?occurrence=42&p=sig%3Atemporary&language=de"
            ),
            "/event.php?occurrence=42&language=de",
        )

    def test_bonnjetzt_skips_gruene_jugend_events(self):
        html = """
<article itemtype="https://schema.org/Event">
  <a href="/event/grune-jugend-bonn-aktiventreffen-9" itemprop="url">
    <h2 class="title p-name">Grüne Jugend Bonn Aktiventreffen</h2>
  </a>
  <time datetime="2026-06-12" itemprop="startDate">Fr., 12. Juni, 18:00</time>
  <time itemprop="endDate" content="2026-06-12T20:00:00"></time>
  <span itemprop="name">Kreisgeschäftsstelle der Grünen Bonn</span>
  <div itemprop="address">Bonn</div>
  <span class="v-chip__content">Bonn</span>
  <span class="v-chip__content">Grüne</span>
  <span class="v-chip__content">Politik</span>
</article>
"""

        with patch("nrw_events.common.fetch_url", return_value=html):
            events = bonnjetzt.fetch()

        self.assertEqual(events, [])

    def test_bonnjetzt_keeps_multiday_events_that_end_in_window(self):
        html = """
<article itemtype="https://schema.org/Event">
  <a href="/event/bonner-sommer-ausstellung" itemprop="url">
    <h2 class="title p-name">Bonner Sommer Ausstellung</h2>
  </a>
  <time datetime="2026-06-01" itemprop="startDate">Mo., 1. Juni</time>
  <time itemprop="endDate" content="2026-06-12T20:00:00"></time>
  <span itemprop="name">Kunsthaus Bonn</span>
  <div itemprop="address">Bonn</div>
  <span class="v-chip__content">Ausstellung</span>
  <span class="v-chip__content">Kultur</span>
</article>
"""

        with patch("nrw_events.common.fetch_url", return_value=html):
            events = bonnjetzt.fetch()

        self.assertEqual(len(events), 1)
        self.assertFalse(common.is_junk_event(events[0]))

    def test_bonnjetzt_emits_date_only_iso_date_and_keeps_time_label(self):
        html = """
<article itemtype="https://schema.org/Event">
  <a href="/event/garagenflohmarkt" itemprop="url">
    <h2 class="title p-name">Garagenflohmarkt</h2>
  </a>
  <time datetime="2026-06-12 11:00" itemprop="startDate">Freitag, 12. Juni, 11:00-16:00</time>
  <time itemprop="endDate" content="2026-06-12T16:00:00"></time>
  <span itemprop="name">Bonn Hoholz</span>
  <div itemprop="address">Bonn</div>
  <span class="v-chip__content">Flohmarkt</span>
</article>
"""

        with patch("nrw_events.common.fetch_url", return_value=html):
            events = bonnjetzt.fetch()

        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["date"], "2026-06-12")
        self.assertEqual(events[0]["time"], "11:00–16:00")
        self.assertIn("Freitag, 12. Juni", events[0]["time_note"])

    def test_make_event_skips_regular_wochenmarkt_entries(self):
        event = common.make_event(
            "Wochenmarkt in Bonn-Duisdorf",
            datetime(2026, 6, 12, 8),
            datetime(2026, 6, 12, 13),
            "Duisdorfer Rathausplatz",
            "Bonn",
            "Regelmäßiger Wochenmarkt mit regionalen Waren",
            "https://www.bonn.de/veranstaltungen/wochenmarkt-duisdorf.php",
            "Bonn.de",
            "markt wochenmarkt",
        )

        self.assertIsNone(event)

    def test_make_event_skips_regular_frischemarkt_entries(self):
        event = common.make_event(
            "Frischemarkt in der Innenstadt",
            datetime(2026, 6, 12, 7),
            datetime(2026, 6, 12, 16),
            "Marktplatz",
            "Brühl",
            "Angeboten werden regionale Frischeprodukte in hoher Qualität und Blumen.",
            "https://example.test/veranstaltungen/frischemarkt.php?date=2026-06-12",
            "Regionalkalender",
            "markt frischemarkt",
        )

        self.assertIsNone(event)

    def test_make_event_keeps_special_markets_that_mention_wochenmarkt(self):
        event = common.make_event(
            "Wochenmarkt-Spezial: Feierabendmarkt und Flohmarkt",
            datetime(2026, 6, 12, 18),
            datetime(2026, 6, 12, 22),
            "Marktplatz",
            "Bonn",
            "Spezialmarkt mit Live-Musik nach dem regulären Wochenmarkt",
            "https://www.bonn.de/veranstaltungen/feierabendmarkt-flohmarkt.php",
            "Bonn.de",
            "markt wochenmarkt flohmarkt",
        )

        self.assertIsNotNone(event)

    def test_make_event_preserves_free_admission_from_raw_description(self):
        cases = [
            (
                "Moovy NRW",
                "Mit dem kostenfreien Tanzfilm-Workshop im Kunsthaus. Sämtliche Angebote sind kostenlos.",
                "kostenlos",
            ),
            (
                "Uta Rings - In den Farbräumen",
                "Die Fensterinstallation wird gezeigt. Editionen von Künstlerinnen und Künstlern. Eintritt frei",
                "kostenlos",
            ),
            (
                "Wanderung mit Anmeldung",
                "Rucksackverpflegung bitte mitbringen. Es wird um eine kurze Anmeldung (kostenlos) gebeten.",
                "",
            ),
        ]

        for title, description, expected_price in cases:
            with self.subTest(title=title):
                event = common.make_event(
                    title,
                    datetime(2026, 6, 12, 18),
                    datetime(2026, 6, 12, 20),
                    "Testort",
                    "Bonn",
                    description,
                    "https://example.test/event",
                    "Test",
                    "kultur workshop",
                )

                self.assertIsNotNone(event)
                self.assertEqual(event["price"], expected_price)

    def test_make_event_skips_routine_and_political_calendar_noise(self):
        cases = [
            (
                "Sitzung des Ausschusses für Umwelt",
                "Rathaus",
                "Tagesordnung und politische Beratung der Stadtverordneten",
                "https://www.bonn.de/ratsinformationssystem/sitzung.php",
                "Politik Sitzung Ausschuss",
            ),
            (
                "Sprechtag Seniorenvertretung",
                "Stadthaus",
                "Regelmäßige Beratung ohne Kulturprogramm",
                "https://www.bonn.de/sprechstunde-seniorenvertretung.php",
                "Beratung",
            ),
            (
                "Seniorengymnastik im Quartier",
                "Begegnungszentrum",
                "Wöchentlich wiederkehrender Kurs",
                "https://www.bonn.de/seniorengymnastik.php",
                "Sport Kurs",
            ),
        ]

        for title, venue, description, link, category in cases:
            with self.subTest(title=title):
                event = common.make_event(
                    title,
                    datetime(2026, 6, 12, 10),
                    datetime(2026, 6, 12, 11),
                    venue,
                    "Bonn",
                    description,
                    link,
                    "Bonn.de",
                    category,
                )
                self.assertIsNone(event)

    def test_make_event_keeps_actual_political_culture_events(self):
        event = common.make_event(
            "Kabarett zur Kommunalwahl und Ratssitzung",
            datetime(2026, 6, 12, 20),
            datetime(2026, 6, 12, 22),
            "Pantheon",
            "Bonn",
            "Satirischer Bühnenabend über Fraktion und Ausschuss mit Musik",
            "https://www.pantheon.de/event/kabarett-kommunalwahl-ratssitzung",
            "Pantheon",
            "Kabarett Theater",
        )

        self.assertIsNotNone(event)

    def test_make_event_sanitizes_scraper_time_artifacts(self):
        cases = [
            (datetime(2026, 6, 12, 19, 0), datetime(2026, 6, 12, 23, 59), "", "19:00"),
            (datetime(2026, 6, 12, 19, 0), datetime(2026, 6, 13, 0, 0), "", "19:00"),
            (datetime(2026, 6, 12, 16, 18), datetime(2026, 6, 12, 16, 30), "", "16:15"),
            (datetime(2026, 6, 12, 19, 31), None, "", "19:31"),
            (datetime(2026, 6, 12, 19, 31), datetime(2026, 6, 12, 22, 30), "", "19:31–22:30"),
            (datetime(2026, 6, 12, 20, 0), datetime(2026, 6, 12, 22, 30), "", "20:00–22:30"),
            (None, None, "16:18 bis 16:30", "16:15"),
            (None, None, "19:31 bis 22:30", "19:31–22:30"),
            (None, None, "19:00 bis 23:59", "19:00"),
        ]

        for start_dt, end_dt, time_text, expected in cases:
            with self.subTest(time_text=time_text, start=start_dt, end=end_dt):
                event = common.make_event(
                    "Testkonzert",
                    start_dt,
                    end_dt,
                    "Pantheon",
                    "Bonn",
                    "Live-Musik",
                    "https://www.pantheon.de/event/testkonzert",
                    "Pantheon",
                    "Konzert",
                    time_text=time_text,
                )
                self.assertIsNotNone(event)
                self.assertEqual(event and event["time"], expected)

    def test_make_event_keeps_timed_events_on_window_end_date(self):
        event = common.make_event(
            "Abendkonzert am letzten Fenstertag",
            datetime(2026, 6, 21, 20),
            datetime(2026, 6, 21, 22),
            "Pantheon",
            "Bonn",
            "Live-Musik",
            "https://www.pantheon.de/programm/#t1",
            "Pantheon",
            "Konzert",
        )

        self.assertIsNotNone(event)
        self.assertEqual(event and event["date"], "2026-06-21")
        self.assertEqual(event and event["time"], "20:00–22:00")

    def test_make_event_suppresses_raw_api_outbound_links(self):
        links = [
            "https://example.org/events.json",
            "https://example.org/api/events/123",
            "https://example.org/?eventId=123&format=json",
        ]

        for link in links:
            with self.subTest(link=link):
                event = common.make_event(
                    "Jazzsommer Bonn",
                    datetime(2026, 6, 12, 20),
                    datetime(2026, 6, 12, 22),
                    "Pantheon",
                    "Bonn",
                    "Live-Musik",
                    link,
                    "Test",
                    "Konzert",
                )
                self.assertIsNotNone(event)
                self.assertEqual(event and event["link"], "")

    def test_make_event_hard_blocks_static_attraction_and_stammtisch_noise(self):
        cases = [
            (
                "Phantasialand Brühl",
                "Brühl",
                "Freizeitpark-Seite aus dem kommunalen Kalender",
                "https://www.bruehl.de/veranstaltungskalender/veranstaltungen/hauptkalender/phantasialand-bruehl.php",
                "kommunal kultur markt ausstellung konzert führung",
            ),
            (
                "Inklusiver Stammtisch",
                "Bonn",
                "Offener Treff ohne Kulturprogramm",
                "https://example.org/events/inklusiver-stammtisch",
                "Soziales Treffpunkt",
            ),
        ]

        for title, venue, description, link, category in cases:
            with self.subTest(title=title):
                event = common.make_event(
                    title,
                    datetime(2026, 6, 12, 18),
                    datetime(2026, 6, 12, 20),
                    venue,
                    "Bonn",
                    description,
                    link,
                    "SiteKit regional",
                    category,
                )
                self.assertIsNone(event)

    def test_make_event_skips_recurring_course_and_club_listing_noise(self):
        cases = [
            (
                "FELDENKRAIS-KURS MIT BETTINA HEYNE",
                "Der Kurs findet immer freitags statt. Der Kurs kostet 48 Euro und beinhaltet 6 Kurseinheiten.",
                "Workshop Kurs",
            ),
            (
                "UMGANG MIT SMARTPHONE, TABLET UND PC",
                "In der Begegnungsstätte CLUB gibt es heute Tipps. Anmeldungen werden unter der Telefonnummer entgegengenommen.",
                "Beratung",
            ),
            (
                "Foto Club Wachtberg - Clubabend",
                "Regelmäßiger Clubabend zum Austausch von Fotoamateuren.",
                "Treffpunkt",
            ),
        ]

        for title, description, category in cases:
            with self.subTest(title=title):
                event = common.make_event(
                    title,
                    datetime(2026, 6, 12, 18),
                    datetime(2026, 6, 12, 20),
                    "Begegnungsstätte",
                    "Bonn",
                    description,
                    "https://example.org/event",
                    "Test",
                    category,
                )
                self.assertIsNone(event)

    def test_make_event_truncates_very_long_descriptions(self):
        event = common.make_event(
            "Sommerkonzert",
            datetime(2026, 6, 12, 20),
            datetime(2026, 6, 12, 22),
            "Pantheon",
            "Bonn",
            "Live-Musik " + ("sehr lange Beschreibung " * 80),
            "https://www.pantheon.de/event/sommerkonzert",
            "Pantheon",
            "Konzert",
        )

        self.assertIsNotNone(event)
        self.assertLessEqual(len(event and event["description"]), common.DESCRIPTION_MAX_CHARS + 1)

    def test_make_event_preserves_cancelled_or_postponed_events(self):
        cases = [
            ("-ABGESAGT- Jazzabend im Pantheon", "Heute leider abgesagt"),
            ("Veranstaltung fällt leider aus! Erleben Sie ein Stück lebendiger Geschichte", "Die historische Wassermühle öffnet ihre Tore."),
            ("Konzert im Park", "Die Veranstaltung entfällt krankheitsbedingt."),
            ("Lesung mit Autorin", "Der Termin fällt aus und wird nachgeholt."),
            ("Lesung mit Autorin – FINDET NICHT STATT!", ""),
            ("Theaterabend verschoben", "Neuer Termin folgt"),
            ("Theaterabend verlegt", "Neuer Termin folgt"),
        ]

        for title, description in cases:
            with self.subTest(title=title):
                event = common.make_event(
                    title,
                    datetime(2026, 6, 12, 20),
                    datetime(2026, 6, 12, 22),
                    "Pantheon",
                    "Bonn",
                    description,
                    "https://www.pantheon.de/event/jazzabend",
                    "Pantheon",
                    "Konzert Kultur",
                )
                self.assertIsNotNone(event)
                self.assertIn(event and event["status"], {"cancelled", "postponed"})

    def test_make_event_keeps_live_events_with_non_status_cancel_words(self):
        cases = [
            ("Ausstellung: Abgesagte Pläne der Stadtgeschichte", "Historische Ausstellung."),
            ("Performance: Fällt aus dem Rahmen", "Der Eintritt entfällt für Mitglieder."),
        ]

        for title, description in cases:
            with self.subTest(title=title):
                event = common.make_event(
                    title,
                    datetime(2026, 6, 12, 18),
                    datetime(2026, 6, 12, 20),
                    "Stadtmuseum",
                    "Bonn",
                    description,
                    "https://stadtmuseum.example/events/ausstellung",
                    "Stadtmuseum",
                    "Ausstellung",
                )
                self.assertIsNotNone(event)

    def test_make_event_normalizes_known_venue_casing(self):
        event = common.make_event(
            "Sommerkonzert",
            datetime(2026, 6, 12, 20),
            datetime(2026, 6, 12, 22),
            "stadthalle remagen",
            "remagen",
            "Live-Musik",
            "https://example.org/events/sommerkonzert",
            "Test",
            "Konzert",
        )

        self.assertIsNotNone(event)
        self.assertEqual(event and event["venue"], "Stadthalle Remagen")
        self.assertEqual(event and event["city"], "Remagen")

    def test_bad_muenstereifel_skips_broad_recurring_listing_ranges(self):
        html = """
        <div class="veranst_singleItem clearfix">
          <div class="veranst_singleItem_Headline_Dateline">01.01.2026 - 31.12.2026</div>
          <div class="veranst_singleItem_Headline">Montagswanderung</div>
          <div class="veranst_singleItem_Ort">Rathaus</div>
          <a href="/tourismus/veranstaltungen/montagswanderung">mehr</a>
        </div></div></div>
        <div class="veranst_singleItem clearfix">
          <div class="veranst_singleItem_Headline_Dateline">13.06.2026 - 14.06.2026</div>
          <div class="veranst_singleItem_Headline">Historisches Stadtfest</div>
          <div class="veranst_singleItem_Ort">Altstadt</div>
          <a href="/tourismus/veranstaltungen/stadtfest">mehr</a>
        </div></div></div>
        """

        events = regional_tourism._events_from_bad_muenstereifel(html)

        self.assertEqual([event["title"] for event in events], ["Historisches Stadtfest"])
        self.assertEqual(events[0]["date"], "2026-06-13")
        self.assertEqual(events[0]["end_date"], "2026-06-14")

    def test_kunstmuseum_bonn_calendar_teasers_create_events(self):
        html = """
        <a href="https://www.kunstmuseum-bonn.de/de/besuch/kalender/eroeffnung-human-ai-art-award-2026/">
          <figure>
            <figcaption class="teaser-caption">
              <p class="teaser-date">Sa. 20.06.2026, 19:00 Uhr</p>
              <h4 class="teaser-title">ERÖFFNUNG – HUMAN AI ART AWARD 2026</h4>
              <p class="teaser-meta">Eröffnung</p>
            </figcaption>
          </figure>
        </a>
        """

        events = kunstmuseum_bonn.events_from_html(html)

        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["title"], "Eröffnung – Human AI Art Award 2026")
        self.assertEqual(events[0]["date"], "2026-06-20")
        self.assertEqual(events[0]["time"], "19:00")
        self.assertEqual(events[0]["venue"], "Kunstmuseum Bonn")

    def test_sankt_augustin_mec_articles_create_events_and_junk_filter_applies(self):
        html = """
        <article class="mec-event-article mec-clear" itemscope>
          <div class="mec-event-content">
            <h3 class="mec-event-title">
              <a class="mec-color-hover" href="https://www.sankt-augustin.de/veranstaltungen/hunnenlager-2/?occurrence=2026-06-20&time=1781960400">Hunnenlager</a>
            </h3>
            <div class="mec-event-description">Der Hunnen aus dem Siegtal <span>...</span></div>
          </div>
          <span class="mec-start-date-label" itemprop="startDate">20 Juni</span>
          <div class="mec-time-details"><span class="mec-start-time">13:00</span></div>
          <div class="mec-venue-details"> <span>Stadtpark am Jugendzentrum</span>
            <address class="mec-event-address"><span>Bonner Straße 104, 53757 Sankt Augustin</span></address>
          </div>
        </article>
        <article class="mec-event-article mec-clear" itemscope>
          <h3 class="mec-event-title">
            <a href="https://www.sankt-augustin.de/veranstaltungen/wer-rastet-der-rostet-23/?occurrence=2026-06-22">Wer rastet, der rostet</a>
          </h3>
          <div class="mec-event-description">Gleichgewichts- und Sturzprophylaxe-Kur.</div>
          <span class="mec-start-date-label" itemprop="startDate">22 Juni</span>
          <div class="mec-time-details"><span class="mec-start-time">10:00</span> - <span class="mec-end-time">11:00</span></div>
          <div class="mec-venue-details"> <span>Ballettsaal Musikschule</span></div>
        </article>
        """

        events = requested_venues._events_from_sankt_augustin(html)

        self.assertEqual(
            [event["title"] for event in events],
            ["Hunnenlager", "Wer rastet, der rostet"],
        )
        self.assertEqual(events[0]["date"], "2026-06-20")
        self.assertEqual(events[0]["time"], "13:00")
        self.assertEqual(events[0]["city"], "Sankt Augustin")

    def test_sankt_augustin_overview_adds_later_occurrences_without_duplicates(self):
        # The public archive is capped at 12 cards; the overview's masonry cards show
        # the missing January 5/6 dates, while its calendar cells duplicate some dates.
        patch_window(self, datetime(2026, 12, 26), datetime(2027, 1, 22))
        title = "Winzerzauber in Sankt Augustin mit Einkehrhäuschen – Verlängert bis 06. Januar 2027"
        base = "https://www.sankt-augustin.de/veranstaltungen/winzerzauber-2026-in-sankt-augustin-mit-einkehrhaeuschen/"
        def link(day):
            return f"{base}?occurrence={day}"
        archive = f"""
        <article class="mec-event-article mec-clear" itemscope>
          <h3 class="mec-event-title"><a href="{link('2027-01-04')}">{title}</a></h3>
          <div class="mec-event-description">Wein und Punsch</div>
          <span class="mec-start-time">16:00</span><span class="mec-end-time">22:00</span>
          <div class="mec-venue-details"><span>Karl-Gatzweiler-Platz</span></div>
          <address class="mec-event-address"><span>Markt 1, 53757 Sankt Augustin</span></address>
        </article>"""
        def card(day):
            return f"""
            <article class="mec-event-article mec-clear">
              <div class="mec-masonry-content mec-event-grid-modern">
                <div class="mec-event-detail">16:00 - 22:00</div>
                <h6 class="mec-location">Karl-Gatzweiler-Platz</h6>
                <address class="mec-events-address"><span class="mec-address">Markt 1, 53757 Sankt Augustin</span></address>
                <h4 class="mec-event-title"><a data-event-id="47239" href="{link(day)}">{title}</a></h4>
                <div class="mec-event-description mec-events-content"><p>Wein und Punsch</p></div>
              </div>
            </article>"""
        thumbnail = f'<article class="mec-event-article"><h4 class="mec-event-title"><a href="{link("2027-01-05")}">{title}</a></h4></article>'
        overview = thumbnail + "".join(card(day) for day in ("2027-01-04", "2027-01-05", "2027-01-06"))
        with patch("nrw_events.common.fetch_url", side_effect=[archive, overview]) as fetch:
            events = requested_venues._fetch_sankt_augustin()
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual([e["date"] for e in events], ["2027-01-04", "2027-01-05", "2027-01-06"])
        self.assertTrue(all(e["time"] == "16:00–22:00" for e in events))
        self.assertTrue(all(e["venue"] == "Karl-Gatzweiler-Platz" for e in events))
        self.assertTrue(all(e["venue_address"] == "Markt 1, 53757 Sankt Augustin" for e in events))
        self.assertTrue(all(e["source_id"] == "sankt-augustin-events" for e in events))
        # Archive failure must not stop the independent overview; overview failure retains archive.
        with patch("nrw_events.common.fetch_url", side_effect=[OSError("archive unavailable"), overview]):
            self.assertEqual(len(requested_venues._fetch_sankt_augustin()), 3)
        with patch("nrw_events.common.fetch_url", side_effect=[archive, OSError("overview unavailable")]):
            self.assertEqual(len(requested_venues._fetch_sankt_augustin()), 1)

    def test_sankt_augustin_overview_empty_address_does_not_absorb_title(self):
        patch_window(self, datetime(2026, 12, 26), datetime(2027, 1, 22))
        html = """
        <article class="mec-event-article mec-clear">
          <div class="mec-masonry-content mec-event-grid-modern">
            <div class="mec-event-detail">09:30 - 10:45</div>
            <h6 class="mec-location">Ballettsaal Musikschule</h6>
            <address class="mec-events-address"><span class="mec-address"></span></address>
            <h4 class="mec-event-title"><a href="https://www.sankt-augustin.de/veranstaltungen/yoga/?occurrence=2027-01-07">Yoga für alle</a><span class="event-color"></span></h4>
          </div>
        </article>"""
        events = requested_venues._events_from_sankt_augustin(html)
        self.assertEqual([e["venue"] for e in events], ["Ballettsaal Musikschule"])

    def test_pantheon_program_items_create_anchor_links_and_skip_rescheduled_old_date(self):
        html = """
        <a href="/programm/?date=2026-06">Juni 2026</a>
        <li id="t597636">
          <div class="event-date-1">20.</div><div class="event-date-3">Juni</div><div class="event-time">18:00</div>
          <div class="event-location outwards"><a name="t597636">Pantheon</a></div>
          <h2 class="event-title">Dr. Pop Special</h2>
          <h3 class="event-type">Veranstaltung wurde vom 20.6. auf den 28.8. verlegt</h3>
          <div class="event-message event-reschedule"><p>VERSCHOBEN! Neuer Termin am "28.08.2026 20:00"</p></div>
        </li>
        <li id="t637485">
          <div class="event-date-1">21.</div><div class="event-date-3">Juni</div><div class="event-time">17:30</div>
          <div class="event-location outwards"><a name="t637485">Pantheon</a></div>
          <h2 class="event-title">International Voices Choir - Let's Go to the Movies</h2>
        </li>
        """

        events = requested_venues._events_from_pantheon(html)

        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["title"], "International Voices Choir - Let's Go to the Movies")
        self.assertEqual(events[0]["date"], "2026-06-21")
        self.assertEqual(events[0]["link"], "https://www.pantheon.de/programm/#t637485")

    def test_pantheon_year_matches_the_first_event_month_not_an_unrelated_link(self):
        html = """
        <a href="/programm/?date=2025-12">Archiv</a>
        <a href="/programm/?date=2027-01">Januar 2027</a>
        <li id="t700001">
          <div class="event-date-1">5.</div><div class="event-date-3">Januar</div>
          <div class="event-time">20:00</div>
          <h2 class="event-title">Neujahrskabarett</h2>
        </li>
        """

        events = requested_venues._events_from_pantheon(html)

        self.assertEqual(events[0]["date"], "2027-01-05")

    def test_springmaus_program_cards_create_events(self):
        html = """
        <div class="bg-[#aba199] p-2 mb-2.5">
          <a class="flex text-lg sm:text-xl leading-tight divide-x-2 divide-brand-primary mb-2" href="events/alles-bleibt-anders-1348.html">
            <div class="pr-2">Sa <span class="">20.</span> Jun. 2026</div>
            <div class="pl-2">20:00 Uhr</div>
          </a>
          <h3 class="text-2xl leading-tight font-bold mb-1">
            <a href="events/alles-bleibt-anders-1348.html">Springmaus Improvisationstheater - Alles bleibt anders</a>
          </h3>
          <div class="leading-tight">ab 30,00 €</div>
        </div>
        """

        events = requested_venues._events_from_springmaus(html)

        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["title"], "Springmaus Improvisationstheater - Alles bleibt anders")
        self.assertEqual(events[0]["date"], "2026-06-20")
        self.assertEqual(events[0]["time"], "20:00")

    def test_haus_der_geschichte_panels_create_events_and_preserve_external_venues(self):
        html = """
        <div class="panel bonn" data-eventtype="1,76" data-date="20260620">
          <div class="panel-heading">
            <div class="calendar-events-time">15:00 Uhr</div>
            <h6>Ausstellungsbegleitung <span class="black"></span></h6>
            <h4>Begleitung durch die Dauerausstellung</h4>
            Eintritt frei
          </div>
          <div class="calendar-bodycopy"><p>Eine öffentliche Begleitung durch die neue Dauerausstellung.</p></div>
          <a class="hidden" href="/haus-der-geschichte/veranstaltungen/begleitung-dauerausstellung">Details</a>
        </div>
        <div class="panel bonn" data-eventtype="20" data-date="20260621">
          <div class="panel-heading">
            <div class="calendar-events-time">19:30 Uhr</div>
            <h6>Konzert <span class="black">Bundesrat Bonn, Platz der Vereinten Nationen 7, 53113 Bonn</span></h6>
            <h4>Konzert im Bundesrat</h4>
          </div>
          <div class="calendar-bodycopy"><p>Das Konzert findet nicht im Museum statt.</p></div>
          <a class="hidden" href="/haus-der-geschichte/veranstaltungen/konzert-im-bundesrat">Details</a>
        </div>
        """

        events = haus_der_geschichte.events_from_html(html)

        self.assertEqual([event["title"] for event in events], [
            "Begleitung durch die Dauerausstellung",
            "Konzert im Bundesrat",
        ])
        self.assertEqual(events[0]["date"], "2026-06-20")
        self.assertEqual(events[0]["time"], "15:00")
        self.assertEqual(events[0]["venue"], "Haus der Geschichte")
        self.assertEqual(events[0]["price"], "kostenlos")
        self.assertEqual(
            events[0]["link"],
            "https://www.hdg.de/haus-der-geschichte/veranstaltungen/begleitung-dauerausstellung",
        )
        self.assertEqual(events[1]["venue"], "Bundesrat Bonn")

    def test_haus_der_geschichte_source_is_registered(self):
        self.assertIn("Haus der Geschichte", SOURCES)

    def test_brueckenforum_cards_skip_abiball_and_keep_public_events(self):
        html = """
        <div class="col module"><div class="event-single">
          <div class="event-info">
            <h3 class="event-headline live-show">LIVE-SHOW</h3><span class="d-block">–</span>
            <h4>Summer Dance Show · 2026</h4>
          </div>
          <div class="row event-date"><div><span class="date">20/06/2026</span></div>
            <div><a href="https://www.brueckenforum.de/events/summer-dance-show-%c2%b7-2026/"><i></i></a></div>
          </div>
        </div></div></div>
        <div class="col module"><div class="event-single">
          <div class="event-info">
            <h3 class="event-headline abiball">Ball/Abiball</h3><span class="d-block">–</span>
            <h4>Abiball Helmholtz Gymnasium</h4>
          </div>
          <div class="row event-date"><div><span class="date">28/06/2026</span></div>
            <div><a href="https://www.brueckenforum.de/events/abiball-helmholtz-gymnasium/"><i></i></a></div>
          </div>
        </div></div></div>
        """

        events = requested_venues._events_from_brueckenforum(html)

        self.assertEqual([event["title"] for event in events], ["Summer Dance Show · 2026"])
        self.assertEqual(events[0]["date"], "2026-06-20")

    def test_requested_sources_are_registered(self):
        expected_sources = {
            "Naturregion Sieg",
            "Troisdorf",
            "ionas4 regional",
            "SiteKit regional",
            "Standard regional feeds",
            "Regional HTML calendars",
            "Deskline regional",
            "Regional venues",
            "Bonn.de Sports",
            "Requested venue calendars",
        }

        self.assertLessEqual(expected_sources, set(SOURCES))

def case_class(name, predicate):
    """Build a discoverable case class from this fixture/case library."""
    selected = {
        method_name for method_name in SourceParserTests.__dict__
        if method_name.startswith("test_") and predicate(method_name)
    }
    return type(name, (SourceParserTests,), {
        "__module__": __name__,
        **{method_name: None for method_name in SourceParserTests.__dict__
           if method_name.startswith("test_") and method_name not in selected},
    })


if __name__ == "__main__":
    unittest.main()
