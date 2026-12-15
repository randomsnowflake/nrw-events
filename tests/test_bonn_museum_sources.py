import unittest
from datetime import datetime
from unittest.mock import patch

from nrw_events import common, report
from nrw_events.health import SourceStatus
from nrw_events.identity import event_id
from nrw_events.source_execution import _run_source
from nrw_events.sources import (
    SOURCES,
    bonn,
    deutsches_museum_bonn,
    haus_der_geschichte,
    kunstmuseum_bonn,
    museum_koenig,
)

from tests.helpers import patch_window


class BonnMuseumSourceTests(unittest.TestCase):
    def setUp(self):
        patch_window(self, datetime(2026, 8, 1), datetime(2026, 8, 31))

    def test_haus_der_geschichte_recurring_guided_tours_create_occurrences(self):
        html = """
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
        <h4>Begleitungen zu den historischen Orten</h4>
        """

        events = haus_der_geschichte.guided_tours_from_html(html)
        sunday = [event for event in events if event["start_date"] == "2026-08-02"]

        self.assertEqual(
            [(event["title"], event["time"]) for event in sunday],
            [
                ("Öffentliche Begleitung „Nach Hitler“", "15:00"),
                ("Öffentliche Begleitung im Museumsgarten", "14:30"),
            ],
        )
        self.assertTrue(all(event["price"] == "kostenlos" for event in sunday))
        self.assertTrue(all("Anmeldung erforderlich" in event["description"] for event in sunday))
        self.assertTrue(all(
            event["source_id"] == "haus-der-geschichte-begleitungen"
            for event in sunday
        ))
        self.assertTrue(all(event["score"] >= 0.4 for event in sunday))

    def test_haus_der_geschichte_embedded_family_tours_are_searchable_occurrences(self):
        html = """
        <div class="panel bonn" data-eventtype="77" data-date="20260802">
          <div class="panel-heading">
            <div class="calendar-events-time">12:30 Uhr</div>
            <h6>Kinder- und Familienprogramm <span class="black"></span></h6>
            <h4>Offenes Atelier „Du bist unterwegs!“</h4>
            Eintritt frei
          </div>
          <div class="calendar-bodycopy"><p>
            Das Offene Atelier lädt zum Mitmachen ein. Um 14 und 15:30 Uhr finden
            Familienbegleitungen (60 Min.) zum Thema „Urlaub, Reisen und Erholung“ statt.
          </p></div>
          <a class="hidden" href="/haus-der-geschichte/veranstaltungen/offenes-atelier">Details</a>
        </div>
        """

        events = haus_der_geschichte.events_from_html(html)

        self.assertEqual(
            [(event["title"], event["time"]) for event in events],
            [
                ("Offenes Atelier „Du bist unterwegs!“", "12:30"),
                ("Familienbegleitung „Urlaub, Reisen und Erholung“", "14:00–15:00"),
                ("Familienbegleitung „Urlaub, Reisen und Erholung“", "15:30–16:30"),
            ],
        )
        self.assertEqual(events[1]["category_key"], "kids")
        self.assertEqual(len(report.deduplicate(events)), 3)
        self.assertTrue(all(event["score"] >= 0.4 for event in events))

    def test_haus_der_geschichte_preserves_registration_and_panel_availability(self):
        html = """
        <div class="panel bonn" data-date="20260802">
          <div class="calendar-events-time">11:00 Uhr</div>
          <div><h6>Gespräch</h6><h4>Zeitzeugengespräch im Museum</h4>
            Eintritt frei / Anmeldung erforderlich
            <span class="hinweis">Ausgebucht</span>
          </div>
          <div class="calendar-bodycopy"><p>Ein Gespräch mit Fragen aus dem Publikum.</p></div>
        </div>
        """
        [event] = haus_der_geschichte.events_from_html(html)
        self.assertEqual(event["status"], "scheduled")
        self.assertEqual(event["availability"], "SoldOut")
        self.assertEqual(event["price"], "kostenlos")
        self.assertIn("Anmeldung erforderlich.", event["description"])
        [available] = haus_der_geschichte.events_from_html(html.replace('<span class="hinweis">Ausgebucht</span>', ""))
        self.assertNotIn("availability", available)
        [drop_in] = haus_der_geschichte.events_from_html(html.replace("Anmeldung erforderlich", "Keine Anmeldung erforderlich"))
        self.assertFalse(drop_in["description"].endswith("\n\nAnmeldung erforderlich."))

    def test_haus_der_geschichte_keeps_calendar_when_guided_tour_page_fails(self):
        calendar = """
        <div class="panel bonn" data-date="20260802">
          <div class="calendar-events-time">12:30 Uhr</div>
          <h6>Museum <span class="black"></span></h6><h4>Offenes Atelier</h4>
          <div class="calendar-bodycopy"><p>Familienprogramm im Museum.</p></div>
        </div>
        """
        with patch("nrw_events.common.fetch_url", side_effect=[calendar, RuntimeError("guided tours unavailable")]), patch(
            "nrw_events.common.log_source_error"
        ) as log_error:
            events = haus_der_geschichte.fetch()

        self.assertEqual([event["title"] for event in events], ["Offenes Atelier"])
        log_error.assert_called_once()
        self.assertEqual(log_error.call_args.kwargs["source_id"], "haus-der-geschichte-begleitungen")

    def test_museum_koenig_calendar_cards_create_complete_occurrences(self):
        html = """
        <li class="p-card e-lib-event-calendar__list-item" data-publication-date="2026-08-02 11:00:00" data-search="Wir lesen vor;Lesung;Für Familien;Kostenlos">
          <div class="e-lib-event-calendar__icon-wrapper"><img alt="kostenfrei"></div>
          <p class="e-lib-event-calendar__date-location">Sonntag, 02.08.2026, 11:00 Uhr, Festsaal</p>
          <h2 class="e-lib-event-calendar__list-item-title"><a href="/de/veranstaltungen/wir-lesen-vor.html">Wir lesen vor</a></h2>
          <div class="e-lib-cards__tag-wrapper"><span class="e-lib-cards__tag">Lesung</span><span class="e-lib-cards__tag">Für Familien</span></div>
        </li>
        <li class="p-card e-lib-event-calendar__list-item" data-publication-date="2026-08-02 14:00:00" data-search="Öffentliche Familienführung;Führung;Für Familien;Kostenlos">
          <p class="e-lib-event-calendar__date-location">Sonntag, 02.08.2026, 14:00 Uhr, Foyer</p>
          <h2 class="e-lib-event-calendar__list-item-title"><a href="/de/veranstaltungen/familienfuehrung.html">Öffentliche Familienführung</a></h2>
          <span class="e-lib-cards__tag">Führung</span><span class="e-lib-cards__tag">Für Familien</span>
        </li>
        """

        events = museum_koenig.events_from_html(html)

        self.assertEqual([event["title"] for event in events], ["Wir lesen vor", "Öffentliche Familienführung"])
        self.assertEqual([event["time"] for event in events], ["11:00", "14:00"])
        self.assertTrue(all(event["venue"] == "Museum Koenig Bonn" for event in events))
        self.assertTrue(all(event["price"] == "" for event in events))
        self.assertTrue(all("Museumseintritt kann zusätzlich anfallen" in event["description"] for event in events))
        self.assertEqual(events[1]["category_key"], "exhibition")
        self.assertEqual(events[0]["link"], "https://bonn.leibniz-lib.de/de/veranstaltungen/wir-lesen-vor.html")
        self.assertTrue(all(event["score"] >= 0.4 for event in events))

    def test_museum_koenig_uses_the_detail_duration_for_each_listed_start(self):
        listing = "".join(f"""
        <li class="e-lib-event-calendar__list-item" data-publication-date="2026-08-08 {start}:00">
          <h2 class="e-lib-event-calendar__list-item-title"><a href="/de/veranstaltungen/nachts.html">Nachts im Museum</a></h2>
        </li>
        """ for start in ("18:30", "20:00"))
        detail = """
        <main>
        <li class="e-list__item e-list__item--keyword">
          <div class="e-list__item-keyword"><span><p>Dauer</p></span></div>
          <div class="e-list__item-text"><span><p>75 Minuten</p></span></div>
        </li>
        </main>
        """
        baseline = museum_koenig.events_from_html(listing)
        events = museum_koenig.events_from_html(listing, detail_fetcher=lambda _url: detail)

        self.assertEqual([event_id(event) for event in events], [event_id(event) for event in baseline])
        self.assertEqual([event["time"] for event in events], ["18:30–19:45", "20:00–21:15"])
        self.assertEqual(
            [event["end_at"] for event in events],
            ["2026-08-08T19:45+02:00", "2026-08-08T21:15+02:00"],
        )
        incomplete_detail = detail.replace("<p>75 Minuten</p>", "").replace("</main>", "<p>60 Minuten</p></main>")
        without_duration = museum_koenig.events_from_html(listing, detail_fetcher=lambda _url: incomplete_detail)
        self.assertTrue(all(not event["end_at"] for event in without_duration))

    def test_museum_koenig_does_not_mislabel_free_tour_plus_paid_entry(self):
        detail = """
        <main><p>Jeden Sonntag zeigen wir Lieblingsorte im Museum.</p>
        <dl><dt>Preis</dt><dd>Führung kostenlos zzgl. Eintritt in das Museum</dd></dl></main>
        """
        parsed = museum_koenig._detail_description(detail, {})

        self.assertIn("regulärer Museumseintritt ist erforderlich", parsed["description"])

    def test_museum_koenig_external_event_uses_detail_meeting_point(self):
        listing = """
        <li class="e-lib-event-calendar__list-item" data-publication-date="2026-08-08 11:00:00">
          <p class="e-lib-event-calendar__date-location">Samstag, 08.08.2026, 11:00 Uhr, Externe Veranstaltung</p>
          <h2 class="e-lib-event-calendar__list-item-title"><a href="/de/veranstaltungen/waldspaziergang.html">Waldspaziergang Kunst und Biologie</a></h2>
          <span class="e-lib-cards__tag">Exkursion</span>
        </li>
        """
        detail = """
        <main><p>Ein Waldspaziergang mit Kunst und Biologie.</p>
        <div class="e-list__item-keyword"><p>Treffpunkt</p></div>
        <div class="e-list__item-text"><span><p>Zugang zum Klufterbachtal in Bonn-Friesdorf</p></span></div>
        <p>Kostenlos für AKG-Mitglieder, Nichtmitglieder: 10 Euro</p></main>
        """

        events = museum_koenig.events_from_html(listing, detail_fetcher=lambda _url: detail)

        self.assertEqual(events[0]["venue"], "Zugang zum Klufterbachtal in Bonn-Friesdorf")
        self.assertEqual(events[0]["price"], "")
        self.assertIn("Nichtmitglieder: 10 Euro", events[0]["description"])

    def test_deutsches_museum_ajax_cards_preserve_end_time_and_description(self):
        html = """
        <article class="events-teaser__content">
          <a href="/bonn/programm/veranstaltung/mitgliederfuehrung-besuch-im-teilchenzoo"></a>
          <li class="events-teaser__content-label"><span>Mitgliederführung</span></li>
          <h3 class="events-teaser__content-title"><a href="/bonn/programm/veranstaltung/mitgliederfuehrung-besuch-im-teilchenzoo"><span>Mitgliederführung: Besuch im Teilchenzoo</span></a></h3>
          <p>Exklusiver KI:ckstart im Erlebnisraum „Elementares“.</p>
          <i class="icon-pin"></i><p>Deutsches Museum Bonn</p>
          <i class="icon-clock"></i><time datetime="2026-08-22 13:00">22. August 2026, 13:00 bis 14:00 Uhr</time>
        </article>
        """

        events = deutsches_museum_bonn.events_from_html(html)

        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["time"], "13:00–14:00")
        self.assertEqual(events[0]["start_at"], "2026-08-22T13:00+02:00")
        self.assertEqual(events[0]["end_at"], "2026-08-22T14:00+02:00")
        self.assertEqual(events[0]["venue"], "Deutsches Museum Bonn")
        self.assertIn("Exklusiver KI:ckstart", events[0]["description"])
        self.assertGreaterEqual(events[0]["score"], 0.4)

    def test_deutsches_museum_detail_uses_body_copy_and_cost_facts(self):
        detail = """
        <div data-teaser-text-target><p>Kurzer Teaser.</p></div>
        <section><h2>Kosten</h2><li>Der Eintritt ist frei.</li>
        <span>Nur nach Anmeldung für Mitglieder des Deutschen Museums.</span></section>
        <div class="event-detail-text"><p>Die Führung erklärt anschaulich den Einsatz von KI in der Teilchenphysik.</p></div>
        """

        parsed = deutsches_museum_bonn._detail_description(detail, {})

        self.assertIn("Einsatz von KI", parsed["description"])
        self.assertIn("Eintritt frei", parsed["description"])
        self.assertIn("Nur nach Anmeldung", parsed["description"])
        self.assertNotIn("Kurzer Teaser", parsed["description"])

    def test_deutsches_museum_preserves_admission_included_semantics(self):
        detail = """
        <div class="event-detail-text"><p>Programmierwerkstatt für Kinder.</p></div>
        <section><h2>Kosten</h2><li>Die Teilnahme ist im Museumseintritt enthalten.</li></section>
        """

        parsed = deutsches_museum_bonn._detail_description(detail, {})

        self.assertIn("Teilnahme im Museumseintritt enthalten", parsed["description"])
        self.assertNotIn("Eintritt frei", parsed["description"])

    def test_deutsches_museum_fetch_discovers_current_ajax_endpoint(self):
        page = '<div data-ajaxUri="/bonn/programm/ems/indices.html?x=1&amp;y=2" data-ajax-indices></div>'
        cards = """
        <article class="events-teaser__content">
          <h3 class="events-teaser__content-title"><a href="/bonn/programm/veranstaltung/test"><span>Testführung</span></a></h3>
          <p>Eine öffentliche Führung.</p><time datetime="2026-08-22 13:00">13:00 bis 14:00 Uhr</time>
        </article>
        """
        with patch("nrw_events.common.fetch_url", side_effect=[page, cards]) as fetch:
            events = deutsches_museum_bonn.fetch()

        self.assertEqual(len(events), 1)
        self.assertEqual(fetch.call_args_list[1].args[0], "https://www.deutsches-museum.de/bonn/programm/ems/indices.html?x=1&y=2")

    def test_deutsches_museum_only_accepts_complete_empty_program(self):
        page = '<div data-ajaxUri="/bonn/programm/ems/indices.html?x=1" data-ajax-indices></div>'
        cards = """
        <div class="events-teaser__wrapper grid" data-ajax-indices>
            <div class="events-teaser__contents">
                <p class="text-center">
                    Keine Veranstaltungen verfügbar.
                </p>
            </div>
        </div>
        """
        name = "Deutsches Museum Bonn"
        with patch("nrw_events.common.fetch_url", side_effect=[page, cards]):
            result, events = _run_source(name, SOURCES[name])
        self.assertEqual(result.status, SourceStatus.HEALTHY_EMPTY)
        self.assertEqual(events, [])
        self.assertFalse(result.endpoints[deutsches_museum_bonn._ajax_url(page)]["parser_empty"])

        with patch("nrw_events.common.fetch_url", side_effect=[page, cards.split("</div>")[0]]):
            result, _ = _run_source(name, SOURCES[name])
        self.assertEqual(result.warnings[0]["error"], "Deutsches Museum Bonn program cards not found")

    def test_deutsches_museum_fetch_reports_structural_parser_drift(self):
        page = '<div data-ajaxUri="/bonn/programm/ems/indices.html?x=1" data-ajax-indices></div>'
        cards = '<article class="events-teaser__content"><h3>Redesigned card</h3></article>'
        with patch("nrw_events.common.fetch_url", side_effect=[page, cards]), patch(
            "nrw_events.common.log_source_error"
        ) as log_error:
            events = deutsches_museum_bonn.fetch()

        self.assertEqual(events, [])
        log_error.assert_called_once()
        self.assertEqual(log_error.call_args.kwargs["source_id"], "deutsches-museum-bonn")

    def test_new_primary_sources_are_registered(self):
        self.assertIn("Museum Koenig Bonn", SOURCES)
        self.assertIn("Deutsches Museum Bonn", SOURCES)
        self.assertIn("Haus der Geschichte Begleitungen", SOURCES)
        self.assertIs(SOURCES["Kunstmuseum Bonn"], kunstmuseum_bonn.fetch)

    def test_kunstmuseum_tour_names_itself_but_keeps_its_url(self):
        listing = """
        <a href="https://www.kunstmuseum-bonn.de/de/besuch/kalender/kraftfelder-14/">
          <figure><figcaption class="teaser-caption">
            <p class="teaser-date">So. 23.08.2026, 11:00 Uhr</p>
            <h4 class="teaser-title">Kraftfelder</h4>
            <p class="teaser-meta">Ehrenamtliche Arbeitskreisführung</p>
          </figcaption></figure>
        </a>
        """
        [tour] = kunstmuseum_bonn.events_from_html(listing)
        [workshop] = kunstmuseum_bonn.events_from_html(listing.replace("Ehrenamtliche Arbeitskreisführung", "Workshop"))

        self.assertEqual(tour["title"], "Führung: Kraftfelder")
        self.assertEqual(event_id(tour), event_id(workshop))
        self.assertEqual(workshop["title"], "Kraftfelder")

    def test_kunstmuseum_starred_cancellation_keeps_occurrence_identity(self):
        listing = """
        <a href="https://www.kunstmuseum-bonn.de/de/besuch/kalender/fortbildung-farben-im-kopf-3/">
          <p class="teaser-date">Sa. 22.08.2026, 10:00 Uhr</p>
          <h4 class="teaser-title">FORTBILDUNG FARBEN IM KOPF</h4>
        </a>
        """
        [scheduled] = kunstmuseum_bonn.events_from_html(listing)
        [cancelled] = kunstmuseum_bonn.events_from_html(listing.replace("FORTBILDUNG", "*** ENTFÄLLT *** FORTBILDUNG"))

        self.assertEqual(cancelled["status"], "cancelled")
        self.assertEqual(event_id(cancelled), event_id(scheduled))
        [published] = report.deduplicate([cancelled], cancellations=[cancelled])
        self.assertEqual(published["status"], "cancelled")
        self.assertEqual(event_id(published), event_id(scheduled))
        self.assertFalse(common.has_cancelled_status("*** AUSGEBUCHT *** MAL-ATELIER", ""))

    def test_kunstmuseum_lecture_group_starts_and_single_session_duration(self):
        grouped_url = "https://www.kunstmuseum-bonn.de/de/besuch/kalender/philosophie-und-kunst-11/"
        lecture_url = "https://www.kunstmuseum-bonn.de/de/besuch/kalender/philosophie-und-kunst-12/"
        listings = f"""
        <a href="{grouped_url}">
          <p class="teaser-date">Fr. 21.08.2026, 15:30 Uhr</p>
          <h4 class="teaser-title">Philosophie und Kunst</h4>
          <p class="teaser-meta">Vorlesung</p>
        </a>
        <a href="{lecture_url}">
          <p class="teaser-date">Fr. 28.08.2026, 16:15 Uhr</p>
          <h4 class="teaser-title">Philosophie und Kunst</h4>
          <p class="teaser-meta">Vorlesung</p>
        </a>
        """
        facts = "<h5>Kosten</h5><p>Kostenlos</p><h5>Dauer</h5><p>1,5 Stunden</p>"
        details = {
            grouped_url: """
            <div class="post-body">
              <p>Führung durch die Ausstellung in zwei Gruppen.<br />
              Gruppe 1: 15:30 Uhr<br />Gruppe 2: 16:30 Uhr</p>
            </div>
            """ + facts,
            lecture_url: "<div class=\"post-body\"><p>Freiheit neu denken.</p></div>" + facts,
        }

        events = report.deduplicate(kunstmuseum_bonn.events_from_html(listings, details.__getitem__))

        self.assertEqual(
            [(event["start_at"], event["end_at"]) for event in events],
            [
                ("2026-08-21T15:30+02:00", ""),
                ("2026-08-21T16:30+02:00", ""),
                ("2026-08-28T16:15+02:00", "2026-08-28T17:45+02:00"),
            ],
        )
        self.assertTrue(all(event["price"] == "Kostenlos" for event in events))

    def test_kunstmuseum_workshops_use_detail_format_duration_and_remote_venue(self):
        listing = """
        <a href="https://www.kunstmuseum-bonn.de/de/besuch/kalender/heimspiel-42/">
          <p class="teaser-date">Do. 27.08.2026, 17:30 Uhr</p>
          <h4 class="teaser-title">HEIMSPIEL</h4>
          <p class="teaser-meta">Online-Workshop</p>
        </a>
        <a href="https://www.kunstmuseum-bonn.de/de/besuch/kalender/akt-zeichnen-im-kunstmuseum-23/">
          <p class="teaser-date">Sa. 29.08.2026, 15:00 Uhr</p>
          <h4 class="teaser-title">AKT-ZEICHNEN IM KUNSTMUSEUM</h4>
        </a>
        """
        [museum_venue, _] = kunstmuseum_bonn.events_from_html(listing.replace("Online-Workshop", "Workshop"))
        online_facts = """
        <div class="post-body"><p>Wir gestalten Weihnachtskarten und treffen uns über Zoom.</p></div>
        <h5>Format</h5><p>Online-Workshop</p><h5>Dauer</h5><p>1,5 Stunden</p>
        <h5>Anmeldung erforderlich</h5><p>Ja</p><h5>Kosten</h5><p>jeweils 10 Euro</p>
        """
        studio_facts = "<h5>Format</h5><p>Workshop</p><h5>Dauer</h5><p>150 Minuten</p>"

        [online, studio] = kunstmuseum_bonn.events_from_html(
            listing, lambda url: online_facts if "heimspiel" in url else studio_facts,
        )

        self.assertEqual(online["venue"], "Online")
        self.assertFalse(online["venue_id"])
        self.assertEqual(event_id(online), event_id(museum_venue))
        self.assertEqual(online["end_at"], "2026-08-27T19:00+02:00")
        self.assertIn("nach der Anmeldung", online["description"])
        self.assertEqual(online["price"], "jeweils 10 Euro")
        self.assertEqual(studio["venue"], "Kunstmuseum Bonn")
        self.assertEqual(studio["end_at"], "2026-08-29T17:30+02:00")
        self.assertEqual([online["category_key"], studio["category_key"]], ["workshop", "workshop"])

    def test_kunstmuseum_record_deduplicates_bonn_calendar_copy(self):
        listing = """
        <a href="https://www.kunstmuseum-bonn.de/de/besuch/kalender/atelier-am-sonntag-144/">
          <figure><figcaption class="teaser-caption">
            <p class="teaser-date">So. 23.08.2026, 11:15 Uhr</p>
            <h4 class="teaser-title">Atelier am Sonntag</h4>
            <p class="teaser-meta">Workshop</p>
          </figcaption></figure>
        </a>
        """
        [direct] = kunstmuseum_bonn.events_from_html(listing)
        municipal = common.make_event(
            "Atelier am Sonntag",
            datetime(2026, 8, 23, 11, 15),
            None,
            "Kunstmuseum Bonn",
            "Bonn",
            "Workshop im Kunstmuseum Bonn.",
            "https://www.bonn.de/veranstaltungskalender/atelier-am-sonntag.php",
            "Bonn.de Events",
            "Workshop",
            0.95,
            "11:15",
            all_day=False,
        )

        events = report.deduplicate([municipal, direct])

        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["source"], "Kunstmuseum Bonn")
        self.assertEqual(events[0]["source_id"], "kunstmuseum-bonn")
        self.assertTrue(events[0]["link"].startswith("https://www.kunstmuseum-bonn.de/"))

    def test_bonn_copy_promotes_kunstmuseum_exhibition_primary_source(self):
        municipal_url = (
            "https://www.bonn.de/veranstaltungskalender/veranstaltungen/"
            "hauptkalender/kunstmuseum/kunstmuseum-i-feel-you.php"
        )
        primary_url = "https://www.kunstmuseum-bonn.de/de/ausstellungen/ifeelyou/"
        context = bonn._parse_detail_context(
            f'<a href="{primary_url}" target="_blank">Kunstmuseum Bonn</a>'
        )
        event = {"link": municipal_url, "source_links": []}

        promoted = bonn._apply_detail_source_link(event, context)

        self.assertEqual(promoted["link"], primary_url)
        self.assertEqual(promoted["link_kind"], "detail")
        self.assertEqual(promoted["source_links"], [municipal_url, primary_url])

    def test_primary_museum_record_deduplicates_bonn_calendar_copy(self):
        direct = common.make_event(
            "Öffentliche Familienführung",
            datetime(2026, 8, 2, 14),
            None,
            "Museum Koenig Bonn",
            "Bonn",
            "Führung für Familien. Kostenlos.",
            "https://bonn.leibniz-lib.de/de/veranstaltungen/familienfuehrung.html",
            "Museum Koenig Bonn",
            "Führung Museum",
            1.0,
            "14:00",
            all_day=False,
        )
        municipal = common.make_event(
            "Öffentliche Familienführung",
            datetime(2026, 8, 2, 14),
            None,
            "Museum Koenig Bonn",
            "Bonn",
            "Führung.",
            "https://www.bonn.de/veranstaltungskalender/familienfuehrung.php",
            "Bonn.de Events",
            "Führung",
            0.95,
            "14:00",
            all_day=False,
        )

        events = report.deduplicate([municipal, direct])

        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["source"], "Museum Koenig Bonn")
        self.assertTrue(events[0]["link"].startswith("https://bonn.leibniz-lib.de/"))

    def test_bonn_fallback_never_replaces_primary_source_content(self):
        direct = common.make_event(
            "Öffentliche Familienführung",
            datetime(2026, 8, 2, 14),
            None,
            "Museum Koenig Bonn",
            "Bonn",
            "Kurzer Primärtext des Museums.",
            "https://bonn.leibniz-lib.de/de/veranstaltungen/familienfuehrung.html",
            "Museum Koenig Bonn",
            "Führung Museum",
            1.0,
            "14:00",
            all_day=False,
        )
        municipal = common.make_event(
            "Öffentliche Familienführung",
            datetime(2026, 8, 2, 14),
            None,
            "Museum Koenig Bonn",
            "Bonn",
            "Sehr viel längerer Bonn-Kalendertext, der nicht übernommen werden darf.",
            "https://www.bonn.de/veranstaltungskalender/familienfuehrung.php",
            "Bonn.de Events",
            "Führung",
            0.95,
            "14:00",
            all_day=False,
        )
        direct["source_id"] = "museum-koenig-bonn"
        municipal["source_id"] = "bonn-de-events"
        municipal["ai_summary"] = "Aus Bonn-Material erzeugte Zusammenfassung."

        [event] = report.deduplicate([municipal, direct])

        self.assertEqual(event["source_id"], "museum-koenig-bonn")
        self.assertEqual(event["description"], "Kurzer Primärtext des Museums.")
        self.assertEqual(event["description_source"], "scraped")
        self.assertEqual(event.get("ai_summary", ""), "")

    def test_dedup_does_not_turn_free_tour_plus_paid_entry_into_free_admission(self):
        direct = common.make_event(
            "Öffentliche Familienführung",
            datetime(2026, 8, 2, 14), None, "Museum Koenig Bonn", "Bonn",
            "Teilnahme an der Führung ohne Aufpreis; Museumseintritt fällt zusätzlich an.",
            "https://bonn.leibniz-lib.de/de/veranstaltungen/familienfuehrung.html",
            "Museum Koenig Bonn", "Führung Museum", 1.0, "14:00", all_day=False,
        )
        municipal = common.make_event(
            "Öffentliche Familienführung",
            datetime(2026, 8, 2, 14), None, "Museum Koenig Bonn", "Bonn",
            "Kostenlose Führung für Familien.",
            "https://www.bonn.de/veranstaltungskalender/familienfuehrung.php",
            "Bonn.de Events", "Führung", 0.95, "14:00", all_day=False,
        )

        event = report.deduplicate([municipal, direct])[0]

        self.assertEqual(event["source"], "Museum Koenig Bonn")
        self.assertEqual(event["price"], "")
        self.assertIn("Museumseintritt fällt zusätzlich an", event["description"])

    def test_dedup_uses_shared_paid_museum_predicates(self):
        phrases = (
            "Der Museumseintritt ist zu bezahlen.",
            "Der Museumseintritt muss entrichtet werden.",
            "Der reguläre Museumseintritt wird erhoben.",
            "Zuzüglich Museumseintritt.",
        )
        for phrase in phrases:
            with self.subTest(phrase=phrase):
                self.assertTrue(report._has_separate_admission_charge({
                    "description": f"Die Führung ist kostenlos. {phrase}",
                    "price": "kostenlos",
                }))


if __name__ == "__main__":
    unittest.main()
