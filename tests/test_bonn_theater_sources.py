import json
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from nrw_events import common, config, report
from nrw_events.exhibition_runs import merge_exhibition_opening_days
from nrw_events.health import SourceResult
from nrw_events.retention_policy import _publication_filter_reason
from nrw_events.run_state import set_source_context
from nrw_events.sources import (
    junges_theater_bonn,
    kleines_theater,
    theater_bonn,
    theater_im_ballsaal,
    theater_marabu,
    tik_bonn,
)
from nrw_events.validation import canonicalize_event

from tests.helpers import patch_window


class BonnTheaterSourceTests(unittest.TestCase):
    def test_theater_bonn_fetches_calendar_through_window_end(self):
        patch_window(self, datetime(2026, 11, 23), datetime(2026, 12, 2))
        pages = json.loads((Path(__file__).parent / "fixtures/theater-bonn-calendar-20261123.json").read_text())
        with patch.object(common, "fetch_json", side_effect=pages) as fetch, patch.object(
            common, "fetch_detail_url", return_value="",
        ) as detail:
            events = theater_bonn.fetch()
        detail_urls = [call.args[0] for call in detail.call_args_list]
        # Three Zauberer von Oz occurrences share one production page.
        self.assertEqual(detail_urls.count("https://www.theater-bonn.de/de_DE/programm/der-zauberer-von-oz.1400002"), 1)
        self.assertFalse([url for url in detail_urls if "?" in url])
        self.assertEqual(fetch.call_count, 2)
        self.assertIn("date_from=2026-11-23", fetch.call_args_list[0].args[0])
        self.assertIn("&p=2", fetch.call_args_list[1].args[0])
        by_title = {event["title"]: event for event in events}
        self.assertEqual(by_title["Vierteltöne - Musik für alle"]["date"], "2026-11-24")
        self.assertEqual(by_title["Vierteltöne - Musik für alle"]["time"], "16:30")
        self.assertEqual(by_title["1984"]["availability"], "SoldOut")
        self.assertEqual(by_title["Nabucco"]["details"]["performance"], "final")
        self.assertIn("?event_date=", by_title["Der Zauberer von Oz"]["link"])  # event links stay per occurrence
        self.assertEqual(by_title["Die Leiden des jungen Werther"]["date"], "2026-12-02")
        self.assertNotIn("Istanbul", by_title)
        self.assertNotIn("Dear Evan Hansen", by_title)

        pages[1]["Pager"]["NbResults"] -= 1
        with patch.object(common, "fetch_json", side_effect=pages), patch.object(
            common, "log_source_error",
        ) as log, patch.object(common, "fetch_detail_url") as detail:
            self.assertEqual(theater_bonn.fetch(), [])
        detail.assert_not_called()
        log.assert_called_once()

    def setUp(self):
        patch_window(self, datetime(2026, 7, 19), datetime(2026, 12, 31))

    def assert_canonical(self, event, source_id):
        canonical = canonicalize_event(event)
        self.assertEqual(canonical.city, "Bonn")
        self.assertEqual(canonical.source_id, source_id)
        self.assertTrue(canonical.title)
        self.assertTrue(canonical.start_date)
        self.assertTrue(canonical.venue)
        self.assertTrue(canonical.description)
        self.assertTrue(canonical.link.startswith("https://"))

    def test_kleines_theater_fetches_each_month_and_deduplicates_overlap(self):
        sample = common.make_event(
            "Der Tatortreiniger", datetime(2026, 9, 4, 19, 30), None,
            "Kleines Theater", "Bonn", "Eine Theaterkomödie.",
            "https://kleinestheater.eu/event/der-tatortreiniger/",
            "Kleines Theater Bad Godesberg", "theater bühne", source_id="kleines-theater",
        )
        with patch.object(common, "fetch_ical", return_value=[sample]) as fetch_ical:
            events = kleines_theater.fetch()
        self.assertEqual(len(events), 1)
        self.assertEqual(fetch_ical.call_count, 6)
        self.assertIn("tribe-bar-date=2026-07-01", fetch_ical.call_args_list[0].args[0])
        self.assertIn("tribe-bar-date=2026-12-01", fetch_ical.call_args_list[-1].args[0])
        self.assertTrue(all(
            call.kwargs["source_id"] == "kleines-theater"
            for call in fetch_ical.call_args_list
        ))
        self.assert_canonical(events[0], "kleines-theater")

    def test_kleines_theater_keeps_plays_out_of_outdoor_sports_and_concert(self):
        events = kleines_theater._correct_stage_formats([
            {
                "title": "MARILYN & ICH – Komödie",
                "description": "Open-Air-Aufführung im Garten.",
                "category": "theater bühne",
                "category_key": "outdoor",
            },
            {
                "title": "MACBETH – William Shakespeare",
                "description": "Ein erbitterter Kampf um die Krone.",
                "category": "theater bühne",
                "category_key": "sports",
            },
            {
                "title": "2:22 Uhr – eine Geistergeschichte",
                "description": "Mystery Thriller auf der Bühne.",
                "category": "theater bühne",
                "category_key": "concert",
            },
            {
                "title": "MUSIK unter der ZEDER – The Rhythm Section Band",
                "description": "Live im Kleinen Theater.",
                "category": "theater bühne",
                "category_key": "stage",
            },
        ])

        self.assertEqual(
            [event["category_key"] for event in events],
            ["stage", "stage", "stage", "concert"],
        )

    def test_theater_bonn_uses_programme_url_and_detail_copy_when_api_copy_is_blank(self):
        payload = [{
            "id": 42,
            "url": "/de/programm/die-zauberfloete/42",
            "title": "Die Zauberflöte",
            "date_full": "04.09.2026",
            "date_time": "19:30 Uhr",
            "description": "",
            "status": "",
            "categories": [{"name": "Oper"}],
            "tags": [{"name": "Oper"}, {"name": "Opernhaus"}],
            "genre_names": ["Oper"],
            "ticket": {"url": "https://tickets.theater-bonn.de/42", "ticket_info": "Tickets verfügbar"},
        }, {
            "id": 43, "title": "Abgesagt", "date_full": "05.09.2026",
            "date_time": "20:00 Uhr", "status": "abgesagt",
        }]
        fetched = []

        def detail_fetcher(url):
            fetched.append(url)
            return """
                <div class="readmore-text">
                  <p>Eine Oper über die Prüfungen von Tamino und Pamina.</p>
                  <p>Mozarts Musiktheater in deutscher Sprache.</p>
                </div>
            """

        events = theater_bonn.events_from_payload(payload, detail_fetcher=detail_fetcher)
        self.assertEqual(len(events), 1)
        # The registry folds the new calendar's "Opernhaus" into bonn.de's "Oper Bonn".
        self.assertEqual(events[0]["venue"], "Oper Bonn")
        self.assertEqual(events[0]["time"], "19:30")
        self.assertEqual(events[0]["category_key"], "stage")
        self.assertEqual(events[0]["link"], "https://www.theater-bonn.de/de/programm/die-zauberfloete/42")
        self.assertEqual(fetched, [events[0]["link"]])
        self.assertIn("Prüfungen von Tamino und Pamina", events[0]["description"])
        self.assertNotIn("im Theater auf der Bühne", events[0]["description"])
        self.assertEqual(events[0]["description_source"], "scraped")
        self.assert_canonical(events[0], "theater-bonn")

    def test_theater_bonn_missing_programme_url_uses_ticket_without_detail_fetch(self):
        payload = [{
            "id": 44,
            "url": "",
            "title": "Gastspiel",
            "date_full": "06.09.2026",
            "date_time": "20:00 Uhr",
            "description": "",
            "status": "",
            "categories": [{"name": "Schauspiel"}],
            "tags": [{"name": "Schauspiel"}, {"name": "Opernhaus"}],
            "ticket": {"url": "https://tickets.theater-bonn.de/44"},
        }]
        fetched = []

        events = theater_bonn.events_from_payload(
            payload, detail_fetcher=lambda url: fetched.append(url) or "",
        )

        self.assertEqual(fetched, [])
        self.assertEqual(events[0]["link"], "https://tickets.theater-bonn.de/44")
        self.assertEqual(events[0]["description_source"], "generated")

    def test_theater_bonn_detail_fetches_stop_when_batch_budget_is_exhausted(self):
        payload = [{
            "id": 45,
            "url": "/de/programm/eins/45",
            "title": "Eins",
            "date_full": "07.09.2026",
            "date_time": "20:00 Uhr",
            "description": "",
            "status": "",
        }]
        fetched = []

        with patch.dict("os.environ", {"NRW_EVENTS_DETAIL_BATCH_TIMEOUT_SECONDS": "0"}):
            events = theater_bonn.events_from_payload(
                payload, detail_fetcher=lambda url: fetched.append(url) or "",
            )

        self.assertEqual(fetched, [])
        self.assertEqual(events[0]["description_source"], "generated")

    def test_junges_theater_parses_regular_and_kulturgarten_rows(self):
        html = """
        <div class="event-list-rowflex"><div class="cal-date">05.09.2026</div>
          <div class="event-flex-item one">
            <div class="cal-list-item clearfix">
              <div class="event-title"><a href="stuecke/das-neinhorn/">Das NEINhorn</a></div>
              <div class="tickets pull-left"><div>15:00 Uhr</div></div><div class="tickets pull-right"></div>
            </div>
            <div class="cal-list-item clearfix">
              <div class="event-title"><a href="stuecke/das-neinhorn/">Das NEINhorn</a></div>
              <div class="tickets pull-left"><div>17:00 Uhr</div></div><div class="tickets pull-right"></div>
            </div>
          </div>
          <div class="event-flex-item two">
            <div class="cal-list-item clearfix">
              <div class="event-title"><a href="stuecke/pettersson/">JTB im Kulturgarten am PostTower</a></div>
              <div class="tickets pull-left"><div>18:00 Uhr</div>PETTERSSON UND FINDUS</div>
              <div class="tickets pull-right"><a class="ticket-button" href="https://tickets.example/pettersson">Tickets</a></div>
            </div>
          </div>
          <div class="event-flex-item three"></div>
        </div>
        """
        events = junges_theater_bonn.events_from_html(
            html, lambda _url: "Eine fantasievolle Familienaufführung auf der Bühne."
        )
        self.assertEqual(
            [event["title"] for event in events],
            ["Das NEINhorn", "Das NEINhorn", "Pettersson und Findus"],
        )
        self.assertEqual([event["time"] for event in events[:2]], ["15:00", "17:00"])
        self.assertEqual(events[2]["venue"], "JTB im Kulturgarten am PostTower")
        self.assertEqual(events[2]["time"], "18:00")
        self.assertEqual(events[2]["link"], "https://tickets.example/pettersson")
        self.assertNotIn("fantasievolle Familienaufführung", events[2]["description"])
        self.assert_canonical(events[0], "junges-theater-bonn")

    def test_theater_bonn_reads_ticket_status_premiere_video_and_labelled_header_facts(self):
        payload = [{
            "id": 46,
            "url": "/de/programm/tosca/46",
            "title": "Tosca",
            "date_full": "08.09.2026",
            "date_time": "19:30 Uhr",
            "description": "Puccinis Oper über Liebe und Macht in Rom.",
            "status": "premiere",
            "video_url": "https://vimeo.com/123",
            "categories": [{"name": "Oper"}],
            "tags": [{"name": "Oper"}, {"name": "Opernhaus"}],
            "ticket": {"status": "sold-out"},
        }, {
            "id": 47,
            "url": "/de/programm/werther/47",
            "title": "Werther",
            "date_full": "09.09.2026",
            "date_time": "19:30 Uhr",
            "description": "Goethes Briefroman als Schauspiel.",
            "status": "zum-letzten-mal",
            "categories": [{"name": "Schauspiel"}],
            "tags": [{"name": "Schauspiel"}, {"name": "Kammerspiele"}],
            "ticket": {"status": "restkarten"},
        }]
        pages = {
            "https://www.theater-bonn.de/de/programm/tosca/46": """
                <header><span class="subtitle"><p>Giacomo Puccini</p>
                <p>&ndash;In italienischer Sprache mit &Uuml;bertiteln in Deutsch und Englisch&ndash;</p>
                <p><strong>Musikalische Leitung</strong>: <a href="/x">Dirk Kaftan</a> | <strong>Regie</strong>: Silvia Gatto</p>
                Altersempfehlung ab 12 Jahren | 2 Stunden, 20 Minuten inkl. einer Pause</span></header>
                <div class="readmore-text"><p>Langtext.</p></div>
            """,
            "https://www.theater-bonn.de/de/programm/werther/47": """
                <header><span class="subtitle"><p>nach Goethe</p>
                <p><strong>Deutschlandpremiere&nbsp;</strong>| 9 Tänzer</p>
                10+ <span class="pipe"></span> ca. 2 Stunden</span></header>
            """,
        }

        tosca, werther = theater_bonn.events_from_payload(payload, detail_fetcher=pages.__getitem__)

        self.assertEqual(tosca["availability"], "SoldOut")
        self.assertEqual(tosca["details"], {
            "language": "In italienischer Sprache mit Übertiteln in Deutsch und Englisch",
            "performers": ["Musikalische Leitung: Dirk Kaftan", "Regie: Silvia Gatto"],
            "age": "ab 12 Jahren",
            "performance": "premiere",
            "video_url": "https://vimeo.com/123",
        })
        self.assertEqual(werther["availability"], "LimitedAvailability")
        self.assertEqual(werther["details"], {"age": "ab 10 Jahren", "performance": "final"})
        canonical = canonicalize_event(tosca)
        self.assertEqual(canonical.details["performance"], "premiere")
        self.assertEqual(canonical.availability, "SoldOut")

    def test_junges_theater_keeps_cancellations_and_access_on_their_own_slots(self):
        patch_window(self, datetime(2026, 12, 30), datetime(2027, 1, 26))
        result = SourceResult("Junges Theater Bonn")
        set_source_context(result)
        self.addCleanup(set_source_context, None)

        def row(day, clock, status="", note="", title="Der kleine Prinz"):
            return f"""
            <div class="event-list-rowflex"><div class="cal-date">{day}.01.2027</div>
              <div class="event-flex-item one"></div>
              <div class="event-flex-item two"><div class="cal-list-item clearfix">
                <div class="event-title"><a href="stuecke/{title.split()[0]}/">{title}</a></div>
                <div class="tickets pull-left"><div class="time">{clock} Uhr</div>{note}</div>
                <div class="tickets pull-right">{status}</div>
              </div></div>
            </div>"""

        html = (
            row("07", "10:00", "fällt aus") + row("08", "10:00", "fällt aus") + row("09", "15:00")
            + row("15", "10:00", title="Percy Jackson")
            + row("15", "18:30", note="mit Live-Übersetzung in die Deutsche Gebärdensprache", title="Percy Jackson")
            + row("16", "15:00", note="mit Live Audiodeskription", title="Wunschpunsch")
            + row("17", "15:00", "ausverkauft", title="Wunschpunsch")
        )
        events = junges_theater_bonn.events_from_html(html, lambda _: "")
        self.assertEqual([(e["date"], e["time"]) for e in result.cancelled_events],
                         [("2027-01-07", "10:00"), ("2027-01-08", "10:00")])
        active = [canonicalize_event(e) for e in events if e["status"] == "scheduled"]
        self.assertEqual([(e.start_date, e.time) for e in active if e.title == "Der kleine Prinz"],
                         [("2027-01-09", "15:00")])
        # Retain an older schedule with another show on the cancelled day.
        old = junges_theater_bonn.events_from_html(
            row("06", "15:00") + row("07", "10:00") + row("07", "15:00") + row("08", "10:00"), lambda _: "",
        )
        previous = [canonicalize_event(e) for e in old]
        [retained] = merge_exhibition_opening_days(previous, {})
        [updated] = merge_exhibition_opening_days([retained, previous[0], active[0], *result.cancelled_events], {})
        self.assertEqual([(s["date"], s["start_at"][11:16]) for s in updated.daily_schedule],
                         [("2027-01-06", "15:00"), ("2027-01-07", "15:00"), ("2027-01-09", "15:00")])
        runs = {e.title: e for e in merge_exhibition_opening_days(active, {})}
        self.assertEqual([s.get("time_note") for s in runs["Percy Jackson"].daily_schedule],
                         [None, "Live-Übersetzung in Deutsche Gebärdensprache"])
        slots = runs["Wunschpunsch"].daily_schedule
        self.assertEqual([s.get("time_note") for s in slots], ["Live-Audiodeskription", None])
        self.assertEqual(slots[1]["availability"], "SoldOut")

    def test_junges_theater_reads_sold_out_status_and_age_recommendation(self):
        html = """
        <div class="event-list-rowflex"><div class="cal-date">05.09.2026</div>
          <div class="event-flex-item one">
            <div class="cal-list-item clearfix">
              <div class="event-title"><a href="stuecke/percy/">Percy Jackson</a></div>
              <div class="tickets pull-left"><div>11:00 Uhr</div></div><div class="tickets pull-right"> ausverkauft </div>
            </div>
          </div>
          <div class="event-flex-item two"></div><div class="event-flex-item three"></div>
        </div>
        """
        page = """
            <meta name="description" content="Ein Musical über einen Halbgott auf der Bühne.">
            <p>Altersempfehlung: <a href="stuecke/unsere-altersempfehlungen/">ab 10 Jahren</a></p>
        """
        [event] = junges_theater_bonn.events_from_html(html, lambda _url: page)
        self.assertEqual(event["availability"], "SoldOut")
        self.assertEqual(event["details"], {"age": "ab 10 Jahren"})
        self.assertIn("Halbgott", event["description"])
        self.assertEqual(_publication_filter_reason(canonicalize_event(event), config.RuntimeConfig()), "")

        # A children's play is a public performance: it clears the floor like any other play.
        family_page = page.replace("Ein Musical über einen Halbgott auf der Bühne.", "Ein Musical für Kinder.")
        [family_event] = junges_theater_bonn.events_from_html(html, lambda _url: family_page)
        self.assertEqual(_publication_filter_reason(canonicalize_event(family_event), config.RuntimeConfig()), "")

    def test_marabu_keeps_bonn_performances_and_filters_touring_dates(self):
        html = """
        <li class="spieltermin-item">
          <div class="spieltermin-datum">FR<span>04</span>SEP</div>
          <div class="spieltermin-meta"><span class="strike">19:00 Uhr</span><span class="soldout">Ausverkauft!</span></div>
          <div class="spieltermin-title"><a href="https://www.theater-marabu.de/radio-350/">Radio 350</a></div>
          <div class="spieltermin-submeta">Altersempfehlung ab 14 Jahre | Bonn, Theater Marabu</div>
          <a class="getTicket" data-vorstellung="Radio 350 | 04.09.2026 | 19:00 Uhr"></a>
        </li>
        <li class="spieltermin-item">
          <div class="spieltermin-datum">SA<span>05</span>SEP</div>
          <div class="spieltermin-title"><a href="/tour/">Gastspiel</a></div>
          <div class="spieltermin-submeta">Berlin, Theater an der Parkaue</div>
        </li>
        """
        events = theater_marabu.events_from_html(
            html, lambda _url: "Ein dokumentarisches Theaterstück über Jugend und Radio."
        )
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["title"], "Radio 350")
        self.assertIn("ab 14 Jahre", events[0]["description"])
        self.assertEqual(events[0]["details"], {"age": "ab 14 Jahren"})
        self.assert_canonical(events[0], "theater-marabu")
        self.assertEqual(events[0]["availability"], "SoldOut")
        self.assertEqual(events[0]["status"], "scheduled")

    def test_marabu_cancellation_reaches_retained_occurrence_without_cancelling_december(self):
        title = "Der Bär, der nicht da war"
        link = "https://www.theater-marabu.de/stueck/der-baer-der-nicht-da-war/"
        html = """
        <li class="spieltermin-item" data-month="NOV" data-weekday="SA">
          <div class="spieltermin-datum">SA<span>14</span>NOV</div>
          <div class="spieltermin-content">
            <div class="spieltermin-meta"><span class="strike">15:00 Uhr</span>
              <span class="canceled">Fällt leider aus!</span></div>
            <div class="spieltermin-title"><a href="LINK">TITLE</a><br></div>
            <div class="spieltermin-submeta">Altersempfehlung ab 4 Jahre | Bonn, Theater Marabu</div>
          </div>
          <div class="spieltermin-options"></div>
        </li>
        """.replace("LINK", link).replace("TITLE", title)
        for day, time in ((6, "15:00"), (7, "10:00"), (8, "10:00")):
            html += f"""
            <li class="spieltermin-item">
              <div class="spieltermin-meta"><span>{time} Uhr</span>
                <span class="sold-out">Ausverkauft!</span></div>
              <div class="spieltermin-title"><a href="{link}">{title}</a></div>
              <div class="spieltermin-submeta">Altersempfehlung ab 4 Jahre | Bonn, Theater Marabu</div>
              <a data-vorstellung="{title} | {day:02d}.12.2026 | {time} Uhr"></a>
            </li>
            """
        html += '<aside><span class="canceled">Fällt leider aus!</span></aside>'
        result = SourceResult("Theater Marabu")
        set_source_context(result)
        self.addCleanup(set_source_context, None)

        events = theater_marabu.events_from_html(html, lambda _url: "Musiktheater für Kinder ab vier Jahren.")

        self.assertEqual(len(result.cancelled_events), 1)
        [cancelled] = result.cancelled_events
        self.assertEqual((cancelled["date"], cancelled["time"], cancelled["status"]),
                         ("2026-11-14", "15:00", "cancelled"))
        self.assertEqual((cancelled["title"], cancelled["link"]), (title, link))
        december = [event for event in events if event["date"].startswith("2026-12")]
        self.assertEqual([event["date"] for event in december], ["2026-12-06", "2026-12-07", "2026-12-08"])
        self.assertTrue(all(event["status"] == "scheduled" for event in december))
        retained = {**cancelled, "status": "scheduled", "description": "Musiktheater für Kinder."}
        [reconciled] = report.deduplicate([retained], cancellations=result.cancelled_events)
        self.assertEqual(reconciled["status"], "cancelled")
        self.assertEqual(reconciled["cancellation_source"], "Theater Marabu")

    def test_ballsaal_parses_table_row_and_preserves_primary_link(self):
        html = """
        <table><tr><td>Fr</td><td>04.09.</td><td>18.30</td>
          <td><a href="https://theater-im-ballsaal.de/stueck/radioballett/">Radioballett</a><br>Eine Performance im öffentlichen Raum.</td>
          <td>Performance / Tanztheater</td>
          <td><a href="https://tickets.example/radioballett">Tickets</a></td>
        </tr></table>
        """
        events = theater_im_ballsaal.events_from_html(
            html, lambda _url: "Eine choreografische Performance für das Publikum."
        )
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["link"], "https://theater-im-ballsaal.de/stueck/radioballett/")
        self.assertEqual(events[0]["time"], "18:30")
        self.assertEqual(events[0]["category_key"], "stage")
        self.assert_canonical(events[0], "theater-im-ballsaal")

    def test_ballsaal_keeps_second_show_without_final_date_dot(self):
        patch_window(self, datetime(2026, 12, 30), datetime(2027, 1, 26))
        link = "https://theater-im-ballsaal.de/projekt/how-to-defend-the-uncertain/"
        html = f"""
        <table>
          <tr><td>Fr</td><td class="column-2">22.01.</td><td>20.00</td>
              <td><a href="{link}">How to Defend the Uncertain</a></td><td>Theater | Premiere</td></tr>
          <tr><td>Sa</td><td class="column-2">23.01</td><td>20.00</td>
              <td><a href="{link}">How to Defend the Uncertain</a></td><td>Theater</td></tr>
        </table>
        """
        events = theater_im_ballsaal.events_from_html(html, lambda _url: "")
        self.assertEqual([(e["date"], e["time"], e["link"]) for e in events], [
            ("2027-01-22", "20:00", link),
            ("2027-01-23", "20:00", link),
        ])

    def test_tik_reads_event_date_time_and_description_from_rss(self):
        rss = """<?xml version="1.0" encoding="UTF-8"?>
        <rss xmlns:content="http://purl.org/rss/1.0/modules/content/" version="2.0"><channel><item>
          <title>Die Physiker</title>
          <link>https://tik-bonn.de/die-physiker/</link>
          <pubDate>Fri, 04 Sep 2026 00:00:00 +0200</pubDate>
          <content:encoded><![CDATA[<p>Beginn 20:00 Uhr. Eine schwarze Komödie von Dürrenmatt.</p>]]></content:encoded>
        </item></channel></rss>"""
        events = tik_bonn.events_from_rss(rss)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["time"], "20:00")
        self.assertEqual(events[0]["category_key"], "stage")
        self.assertEqual(events[0]["category_reason"], "source:locked-default:stage")
        self.assertIn("schwarze Komödie", events[0]["description"])
        self.assert_canonical(events[0], "tik-theater-im-keller")

    def test_tik_does_not_read_the_upload_clock_from_pubdate_as_start_time(self):
        rss = """<?xml version="1.0" encoding="UTF-8"?>
        <rss xmlns:content="http://purl.org/rss/1.0/modules/content/" version="2.0"><channel><item>
          <title>Ein unglücklicher Zufall &amp; Der Tod klopft</title>
          <link>https://tik-bonn.de/2026/11/07/ein-ungluecklicher-zufall-der-tod-klopft/</link>
          <pubDate>Sat, 07 Nov 2026 19:40:07 +0000</pubDate>
          <content:encoded><![CDATA[<p>Einakter von James Saunders und Woody Allen.</p>]]></content:encoded>
        </item></channel></rss>"""
        events = tik_bonn.events_from_rss(rss)
        self.assertEqual(events[0]["start_date"], "2026-11-07")
        self.assertEqual(events[0]["time"], "")

    def test_tik_reads_the_show_date_as_the_local_day_of_the_gmt_pubdate(self):
        # Posted 00:30 Bonn time on the show day: GMT is still the previous evening.
        rss = """<?xml version="1.0" encoding="UTF-8"?>
        <rss xmlns:content="http://purl.org/rss/1.0/modules/content/" version="2.0"><channel><item>
          <title>Kunst</title>
          <link>https://tik-bonn.de/2026/11/08/kunst/</link>
          <pubDate>Sat, 07 Nov 2026 23:30:00 +0000</pubDate>
          <content:encoded><![CDATA[<p>Komödie von Yasmina Reza.</p>]]></content:encoded>
        </item></channel></rss>"""
        events = tik_bonn.events_from_rss(rss)
        self.assertEqual(events[0]["start_date"], "2026-11-08")

    def test_tik_rejects_pubdate_when_body_names_a_different_event_date(self):
        rss = """<?xml version="1.0" encoding="UTF-8"?>
        <rss xmlns:content="http://purl.org/rss/1.0/modules/content/" version="2.0"><channel><item>
          <title>Premiere</title><link>https://tik-bonn.de/premiere/</link>
          <pubDate>Fri, 04 Sep 2026 00:00:00 +0200</pubDate>
          <content:encoded><![CDATA[<p>Premiere am 12.09.2026 um 20:00 Uhr.</p>]]></content:encoded>
        </item></channel></rss>"""

        self.assertEqual(tik_bonn.events_from_rss(rss), [])


if __name__ == "__main__":
    unittest.main()
