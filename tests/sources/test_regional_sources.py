import unittest
from datetime import datetime
from unittest.mock import patch

from nrw_events import common, report, validation
from nrw_events.sources import naturregion_sieg, regional_venues

from tests.helpers import patch_window

from .parser_cases import case_class

BONN_MARKERS = (
    "bonn", "brotfabrik", "pantheon", "kult41", "kunstmuseum",
    "bundeskunsthalle", "botanical", "springmaus", "repair_cafes",
    "brueckenforum", "vox_bona",
)
PIPELINE_MARKERS = ("make_event", "search_fallback", "date_for_window", "ical_")


RegionalSourceTests = case_class(
    "RegionalSourceTests",
    lambda name: not any(marker in name for marker in BONN_MARKERS + PIPELINE_MARKERS),
)


class RheinbachParserTests(unittest.TestCase):
    def setUp(self):
        self.cache_env = patch.dict(
            "os.environ", {"NRW_EVENTS_DETAIL_CACHE_TTL_HOURS": "0"})
        self.cache_env.start()
        common._reset_detail_page_cache()
        patch_window(self, datetime(2026, 7, 13), datetime(2026, 7, 26))

    def tearDown(self):
        common._reset_detail_page_cache()
        self.cache_env.stop()

    def test_rheinbach_uses_detail_copy_and_structured_listing_fields(self):
        listing_html = """
<div class="row event-item mb-4">
  <div class="categories">
    <span>Aktiv</span>, <span>Rheinbach</span>
  </div>
  <p class="date">Dienstag, 14.07.2026</p>
  <a href="/veranstaltungen/veranstaltung/wald-und-kaffee--598">
    <h2 class="h3 title">Wald und Kaffee</h2>
  </a>
  <div class="time"><span>14:00 Uhr</span></div>
  <p class="location">Eifelhaus, Neukirchener Weg 11, Rheinbach</p>
</div>
<button class="event-more-button">mehr</button>
"""
        detail_html = """
<div class="event-detail">
  <div class="teaser"><b><p>&nbsp;</p></b></div>
  <div class="bodytext">
    <p>Kleine Wanderung im Rheinbacher Wald und anschließend Kaffee trinken im Eifelhaus</p>
  </div>
  <div class="additional_info"><p>Eifel- und Heimatverein Rheinbach e.V.</p></div>
</div>
"""

        events = regional_venues._events_from_rheinbach(
            listing_html,
            detail_fetcher=lambda _url: detail_html,
        )

        self.assertEqual(len(events), 1)
        event = events[0]
        self.assertEqual(event["title"], "Wald und Kaffee")
        self.assertEqual(event["time"], "14:00")
        self.assertEqual(event["venue"], "Eifelhaus")
        self.assertEqual(event["venue_address"], "Neukirchener Weg 11, Rheinbach")
        self.assertEqual(event["category_key"], "outdoor")
        self.assertIn("Kleine Wanderung im Rheinbacher Wald", event["description"])
        self.assertTrue(event["description"].endswith("."))
        self.assertNotIn("14 | 07 Aktiv", event["description"])

    def test_rheinbach_uses_first_paragraph_of_paragraph_title_card(self):
        listing = """
<div class="row event-item mb-4">
  <a href="/veranstaltungen/veranstaltung/mitmachen-mitfiebern-und-gutes-bewirken-der-internationale-tag-des-ehrenamtes-1081">
    <p class="date">Samstag, 05.12.2026</p>
    <p class="title">Mitmachen, mitfiebern und Gutes bewirken!
\x20
Der Internationale Tag des Ehrenamtes fällt auf den Vorabend des Nikolaustages – für das Freiwilligenzentrum BLICKWECHSEL ein schöner Anlass, beides miteinander zu verbinden. Mit einer Glücksrad-Aktion und viele</p>
  </a>
  <div class="time"><span>10:00 - 14:00 Uhr</span></div>
  <p class="location">Raiffeisen Passage Rheinbach</p>
</div>
<button class="event-more-button">mehr</button>
"""
        [event] = regional_venues._events_from_rheinbach(listing)
        self.assertEqual(event["title"], "Mitmachen, mitfiebern und Gutes bewirken!")
        self.assertEqual(event["date"], "2026-12-05")
        self.assertEqual(event["time"], "10:00–14:00")
        self.assertEqual(event["venue"], "Raiffeisen Passage Rheinbach")
        self.assertTrue(event["link"].endswith("ehrenamtes-1081"))

    def test_rheinbach_builds_a_complete_fallback_description(self):
        listing_html = """
<div class="row event-item mb-4">
  <div class="categories">
    <span>Allgemein</span>, <span>Sport</span>, <span>Aktiv</span>, <span>Rheinbach</span>
  </div>
  <p class="date">Montag, 13.07.2026</p>
  <a href="/veranstaltungen/veranstaltung/rckengymnastik-596">
    <h2 class="h3 title">Rückengymnastik</h2>
  </a>
  <div class="time"><span>18:00 - 19:00 Uhr</span></div>
  <p class="location">Freizeitpark Rheinbach</p>
</div>
<button class="event-more-button">mehr</button>
"""
        empty_detail_html = """
<div class="event-detail">
  <div class="teaser"><p>&nbsp;</p></div>
  <div class="bodytext"><p>&nbsp;</p></div>
</div>
"""

        [event] = regional_venues._events_from_rheinbach(
            listing_html,
            detail_fetcher=lambda _url: empty_detail_html,
        )

        self.assertEqual(event["title"], "Rückengymnastik")
        self.assertIn("Sport- und Aktivangebot", event["description"])
        self.assertIn("18:00 bis 19:00 Uhr", event["description"])
        self.assertIn("Freizeitpark Rheinbach", event["description"])
        self.assertTrue(event["description"].endswith("."))


class NaturregionSiegParserTests(unittest.TestCase):
    def setUp(self):
        self.cache_env = patch.dict(
            "os.environ", {"NRW_EVENTS_DETAIL_CACHE_TTL_HOURS": "0"})
        self.cache_env.start()
        common._reset_detail_page_cache()
        patch_window(self, datetime(2026, 7, 13), datetime(2026, 7, 26))

    def tearDown(self):
        common._reset_detail_page_cache()
        self.cache_env.stop()

    def test_detail_merge_preserves_explicit_admission_provenance(self):
        listing = {
            "title": "Mittelalter-Markt",
            "description": "Markt mit Handwerk und Musik.",
            "price": "",
            "admission_basis": "",
        }
        detail = {
            "description": "Markt mit Handwerk und Musik. Eintritt frei.",
            "price": "kostenlos",
            "admission_basis": "explicit",
        }

        merged = naturregion_sieg._merge_detail_event(listing, detail)

        self.assertEqual(merged["price"], "kostenlos")
        self.assertEqual(merged["admission_basis"], "explicit")

    def test_fetch_enriches_listing_event_from_detail_jsonld(self):
        listing_html = """
<div class="tile tile--one-quarter tile--single-height">
  <a href="/event/besucherfuehrung-grube-silberhardt" class="tile__link">
    <span class="tile__label-text">14.07.2026</span>
    <p class="header__head">Besucherführung Grube Silberhardt</p>
    <span class="icontext__text">Besucherbergwerk Grube Silberhardt, Windeck</span>
  </a>
</div>
"""
        detail_html = """
<script type="application/ld+json">
{
  "@context": "https://schema.org",
  "@type": ["Event", "WebPage"],
  "name": "Besucherführung Grube Silberhardt",
  "description": "<p>Die Führung zeigt den historischen Erzabbau im Besucherbergwerk.</p>",
  "startDate": "2026-07-14T11:30:00+02:00",
  "endDate": "2026-07-14T13:00:00+02:00",
  "url": "https://naturregion-sieg.de/event/besucherfuehrung-grube-silberhardt",
  "location": {
    "@type": "Place",
    "name": "Besucherbergwerk Grube Silberhardt",
    "address": {"@type": "PostalAddress", "addressLocality": "Windeck"}
  }
}
</script>
"""

        def fake_fetch(url, *args, **kwargs):
            if url == naturregion_sieg._URL:
                return listing_html
            self.assertEqual(
                url,
                "https://naturregion-sieg.de/event/besucherfuehrung-grube-silberhardt",
            )
            return detail_html

        with patch.object(common, "fetch_url", side_effect=fake_fetch):
            [event] = naturregion_sieg.fetch()

        self.assertEqual(event["description"], "Die Führung zeigt den historischen Erzabbau im Besucherbergwerk.")
        self.assertEqual(event["time"], "11:30–13:00")
        self.assertEqual(event["venue"], "Besucherbergwerk Grube Silberhardt")
        self.assertEqual(event["city"], "Windeck")
        self.assertEqual(event["category_key"], "outdoor")
        self.assertFalse(event["all_day"])

    def test_fetch_keeps_rich_copy_for_a_trusted_recurring_outdoor_event(self):
        listing_html = """
<div class="tile tile--one-quarter tile--single-height">
  <a href="/event/kraeuterwanderung-kleine-naturzeit-am-kloster-marienthal" class="tile__link">
    <span class="tile__label-text">16.07.2026</span>
    <p class="header__head">Kräuterwanderung &quot;Kleine Naturzeit&quot; Am Kloster Marienthal</p>
    <span class="icontext__text">Wildwuchs-Windeck Sandra Häfner, Windeck</span>
  </a>
</div>
"""
        detail_html = """
<script type="application/ld+json">
{
  "@context": "https://schema.org",
  "@type": ["Event", "WebPage"],
  "name": "Kräuterwanderung \\\"Kleine Naturzeit\\\" Am Kloster Marienthal",
  "description": "<p>Regelmäßige Streifzüge durch die Jahreszeiten: Wir entdecken Wildkräuter, Vögel und Tiere.</p>",
  "startDate": "2026-07-16T16:30:00+02:00",
  "endDate": "2026-07-16T18:30:00+02:00",
  "url": "https://naturregion-sieg.de/event/kraeuterwanderung-kleine-naturzeit-am-kloster-marienthal"
}
</script>
"""

        with patch.object(common, "fetch_url", side_effect=[listing_html, detail_html]):
            [event] = naturregion_sieg.fetch()

        self.assertIn("Wildkräuter, Vögel und Tiere", event["description"])
        self.assertNotIn("Weitere Informationen stehen", event["description"])
        self.assertEqual(event["time"], "16:30–18:30")
        self.assertEqual(event["start_at"], "2026-07-16T16:30+02:00")
        self.assertEqual(event["end_at"], "2026-07-16T18:30+02:00")
        self.assertEqual(event["category_key"], "outdoor")
        self.assertFalse(common.is_junk_event(event))

    def test_fetch_uses_detail_meta_description_when_jsonld_copy_is_empty(self):
        listing_html = """
<div class="tile tile--one-quarter tile--single-height">
  <a href="/event/grube-bindweide" class="tile__link">
    <span class="tile__label-text">16.07.2026</span>
    <p class="header__head">Erlebnis Besucherbergwerk Grube Bindweide</p>
    <span class="icontext__text">Besucherbergwerk Grube Bindweide, Steinebach/Sieg</span>
  </a>
</div>
"""
        detail_html = """
<meta property="og:description" content="Einfahrt in das Erlebnisbergwerk im Westerwald">
<script type="application/ld+json">
{
  "@context": "https://schema.org",
  "@type": "Event",
  "name": "Erlebnis Besucherbergwerk Grube Bindweide",
  "description": "",
  "startDate": "2026-07-16T13:00:00+02:00",
  "endDate": "2026-07-16T14:15:00+02:00"
}
</script>
"""

        with patch.object(common, "fetch_url", side_effect=[listing_html, detail_html]):
            [event] = naturregion_sieg.fetch()

        self.assertEqual(event["description"], "Einfahrt in das Erlebnisbergwerk im Westerwald")
        self.assertEqual(
            event["description_html"],
            "<p>Einfahrt in das Erlebnisbergwerk im Westerwald</p>",
        )
        self.assertEqual(event["description_source"], "scraped")
        self.assertEqual(event["time"], "13:00–14:15")

    def test_detail_meta_description_is_ignored_without_a_matching_occurrence(self):
        listing_html = """
<div class="tile tile--one-quarter tile--single-height">
  <a href="/event/grube-bindweide" class="tile__link">
    <span class="tile__label-text">16.07.2026</span>
    <p class="header__head">Erlebnis Besucherbergwerk Grube Bindweide</p>
    <span class="icontext__text">Besucherbergwerk Grube Bindweide, Steinebach/Sieg</span>
  </a>
</div>
"""
        [event] = common.events_from_ecmaps_tiles(
            listing_html,
            naturregion_sieg._SOURCE,
            naturregion_sieg._SOURCE,
            naturregion_sieg._CATEGORY,
            naturregion_sieg._TRUST,
            naturregion_sieg._BASE,
        )
        detail_html = """
<meta name="description" content="Generic regional tourism portal">
<script type="application/ld+json">
{
  "@context": "https://schema.org",
  "@type": "Event",
  "name": "Ein anderes Ereignis",
  "description": "",
  "startDate": "2026-07-17T13:00:00+02:00"
}
</script>
"""

        enriched = naturregion_sieg._enrich_from_detail(event, detail_html)

        self.assertEqual(enriched["description"], "")
        self.assertNotIn("Generic regional tourism portal", enriched["description"])

    def test_fetch_keeps_a_complete_fallback_when_detail_request_fails(self):
        listing_html = """
<div class="tile tile--one-quarter tile--single-height">
  <a href="/event/alpaka-wanderung" class="tile__link">
    <span class="tile__label-text">15.07.2026</span>
    <p class="header__head">Alpaka-Wanderung</p>
    <span class="icontext__text">Alpakas des Westens, Windeck</span>
  </a>
</div>
"""

        def fake_fetch(url, *args, **kwargs):
            if url == naturregion_sieg._URL:
                return listing_html
            raise TimeoutError("detail page timed out")

        with patch.object(common, "fetch_url", side_effect=fake_fetch), \
             patch.object(common, "log_source_error") as log_error:
            [event] = naturregion_sieg.fetch()

        self.assertIn("15.07.2026", event["description"])
        self.assertIn("Alpakas des Westens, Windeck", event["description"])
        self.assertTrue(event["description"].endswith("."))
        log_error.assert_called_once()

    def test_same_day_detail_sessions_survive_canonical_deduplication(self):
        listing_html = """
<div class="tile tile--one-quarter tile--single-height">
  <a href="/event/erlebnis-besucherbergwerk-grube-bindweide" class="tile__link">
    <span class="tile__label-text">15.07.2026</span>
    <p class="header__head">Erlebnis Besucherbergwerk Grube Bindweide</p>
    <span class="icontext__text">Besucherbergwerk Grube Bindweide, Steinebach/Sieg</span>
  </a>
</div>
"""
        detail_items = ",".join(
            f"""{{
              "@type": "Event",
              "name": "Erlebnis Besucherbergwerk Grube Bindweide",
              "description": "Einfahrt in das Erlebnisbergwerk im Westerwald.",
              "startDate": "2026-07-15T{start}:00+02:00",
              "endDate": "2026-07-15T{end}:00+02:00",
              "location": {{"@type": "Place", "name": "Besucherbergwerk Grube Bindweide",
                "address": {{"addressLocality": "Steinebach/Sieg"}}}}
            }}"""
            for start, end in (
                ("13:00", "14:15"), ("13:30", "14:45"), ("14:30", "15:45"),
                ("15:00", "16:15"), ("15:30", "16:45"),
            )
        )
        detail_html = (
            '<script type="application/ld+json">'
            '{"@context":"https://schema.org","@graph":[' + detail_items + "]}</script>"
        )

        with patch.object(common, "fetch_url", side_effect=[listing_html, detail_html]):
            events = naturregion_sieg.fetch()

        canonical = [validation.validate_event(event).to_dict() for event in events]
        deduped = report.deduplicate(canonical)

        self.assertEqual(len(deduped), 5)
        self.assertEqual(
            [event["time"] for event in deduped],
            ["13:00–14:15", "13:30–14:45", "14:30–15:45", "15:00–16:15", "15:30–16:45"],
        )
        self.assertTrue(all(not event["all_day"] for event in deduped))

    def test_detail_enrichment_respects_batch_budget_and_deduplicates_links(self):
        events = [
            {
                "title": f"Event {index}",
                "date": "2026-07-15",
                "start_date": "2026-07-15",
                "end_date": "2026-07-15",
                "link": f"https://naturregion-sieg.de/event/{index // 2}",
                "description": "",
                "city": "Windeck",
                "venue": "",
            }
            for index in range(20)
        ]
        clock = [0.0]
        calls = []

        def fetch_detail(url, *, cache_namespace, timeout, retry_attempts):
            calls.append((url, timeout, retry_attempts))
            clock[0] += timeout
            return ""

        with patch.dict("os.environ", {"NRW_EVENTS_DETAIL_BATCH_TIMEOUT_SECONDS": "25"}), \
             patch.object(naturregion_sieg.time, "monotonic", side_effect=lambda: clock[0]), \
             patch.object(common, "fetch_detail_url", side_effect=fetch_detail), \
             patch.object(
                 naturregion_sieg, "_detail_occurrences",
                 side_effect=lambda event, _html: [event],
             ):
            enriched = naturregion_sieg._enrich_listing_events(events)

        self.assertEqual(len(enriched), 20)
        self.assertLessEqual(clock[0], 25.0)
        self.assertEqual(len(calls), len({url for url, _timeout, _attempts in calls}))
        self.assertLess(len(calls), 10)
        self.assertTrue(all(attempts == 1 for _url, _timeout, attempts in calls))

    def test_generated_fallback_is_rebuilt_after_detail_recovers_time_range(self):
        event = {
            "title": "Draußen Aktiv",
            "date": "2026-07-15",
            "start_date": "2026-07-15",
            "end_date": "2026-07-15",
            "link": "https://naturregion-sieg.de/event/draussen-aktiv",
            "description": "„Draußen Aktiv“ findet am 15.07.2026 statt.",
            "description_source": "generated",
            "city": "Windeck",
            "venue": "Sportplatz",
        }
        detail_html = """
<script type="application/ld+json">
{"@context":"https://schema.org","@type":"Event","name":"Draußen Aktiv",
 "description":"","startDate":"2026-07-15T13:00:00+02:00",
 "endDate":"2026-07-15T14:15:00+02:00"}
</script>
"""

        [enriched] = naturregion_sieg._enrich_listing_events(
            [event], detail_fetcher=lambda _url: detail_html,
        )

        self.assertEqual(enriched["time"], "13:00–14:15")
        self.assertIn("von 13:00 bis 14:15 Uhr", enriched["description"])
        self.assertEqual(enriched["description_source"], "generated")
        self.assertTrue(enriched["_detail_page_enriched"])

    def test_detail_budget_expiry_keeps_events_without_degrading_source(self):
        events = [
            {
                "title": f"Event {index}",
                "date": "2026-07-15",
                "start_date": "2026-07-15",
                "end_date": "2026-07-15",
                "link": f"https://naturregion-sieg.de/event/{index}",
                "description": "",
                "city": "Windeck",
                "venue": "",
            }
            for index in range(5)
        ]

        with patch.dict("os.environ", {"NRW_EVENTS_DETAIL_BATCH_TIMEOUT_SECONDS": "0"}), \
             patch.object(common, "log_source_error") as log_error:
            enriched = naturregion_sieg._enrich_listing_events(events)

        self.assertEqual(len(enriched), 5)
        self.assertTrue(all(event["description"] for event in enriched))
        self.assertTrue(all(event["_detail_page_enriched"] for event in enriched))
        log_error.assert_not_called()
