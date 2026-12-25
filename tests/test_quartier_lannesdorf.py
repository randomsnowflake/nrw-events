import unittest
from unittest.mock import patch

from nrw_events.sources import quartier_lannesdorf as source
from nrw_events.validation import canonicalize_event

# Trimmed verbatim card markup from the public listing on 2026-12-24.
LISTING = """<ul class="smallEvent-list">
<li><time datetime="" class="event-date"><span class="day">04</span><span class="month">Jan.</span><span class="year">2027</span><span class="time">20:00</span></time><div class="info"><ul><li><span class="event-date-noRange"><i class="fa fa-calendar"></i> 04.01.2027 18:00 Uhr </span></li></ul><h4 class="title"><a title="Just4Fun (ehemals Montagssingen)" href="https://www.frauen-rheinland.de/landesverband/events/details/just4fun-ehemals-montagssingen"> Just4Fun (ehemals Montagssingen) </a></h4><div class="desc"><p>Mehr Infos <a href="/veranstaltungen/just4fun-singen-beim-quartiersmanagement">hier</a></p></div></div></li>
<li><time datetime="" class="event-date"><span class="day">08</span><span class="month">Jan.</span><span class="year">2027</span><span class="time">18:00</span></time><div class="info"><ul><li><span class="event-date-noRange"><i class="fa fa-calendar"></i> 08.01.2027 15:00 Uhr </span></li></ul><h4 class="title"><a title="Offener Nähtreff am Freitag" href="https://www.frauen-rheinland.de/landesverband/events/details/offener-naehtreff-am-freitag"> Offener Nähtreff am Freitag </a></h4><div class="desc"><p>Infos <a href="/veranstaltungen/offener-naehtreff">hier</a></p></div></div></li>
<li><time datetime="" class="event-date"><span class="day">13</span><span class="month">Jan.</span><span class="year">2027</span><span class="time">20:00</span></time><div class="info"><ul><li><span class="event-date-noRange"><i class="fa fa-calendar"></i> 13.01.2027 19:00 Uhr </span></li></ul><h4 class="title"><a title="Foodsharing-Abendbrot" href="https://www.frauen-rheinland.de/landesverband/events/details/foodsharing-abendbrot"> Foodsharing-Abendbrot </a></h4><div class="desc"><p>Mehr Infos <a href="/veranstaltungen/foodsharing-abendbrot">hier.</a></p></div></div></li>
<li><time datetime="" class="event-date"><span class="day">15</span><span class="month">Jan.</span><span class="year">2027</span><span class="time">19:00</span></time><div class="info"><ul><li><span class="event-date-noRange"><i class="fa fa-calendar"></i> 15.01.2027 16:00 Uhr </span></li></ul><h4 class="title"><a title="Karnevalstauschbörse" href="https://www.frauen-rheinland.de/landesverband/events/details/karnevalstauschboerse"> Karnevalstauschbörse </a></h4><div class="desc"><p><a href="/veranstaltungen/karnevals-tauschboerse-1">Infos hier</a></p></div></div></li>
<li><time datetime="" class="event-date"><span class="day">20</span><span class="month">Jan.</span><span class="year">2027</span><span class="time">20:00</span></time><div class="info"><ul><li><span class="event-date-noRange"><i class="fa fa-calendar"></i> 20.01.2027 17:00 Uhr </span></li></ul><h4 class="title"><a title="BEA Energie Beratung Offenes Treffen" href="https://www.frauen-rheinland.de/landesverband/events/details/bea-energie-beratung-offenes-treffen"> BEA Energie Beratung Offenes Treffen </a></h4><div class="desc"><p><a href="/services/energieberatung">Mehr Infos hier</a></p></div></div></li>
<li><time datetime="" class="event-date"><span class="day">05</span><span class="month">Feb.</span><span class="year">2027</span><span class="time">17:00</span></time><div class="info"><ul><li><span class="event-date-noRange"><i class="fa fa-calendar"></i> 05.02.2027 15:00 Uhr </span></li></ul><h4 class="title"><a title="Repair-Café" href="https://www.frauen-rheinland.de/landesverband/events/details/repair-cafe"> Repair-Café </a></h4><div class="desc"><p>Mehr Infos&nbsp;<a href="/veranstaltungen/repair-cafe">Hier</a></p></div></div></li></ul></div> """
DETAILS = {'karnevals-tauschboerse-1': '<div class="ce-bodytext"><p>Die Teilnahme ist kostenlos und ohne Anmeldung möglich.</p></div>\n', 'offener-naehtreff': '<div class="ce-bodytext"><p><strong>+++ aktuell ausgebucht. Es gibt eine Warteliste, melden Sie sich dafür gerne hier an: <a href="https://civicrm.quartier-lannesdorf-mehlem.de/civicrm/event/info?reset=1&amp;amp;id=47" target="_blank" rel="noreferrer">civicrm.quartier-lannesdorf-mehlem.de/civicrm/event/info</a>. +++</strong></p></div>\n', 'just4fun-singen-beim-quartiersmanagement': '<div class="ce-bodytext"><p><strong>"Just4Fun" Jeden Montag, 18-19:45 Uhr</strong></p></div>\n'}


class QuartierLannesdorfTests(unittest.TestCase):
    def test_real_listing_correct_start_and_filters(self):
        def fetch(url, **kwargs):
            return DETAILS[url.split("/")[-1]]
        with patch.object(source, "fetch_url", side_effect=fetch) as detail:
            events = source.parse(LISTING)
        self.assertEqual(len(events), 2)
        singing, swap = events
        self.assertEqual(singing["start_at"], "2027-01-04T18:00+01:00")
        self.assertFalse(singing["end_at"])
        self.assertFalse(canonicalize_event(singing).admission["isFree"])
        self.assertEqual(swap["start_at"], "2027-01-15T16:00+01:00")
        self.assertEqual(swap["end_at"], "2027-01-15T19:00+01:00")
        self.assertTrue(canonicalize_event(swap).admission["isFree"])
        self.assertIn("Ellesdorfer", swap["venue_address"])
        self.assertEqual(swap["source_id"], source.SOURCE_ID)
        self.assertEqual(len(detail.call_args_list), 3)
        self.assertFalse(any("repair-cafe" in str(call) for call in detail.call_args_list))

    def test_cancelled_date_overrides_recurring_detail(self):
        listing = LISTING.replace('> Just4Fun', '> Abgesagt: Just4Fun')
        events = source.parse(listing, lambda url, **kw: DETAILS[url.split('/')[-1]])
        self.assertEqual([event['status'] for event in events], ['cancelled', 'scheduled'])

    def test_free_parking_or_child_admission_does_not_make_event_free(self):
        for facts in ('Parken ist kostenlos.', 'Für Kinder ist die Teilnahme kostenlos.'):
            with self.subTest(facts=facts):
                detail = f'<div class="ce-bodytext"><p>{facts}</p></div>'
                events = source.parse(LISTING, lambda *a, html=detail, **k: html)
                self.assertTrue(events)
                self.assertFalse(any(canonicalize_event(e).admission['isFree'] for e in events))

    def test_detail_failure_does_not_create_unverified_event(self):
        with patch.object(source, "log_source_error"):
            self.assertEqual(source.parse(LISTING,
                                          lambda *a, **k: ""), [])

    def test_unsupported_or_invalid_markup_does_not_invent_dates(self):
        self.assertEqual(source.parse('<span class="time">19:00</span>'), [])
        self.assertEqual(source.parse('<time class="event-date">18:00</time>'), [])
