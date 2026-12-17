import json
import unittest
from datetime import date, datetime, timedelta
from unittest.mock import patch

from nrw_events import run_state
from nrw_events.identity import event_id
from nrw_events.sources import bonn_venues, bonn_weihnachtscircus, regional_venues, uni_bonn
from nrw_events.validation import canonicalize_event


def _playbill():
    dates = (date(2026, 12, 17) + timedelta(days=offset) for offset in range(18))
    shows = []
    for day in dates:
        clocks = {17: (19,), 18: (15, 19), 19: (11, 15, 19), 20: (13, 17), 24: (13,), 27: (11, 15, 19), 28: (11, 15, 19), 31: (15, 20)}
        for hour in clocks.get(day.day, (14, 18)):
            start = datetime.fromisoformat(f"{day}T{hour:02d}:00+01:00")
            shows.append({
                "@type": "Event",
                "name": "Bonner Weihnachtscircus – Vorstellung",
                "startDate": start.isoformat(),
                "endDate": (start + timedelta(minutes=140)).isoformat(),
                "eventStatus": "https://schema.org/EventScheduled",
            })
    return shows


def _show_html(shows):
    return '<script type="application/ld+json">' + json.dumps({"@type": "EventSeries", "subEvent": shows}) + "</script>"


def test_circus_uses_complete_playbill_and_keeps_displaced_url():
    city_event = {
        "title": "Bonner Weihnachtscircus",
        "date": "2026-12-18",
        "start_date": "2026-12-18",
        "end_date": "2026-12-18",
        "start_at": "2026-12-18T14:00+01:00",
        "end_at": "2026-12-18T21:20+01:00",
        "time": "14:00–21:20",
        "venue": "Pützchens Marktwiesen",
        "city": "Bonn",
        "link": bonn_weihnachtscircus._CITY_URL + ".php",
    }
    shows = _playbill()
    with patch.object(run_state, "TODAY", datetime(2026, 12, 17)), patch.object(run_state, "END_DATE", datetime(2027, 1, 3)):
        with patch.object(bonn_weihnachtscircus.detail_cache, "fetch_detail_url", return_value=_show_html(shows)):
            events = bonn_weihnachtscircus.reconcile([city_event])
        with patch.object(bonn_weihnachtscircus.detail_cache, "fetch_detail_url", return_value=_show_html(shows[:-1])):
            assert bonn_weihnachtscircus.reconcile([city_event]) == [city_event]

    assert len(events) == 37
    assert [e["time"] for e in events if e["date"] == "2026-12-19"] == ["11:00–13:20", "15:00–17:20", "19:00–21:20"]
    assert [e["date"] for e in events if event_id(city_event) in e["previous_event_ids"]] == ["2026-12-18"]


def test_phone_tour_keeps_the_museum_occurrence_id_and_uses_booking_status():
    item = {
        "title": "Führung bei Anruf Kultur: Fluchtpunkt Paris",
        "eventId": 16407,
        "id": 90322,
        "timestamp": datetime.fromisoformat("2026-12-17T16:30+01:00").timestamp() * 1000,
        "category": "Führung",
    }
    body = '<time datetime="2026-12-17T16:30:00+01:00"></time><button class="event-full-register-button" disabled>Ausgebucht</button>'
    with patch.object(run_state, "TODAY", datetime(2026, 12, 17)), patch.object(run_state, "END_DATE", datetime(2027, 1, 3)):
        with patch.object(regional_venues.common, "fetch_url", return_value=body):
            [event] = regional_venues._events_from_lvr(json.dumps({"hits": [item]}))
        with patch.object(regional_venues.common, "fetch_url", return_value=body.replace("2026-12-17", "2026-12-18")):
            [unknown] = regional_venues._events_from_lvr(json.dumps({"hits": [item]}))

    item_event = canonicalize_event(event)
    assert item_event["venue"] == "Online"
    assert item_event["admission"]["isFree"] is True
    assert item_event["end_at"] == "2026-12-17T17:30+01:00"
    assert event_id(event) == "fuehrung-bei-anruf-kultur-fluchtpunkt-paris-618f889357"
    assert item_event["availability"] == "SoldOut"
    assert not unknown.get("availability")


def test_destillier_donnerstag_admission_is_paid_except_for_eligible_students():
    source = {
        "title": "Destillier-Donnerstag (Weihnachts Edition)",
        "description": "Wir destillieren Pflanzen, damit es wie auf dem Weihnachtsmarkt duftet.",
        "link": "https://www.uni-bonn.de/de/veranstaltungen/destillier-donnerstag-weihnachts-edition",
        "venue": "Global Heritage Lab",
    }
    context = {
        "event_format": "Workshop",
        "venue": "Bonn, Ausstellungsfläche, 1. OG",
        "price": "4,50 Euro / 2,50 Euro (ermäßigt)/ kostenlos für Studierende der Uni Bonn",
    }
    [event] = uni_bonn._correct_categories([uni_bonn._merge_context(source, context)])
    assert event["category_key"] == "workshop"
    assert event["venue"] == "Global Heritage Lab"
    assert "kostenlos für Studierende" in event["price"]


def test_brotfabrik_department_can_contain_a_concert_with_ticket_prices():
    html = """
    <div class="entry-content">
      <p><strong><em>Konzert</em></strong></p>
      <p><strong>22,- (Unterstützer*innenticket), 18,-, 10,- (erm.)</strong></p>
    </div><footer></footer>
    """
    original = {"category_key": "stage", "title": "Nollaig Chridheil & God Jul"}
    context = bonn_venues._brotfabrik_theatre_context(html, original)
    event = bonn_venues._brotfabrik_concert_facts(original, context)
    assert event["category_key"] == "concert"
    assert event["price"] == "18 €, 22 € (Unterstützer*innenticket), 10 € (erm.)"
    assert not bonn_venues._brotfabrik_theatre_context(html.replace(">Konzert<", ">Theater<"), original)


class DecemberBonnAuditTests(unittest.TestCase):
    # scripts/test.sh runs unittest, which does not collect the module-level functions above.
    def test_december_bonn_audit(self):
        for check in (test_circus_uses_complete_playbill_and_keeps_displaced_url,
                      test_phone_tour_keeps_the_museum_occurrence_id_and_uses_booking_status,
                      test_destillier_donnerstag_admission_is_paid_except_for_eligible_students,
                      test_brotfabrik_department_can_contain_a_concert_with_ticket_prices):
            with self.subTest(check.__name__):
                check()
