import json
import unittest
from datetime import datetime
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from nrw_events import common
from nrw_events.admission_amounts import admission_amount
from nrw_events.sources import afterjobparty, max7, rheinevents, salsainbonn
from nrw_events.validation import canonicalize_event

from tests.helpers import patch_window


class NightlifeSourceTests(unittest.TestCase):
    def setUp(self):
        patch_window(self, datetime(2026, 7, 19), datetime(2026, 9, 10))

    def assert_canonical(self, event):
        canonical = canonicalize_event(event)
        self.assertEqual(canonical.category_key, "nightlife")
        self.assertEqual(canonical.category_label, "Nachtleben & Party")
        self.assertTrue(canonical.link.startswith("https://"))
        self.assertEqual(canonical.city, "Bonn")

    def test_max7_preserves_whole_euros_and_included_credit(self):
        for text, expected in (
            ("Partyeintritt 10€ inkl. 5€ Verzehr", "10 € inkl. 5 € Verzehr"),
            ("Partyeintritt 10,00€ (inkl. 5€ Verzehr)", "10,00 € inkl. 5 € Verzehr"),
            ("Tanzparty: 10€", "Tanzparty: 10 €"),
        ):
            _, price = max7._detail_fields(f"<h2>Beschreibung</h2>{text}</main>")
            self.assertEqual(price, expected)
            self.assertEqual(admission_amount(price), 10)

    def test_max7_keeps_party_rows_and_reuses_detail_enrichment(self):
        html = """
        <div class='workshop-group-header '>Fr, 24.07.26</div>
        <div class='workshop-group-header-2 '>Max7 Zentrum, Oxfordstr. 6</div>
        <div class="workshop_or_party Workshop">
          <a href='/workshop'><div class='line3'>ab 20:00 Workshop</div></a>
        </div>
        <div class="workshop_or_party Workshop Party">
          <a href='/tanzkurse-bonn/workshop∔party/6323/freitags?interval=0'>
            <div class='line2 title'>Workshops</div>
            <div class='line3'>ab 22:00 Salsa Bachata Discofox Party</div>
          </a>
        </div>
        <div class='workshop-group-header '>Sa, 25.07.26</div>
        <div class='workshop-group-header-2 '>Max7 Zentrum, Oxfordstr. 6</div>
        <div class="workshop_or_party Workshop">
          <a href='/workshop'><div class='line3'></div></a>
        </div>
        <div class='workshop-group-header '>Fr, 31.07.26</div>
        <div class='workshop-group-header-2 '>Max7 Zentrum, Oxfordstr. 6</div>
        <div class="workshop_or_party Workshop Party">
          <a href='/tanzkurse-bonn/workshop∔party/6323/freitags?interval=1'>
            <div class='line3'>ab 22:00 Salsa Bachata Discofox Party</div>
          </a>
        </div>
        <div class='workshop-group-header-2 '>Max7 Altstadt, Maxstr. 7</div>
        <div class="workshop_or_party Workshop Party">
          <a href='/tanzkurse-bonn/workshop∔party/6929/zouk-party'>
            <div class='line3'>ab 23:00 Zouk Party</div>
          </a>
        </div>
        """
        detail = """
        <h2>Beschreibung</h2><div>Ab 22:00 Party in drei Räumen: Salsa,
        Bachata und Discofox. Wechselnde DJs.</div><div>PREISE:
        Partyeintritt 5€ + 5€ Verzehr</div><div class="col-lg-6">
        """
        calls = []

        def load(url):
            calls.append(url)
            return detail

        events = max7._events_from_listing(html, load)
        self.assertEqual(len(events), 3)
        self.assertEqual(len(calls), 2)
        self.assertEqual(events[0]["time"], "22:00")
        self.assertEqual(events[0]["price"], "5 € + 5 € Verzehr")
        self.assertNotIn("Workshop", events[0]["title"])
        self.assertEqual(events[2]["start_date"], "2026-07-31")
        self.assertEqual(events[2]["venue"], "Max7 Altstadt")
        self.assertEqual(events[2]["venue_address"], "Maxstr. 7")
        self.assert_canonical(events[0])

    def test_max7_keeps_paid_party_price_when_only_members_enter_free(self):
        html = """
        <div class='workshop-group-header '>Sa, 22.08.26</div>
        <div class='workshop-group-header-2 '>Max7 Altstadt, Maxstr. 7</div>
        <div class="workshop_or_party Workshop Party">
          <a href='/tanzkurse-bonn/workshop∔party/6932/ballroom-night'>
            <div class='line3'>ab 21:00 Gesellschaftstanzparty</div>
          </a>
        </div>
        """
        detail = """
        <h2>Beschreibung</h2><div>
        <strong>Preise:</strong><br>
        1 Workshop + Party: 15€<br>
        2 Workshops + Party: 20€<br>
        Tanzparty: 5€<br><br>
        <strong>Classic &amp; Premium Mitglieder:</strong><br>
        Workshops 10€<br>Party kostenlos
        </div><div class="col-lg-6">
        """

        events = max7._events_from_listing(html, lambda _url: detail)

        self.assertEqual(len(events), 1)
        self.assertEqual(
            events[0]["price"],
            "Tanzparty: 5 €; Classic & Premium Mitglieder kostenlos",
        )
        self.assertEqual(events[0]["admission_basis"], "explicit")
        canonical = canonicalize_event(events[0])
        self.assertFalse(canonical.admission["isFree"])
        self.assertEqual(canonical.admission["amount"], 5.0)

    def test_afterjobparty_uses_row_description_and_filters_vouchers(self):
        def row(event_id, item, description):
            return (
                f'<tr><td id="event-row-{event_id}"><script type="application/ld+json">'
                f'{json.dumps(item)}</script><li><span><i aria-hidden>info</i>'
                f'<span>{description}</span></span></li></td></tr>'
            )

        base = {
            "@type": "MusicEvent", "startDate": "2026-07-23T17:45:00+02:00",
            "endDate": "2026-07-24T02:00:00+02:00", "eventStatus": "EventScheduled",
            "location": {"name": "KD Anleger", "address": {"addressLocality": "Bonn"},
                         "geo": {"latitude": "50.735345", "longitude": "7.107923"}},
            "offers": {"price": 30, "availability": "InStock"},
            "url": "https://afterjobparty.ticket.io/hBG9DqSM/",
        }
        html = row("voucher", {**base, "name": "GUTSCHEINE AfterJobParty Bonn"}, "Gutschein")
        html += row("party", {**base, "name": "AfterJob IBIZA auf dem Rhein mit MOGUAI"},
                    "Party auf dem Rhein mit MOGUAI, Drinks und AfterJob-Resident DJ.")
        events = afterjobparty._events_from_listing(html)
        self.assertEqual(len(events), 1)
        self.assertIn("MOGUAI", events[0]["description"])
        self.assertEqual(events[0]["price"], "ab 30 €")
        self.assertEqual(events[0]["time"], "17:45–02:00")
        self.assert_canonical(events[0])

    def test_afterjobparty_names_market_party_as_the_party_not_the_whole_market(self):
        item = {
            "@type": "MusicEvent",
            "name": "AfterJob Wiesn-Party auf Pützchens Markt",
            "startDate": "2026-09-12T18:00:00+02:00",
            "endDate": "2026-09-13T02:00:00+02:00",
            "eventStatus": "EventScheduled",
            "location": {
                "name": "Bayernfesthalle",
                "address": {"addressLocality": "Bonn"},
            },
            "url": "https://afterjobparty.ticket.io/party/",
        }
        html = (
            '<tr><td id="event-row-party"><script type="application/ld+json">'
            f'{json.dumps(item)}</script><li><span><i aria-hidden>info</i>'
            '<span>Wiesn-Party mit DJ und Oktoberfestband.</span>'
            '</span></li></td></tr>'
        )

        events = afterjobparty._events_from_listing(html)

        self.assertEqual(
            events[0]["title"], "AfterJob Wiesn-Party in der Bayernfesthalle"
        )
        self.assert_canonical(events[0])

    def test_afterjobparty_does_not_turn_unavailable_zero_price_into_free_entry(self):
        item = {
            "@type": "MusicEvent",
            "name": "AfterJobParty im Bonner Wohnzimmer",
            "startDate": "2026-10-08T18:00:00+02:00",
            "endDate": "2026-10-09T00:30:00+02:00",
            "eventStatus": "EventScheduled",
            "location": {
                "name": "Beethovenhalle Bonn",
                "address": {"addressLocality": "Bonn"},
            },
            "offers": {"price": 0, "availability": "OutOfStock"},
            "url": "https://afterjobparty.ticket.io/sold-out/",
        }
        html = (
            '<tr><td id="event-row-sold-out"><script type="application/ld+json">'
            f'{json.dumps(item)}</script><li><span><i aria-hidden>info</i>'
            '<span>Der Online-Vorverkauf ist nicht möglich.</span>'
            '</span></li></td></tr>'
        )

        events = afterjobparty._events_from_listing(html)

        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["price"], "")
        self.assertEqual(events[0]["availability"], "SoldOut")
        self.assert_canonical(events[0])

    def test_rheinevents_parses_next_data_and_converts_utc_to_local_time(self):
        payload = {"props": {"pageProps": {"sellerPage": {"events": [{
            "name": "Barfuss am Strand Summer Closing",
            "start": "2026-09-06T12:00:00.000Z", "end": "2026-09-06T20:00:00.000Z",
            "locationName": "Bikini Beach", "locationCity": "Bonn",
            "locationStreet": "Karl-Duwe-Straße 1", "locationPostal": "53227",
            "url": "barfuss-am-strand-season-closing-dhpmfm",
            "startingPrice": 22, "saleStatus": "onSale",
            "slogan": "w/ Felix Kröcher, Format :B und Wankelmut",
        }]}}}}
        html = f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(payload)}</script>'
        events = rheinevents._events_from_listing(html)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["time"], "14:00–22:00")
        self.assertEqual(events[0]["price"], "ab 22 €")
        self.assertEqual(events[0]["admission_basis"], "explicit")
        self.assertEqual(events[0]["organizer"], "RheinEvents Konzerte GmbH")
        self.assertEqual(events[0]["venue_id"], "bikini-beach-bonn")
        self.assertEqual(events[0]["identity_venue"], "Bikini Beach")
        self.assertEqual(events[0]["venue_address"], "Karl-Duwe-Straße 1, 53227 Bonn")
        self.assertAlmostEqual(events[0]["venue_latitude"], 50.7155999)
        self.assertAlmostEqual(events[0]["venue_longitude"], 7.1566788)
        self.assertEqual(events[0]["location_confidence"], "exact")
        self.assertIn("Felix Kröcher", events[0]["description"])
        self.assertIn("von 14:00 bis 22:00 Uhr", events[0]["description"])
        self.assertEqual(events[0]["description_source"], "generated")
        self.assert_canonical(events[0])

    def test_rheinevents_preserves_sold_out_availability(self):
        payload = {"props": {"pageProps": {"sellerPage": {"events": [{
            "name": "Barfuss am Strand",
            "start": "2026-09-06T12:00:00.000Z", "end": "2026-09-06T20:00:00.000Z",
            "locationName": "Bikini Beach", "locationCity": "Bonn",
            "url": "barfuss-am-strand", "startingPrice": 22,
            "saleStatus": "soldOut",
        }]}}}}
        html = f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(payload)}</script>'

        [event] = rheinevents._events_from_listing(html)

        self.assertEqual(event["price"], "ab 22 € (ausverkauft)")
        self.assertEqual(event["availability"], "SoldOut")
        self.assert_canonical(event)

    def test_rheinevents_does_not_treat_zero_listing_price_as_free(self):
        item = {
            "name": "Golden Set Padel & Party",
            "start": "2026-08-22T17:00:00.000Z", "end": "2026-08-22T22:00:00.000Z",
            "locationName": "Padelhaus Bonn", "locationCity": "Bornheim",
            "url": "golden-set", "startingPrice": 0, "saleStatus": "planned",
        }

        [event] = rheinevents._events_from_items([item])

        self.assertEqual(event["price"], "")
        self.assertEqual(event["admission_basis"], "")

    def test_rheinevents_fetches_visible_api_pages_for_the_runtime_window(self):
        def item(title, start, slug):
            return {
                "name": title, "start": start, "end": start,
                "locationName": "Bikini Beach", "locationCity": "Bonn",
                "url": slug, "startingPrice": 22, "saleStatus": "onSale",
            }

        pages = [
            [item("Party eins", "2026-08-20T18:00:00.000Z", "party-eins")],
            [item("Party zwei", "2026-08-21T18:00:00.000Z", "party-zwei")],
            [],
        ]
        with patch.object(rheinevents, "_PAGE_SIZE", 1), patch.object(
            common, "fetch_json", side_effect=pages,
        ) as fetch_json:
            events = rheinevents.fetch()

        self.assertEqual([event["title"] for event in events], ["Party eins", "Party zwei"])
        queries = [parse_qs(urlparse(call.args[0]).query) for call in fetch_json.call_args_list]
        self.assertEqual([query["skip"] for query in queries], [["0"], ["1"], ["2"]])
        self.assertTrue(all(query["visibleInListing"] == ["true"] for query in queries))
        self.assertEqual(queries[0]["sellerId"], ["6900854dac377f08c7509516"])
        self.assertEqual(queries[0]["endMin"], ["2026-07-18T22:00:00.000Z"])
        self.assertEqual(queries[0]["startMax"], ["2026-09-10T21:59:59.999Z"])

    def test_salsa_in_bonn_keeps_public_dances_and_filters_meetings(self):
        payload = {"events": [
            {
                "title": "Tanzen in der Weingalerie",
                "start_date": "2026-08-03 18:00:00", "end_date": "2026-08-03 23:00:00",
                "url": "https://www.salsainbonn.de/event/tanzen-in-der-weingalerie-3/",
                "description": "<p>Salsa-Musik und gemeinsames Tanzen in der Bonngasse.</p>",
                "cost": "Eintritt frei",
                "venue": {"venue": "Weingalerie Bonn", "city": "Bonn"},
            },
            {
                "title": "Mitgliederversammlung Salsa in Bonn",
                "start_date": "2026-08-04 18:00:00", "end_date": "2026-08-04 20:00:00",
                "url": "https://www.salsainbonn.de/event/versammlung/",
                "description": "Vereinsversammlung", "venue": {"city": "Bonn"},
            },
        ]}
        events = salsainbonn._events_from_payload(payload)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["time"], "18:00–23:00")
        self.assertEqual(events[0]["price"], "kostenlos")
        self.assert_canonical(events[0])


if __name__ == "__main__":
    unittest.main()
