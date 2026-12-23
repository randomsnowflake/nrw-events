"""Cross-source listings of one performance: same minute, same named venue.

Every pair below was published twice in the 2026-09-09 snapshot.
"""

import unittest

from nrw_events.duplicate_identity import duplicate_candidates, events_are_duplicates


def _event(title, venue, city, source, start="2026-09-18T19:30+02:00", **updates):
    event = {
        "title": title,
        "venue": venue,
        "city": city,
        "source": source,
        "date": start[:10],
        "start_date": start[:10],
        "end_date": start[:10],
        "start_at": start,
        "end_at": "",
        "time": start[11:16],
        "description": "",
        "price": "",
        "score": 1.0,
        "status": "scheduled",
    }
    event.update(updates)
    return event


class TimedVenueDedupTests(unittest.TestCase):
    def assertDuplicate(self, left, right):
        self.assertTrue(events_are_duplicates(left, right))
        self.assertTrue(events_are_duplicates(right, left))

    def test_13th_operngala_keeps_the_civic_timing_and_price_and_the_theatre_alias(self):
        from nrw_events.deduplication import deduplicate
        from nrw_events.identity import event_id
        from nrw_events.validation import validate_event

        start = "2026-11-28T19:00+01:00"
        theatre = _event(
            "Operngala Bonn für die Deutsche AIDS-Stiftung", "Opernhaus", "Bonn",
            "Theater Bonn", start, source_id="theater-bonn", category_key="stage",
            link="https://theater-bonn.de/de_DE/programm/gala?event_date=18022148",
        )
        civic = _event(
            "13. Festliche Operngala für die Deutsche AIDS-Stiftung", "Oper Bonn", "Bonn",
            "Bonn.de Events", start, source_id="bonn-de-events", category_key="stage",
            link="https://www.bonn.de/veranstaltungen/gala.php", time="19:00–21:30",
            end_at="2026-11-28T21:30+01:00", price="49–159 €",
        )
        self.assertDuplicate(theatre, civic)
        for change in ({"venue": "Schauspielhaus"}, {"start_at": "2026-11-28T20:00+01:00"}, {"title": "Galadinner"}):
            self.assertFalse(events_are_duplicates(theatre, {**civic, **change}))

        first, second = validate_event(theatre), validate_event(civic)
        [merged] = deduplicate([first, second])
        self.assertEqual(event_id(merged), event_id(second))
        self.assertIn(event_id(first), merged.previous_event_ids)
        self.assertEqual(set(merged.source_links), {theatre["link"], civic["link"]})
        self.assertEqual((merged.time, merged.price), ("19:00–21:30", "49–159 €"))

    def test_daniel_hope_concert_keeps_the_civic_timing_and_both_source_links(self):
        from nrw_events.deduplication import deduplicate
        from nrw_events.identity import event_id
        from nrw_events.validation import validate_event

        start = "2026-12-17T20:00+01:00"
        organiser = _event(
            "Weihnachten mit Daniel Hope", "Beethovenhalle, Großer Saal", "Bonn",
            "Beethoven-Haus Bonn", start, source_id="beethoven-haus-bonn", category_key="concert",
            link="https://www.beethoven.de/de/termine/view/5132196155228160/Weihnachten%20mit%20Daniel%20Hope",
        )
        civic = _event(
            "Internationale Stars am Rhein: Klassik für Bonn", "Beethovenhalle, Großer Saal",
            "Bonn", "Bonn.de Events", start, source_id="bonn-de-events", category_key="concert",
            link=("https://www.bonn.de/veranstaltungskalender/veranstaltungen/hauptkalender/"
                  "extern/Internationale-Stars-am-Rhein-Klassik-fuer-Bonn.php"),
            time="20:00–22:00", end_at="2026-12-17T22:00+01:00",
        )

        self.assertDuplicate(organiser, civic)
        for change in (
            {"link": organiser["link"].replace("5132196155228160", "123")},
            {"start_at": "2026-12-17T21:00+01:00", "time": "21:00"},
        ):
            self.assertFalse(events_are_duplicates(civic, {**organiser, **change}))

        first, second = validate_event(organiser), validate_event(civic)
        for pair in ([first, second], [second, first]):
            [merged] = deduplicate(pair)
            self.assertEqual(event_id(merged), event_id(second))
            self.assertIn(event_id(first), merged.previous_event_ids)
            self.assertEqual(set(merged.source_links), {organiser["link"], civic["link"]})
            self.assertEqual((merged.time, merged.end_at), ("20:00–22:00", civic["end_at"]))

    def test_brotfabrik_keeps_theatre_schedule_and_published_city_aliases(self):
        from nrw_events.deduplication import deduplicate
        from nrw_events.identity import event_id
        from nrw_events.validation import validate_event

        for start, slug, city_path, title, city_title, venue, end in (
            ("2026-12-30T20:00+01:00", "sleep-concert", "SLEEP-CONCERT",
             "Sleep Concert: Ambient Night in der Brotfabrik", "Sleep Concert",
             "Brotfabrik Theater", "2026-12-30T22:00+01:00"),
            ("2027-01-10T15:00+01:00", "ein-sommernachtstraum", "Ein-Sommernachtstraum-Generation-Zukunft-e.V",
             "Generation Zukunft e.V.: Ein Sommernachtstraum", "Ein Sommernachtstraum: Generation Zukunft e.V.",
             "Kulturzentrum Brotfabrik", ""),
        ):
            theatre = _event(title, "Kulturzentrum Brotfabrik", "Bonn", "Brotfabrik Bonn", start,
                             source_id="brotfabrik-bonn", link=f"https://www.brotfabrik-theater.de/{slug}/")
            city = _event(city_title, venue, "Bonn", "Bonn.de Events", start, source_id="bonn-de-events",
                          end_at=end, score=2.0,
                          link="https://www.bonn.de/veranstaltungskalender/veranstaltungen/hauptkalender/extern/" + city_path)
            self.assertFalse(events_are_duplicates(theatre, {**city, "start_at": start.replace(":00+", ":30+")}))
            first, second = validate_event(theatre), validate_event(city)
            for pair in ([first, second], [second, first]):
                [merged] = deduplicate(pair)
                self.assertEqual(event_id(merged), event_id(first))
                self.assertIn(event_id(second), merged.previous_event_ids)
                self.assertEqual(set(merged.source_links), {theatre["link"], city["link"]})
                self.assertEqual(merged.end_at, "")

    def test_golda_schultz_recital_keeps_organizer_url_and_city_alias(self):
        from nrw_events.deduplication import deduplicate
        from nrw_events.identity import event_id
        from nrw_events.validation import validate_event

        start = "2027-01-08T19:30+01:00"
        organizer = _event(
            "Liederabend: Golda Schultz", "Beethoven-Haus Bonn", "Bonn", "Beethoven-Haus Bonn",
            start, source_id="beethoven-haus-bonn", category_key="concert",
            link="https://www.beethoven.de/de/termine/view/5118219190796288/Liederabend",
        )
        city = _event(
            "Liederabend", "Kammermusiksaal Beethoven-Haus", "Bonn", "Bonn.de Events",
            start, source_id="bonn-de-events", category_key="concert",
            link=("https://www.bonn.de/veranstaltungskalender/veranstaltungen/hauptkalender/"
                  "extern/Liederabend-januar2027.php"),
        )
        self.assertDuplicate(organizer, city)
        self.assertFalse(events_are_duplicates(city, {**organizer, "start_at": "2027-01-08T20:00+01:00"}))
        first, second = validate_event(organizer), validate_event(city)
        for pair in ([first, second], [second, first]):
            [merged] = deduplicate(pair)
            self.assertEqual(event_id(merged), "liederabend-golda-schultz-194a524cc5")
            self.assertIn("liederabend-b0a0f08d43", merged.previous_event_ids)
            self.assertEqual(set(merged.source_links), {organizer["link"], city["link"]})
            self.assertEqual(merged.end_at, "")

    def test_ampersand_and_und_name_one_performance_when_only_one_listing_has_a_clock(self):
        self.assertDuplicate(
            _event(
                "Ein unglücklicher Zufall & Der Tod klopft", "TiK – Theater im Keller", "Bonn",
                "TiK Theater im Keller", start="2026-11-07", time="", start_at="",
            ),
            _event(
                "Ein unglücklicher Zufall und Der Tod klopft", "TiK Theater im Keller", "Bonn",
                "Bonn.de Events", start="2026-11-07T20:00+01:00",
            ),
        )

    def test_district_spelling_of_the_same_venue(self):
        self.assertDuplicate(
            _event("This is America!", "Burg Adendorf", "Wachtberg", "Beethovenfest Bonn"),
            _event("This is America!", "Burg Adendorf, BUr", "Wachtberg-Adendorf", "Bonn.de Events"),
        )
        self.assertDuplicate(
            _event("Robert Quinney", "St. Martinus, Ollheim", "Swisttal", "Beethovenfest Bonn"),
            _event("Robert Quinney", "St. Martinus", "Swisttal-Ollheim", "Bonn.de Events"),
        )

    def test_wrong_aggregator_city_does_not_hide_the_venue(self):
        self.assertDuplicate(
            _event("Zhouhui Shen", "Burg Namedy, Burg", "Bonn", "Bonn.de Events"),
            _event("Zhouhui Shen", "Burg Namedy", "Andernach", "Beethovenfest Bonn"),
        )

    def test_venue_name_inside_a_longer_institution_name(self):
        self.assertDuplicate(
            _event("Offenes Denkmal mit Musik", "Adenauerhaus, Rhöndorf", "Bad Honnef", "Beethovenfest Bonn"),
            _event("Offenes Denkmal mit Musik", "Stiftung Bundeskanzler-Adenauer-Haus", "Bad Honnef", "Bad Honnef"),
        )

    def test_editorial_words_around_the_same_title(self):
        self.assertDuplicate(
            _event("Rachel Joyce »Sommerhaus«", "Rheinhotel Dreesen", "Bonn", "Bonn.de Events"),
            _event("Rachel Joyce liest aus »Sommerhaus«", "Rheinhotel Dreesen", "Bonn-Bad Godesberg", "Parkbuchhandlung"),
        )
        self.assertDuplicate(
            _event("Konzert mit Wave Of Joy", "Große Evangelische Kirche", "Bonn", "Bonn.de Events"),
            _event("Konzert Gospelchor Wave of Joy", "Große Evangelische Kirche Oberkassel", "Bonn-Oberkassel", "Beuel.net"),
        )

    def test_age_rating_is_not_an_episode_number(self):
        start = "2026-10-03T15:00+02:00"
        self.assertDuplicate(
            _event("Percy Jackson - The Lightning Thief (10+)", "Junges Theater Bonn", "Bonn", "Bonn.de Events", start),
            _event("Percy Jackson – The Lightning Thief", "Junges Theater Bonn", "Bonn", "Theater Bonn", start),
        )

    def test_conflicting_time_or_venue_stays_separate(self):
        self.assertFalse(events_are_duplicates(
            _event("Gerüchteküche: Onkel Wanja", "Kulturzentrum Brotfabrik", "Bonn", "Bonn.de Events",
                   "2026-10-04T18:00+02:00"),
            _event("Gerüchteküche: Onkel Wanja", "Kulturzentrum Brotfabrik", "Bonn", "Brotfabrik Bonn",
                   "2026-10-04T19:30+02:00"),
        ))
        self.assertFalse(events_are_duplicates(
            _event("Öffentliche Führung", "Kunstmuseum Bonn", "Bonn", "Bonn.de Events", "2026-09-20T14:00+02:00"),
            _event("Öffentliche Führung", "LVR-Landesmuseum", "Bonn", "LVR", "2026-09-20T14:00+02:00"),
        ))


class PreProgrammeTests(unittest.TestCase):
    """The venue lists its pre-concert talk; the festival only the concert."""

    def _pair(self, **venue_updates):
        venue = _event(
            "live arts: Michael Barenboim & Nasmé Ensemble", "Bundeskunsthalle", "Bonn-Gronau", "Bundeskunsthalle",
            "2026-09-30T18:45+02:00", end_at="2026-09-30T21:30+02:00", venue_id="bundeskunsthalle",
            category_key="concert",
        )
        venue.update(venue_updates)
        festival = _event(
            "Michael Barenboim & Nasmé Ensemble", "Bundeskunsthalle", "Bonn", "Beethovenfest Bonn",
            "2026-09-30T19:30+02:00", venue_id="bundeskunsthalle", category_key="concert",
        )
        return venue, festival

    def test_performance_inside_the_venue_listing_is_one_occurrence(self):
        venue, festival = self._pair()
        self.assertTrue(events_are_duplicates(venue, festival))
        self.assertTrue(events_are_duplicates(festival, venue))

    def test_tour_stays_separate_from_a_day_row_of_another_exhibition(self):
        tour = _event(
            "Führung für Sehbehinderte & Blinde: Nie Wieder!", "Bundeskunsthalle", "Bonn", "Bundeskunsthalle",
            "2026-11-01T11:30+01:00", venue_id="bundeskunsthalle", category_key="exhibition",
        )
        day_row = _event(
            "Touch/ing Transformation", "Bundeskunsthalle", "Bonn", "Bonn.de Events",
            "2026-11-01T00:00+01:00", venue_id="bundeskunsthalle", category_key="exhibition",
            start_at="", time="", price="kostenlos",
        )
        self.assertFalse(events_are_duplicates(tour, day_row))
        self.assertFalse(events_are_duplicates(day_row, tour))
        other_tour = {**tour, "title": "Führung: Kraftfelder", "start_at": "", "time": "", "source": "Bonn.de Events"}
        self.assertFalse(events_are_duplicates({**tour, "start_at": "", "time": ""}, other_tour))
        self.assertFalse(events_are_duplicates(
            {**day_row, "title": "Bundeskunsthalle: Kraftfelder"},
            {**day_row, "title": "Bundeskunsthalle: Touch/ing", "source": "Museum"},
        ))
        self.assertTrue(events_are_duplicates(tour, {**day_row, "title": tour["title"]}))

    def test_untimed_theatre_rows_need_a_shared_title_word(self):
        base = {"start_at": "", "time": "", "venue_id": "theater-marabu", "category_key": "stage"}
        blaupause = _event("BlauPause", "Theater Marabu", "Bonn", "Theater Marabu", "2026-10-25T00:00+01:00", **base)
        summ = _event("Summ & Brumm", "Theater Marabu", "Bonn", "Bonn.de Events", "2026-10-25T00:00+01:00", **base)
        self.assertFalse(events_are_duplicates(blaupause, summ))
        self.assertFalse(events_are_duplicates(summ, blaupause))

        karneval = {"start_at": "", "time": "", "venue_id": "markt", "category_key": "festival"}
        self.assertTrue(events_are_duplicates(
            _event("Eröffnung der Karnevalssession", "Marktplatz", "Bonn", "Karneval", "2026-11-11T00:00+01:00", **karneval),
            _event("Karnevalseröffnung", "Marktplatz", "Bonn", "Bonn.de Events", "2026-11-11T00:00+01:00", **karneval),
        ))

    def test_distinct_or_distant_listings_stay_separate(self):
        for updates in (
            {"start_at": "2026-09-30T18:00+02:00", "time": "18:00"},  # 90 minutes earlier
            {"end_at": "2026-09-30T19:15+02:00"},  # ends before the concert
            {"end_at": "2026-09-30T23:30+02:00"},  # long all-evening interval
            {"category_key": "talk"},
            {"venue_id": "kunstmuseum-bonn"},
            {"title": "live arts: Kinan Azmeh Quartett"},
            {"source": "Beethovenfest Bonn"},
        ):
            with self.subTest(updates=updates):
                self.assertFalse(events_are_duplicates(*self._pair(**updates)))


class DuplicateCandidateTests(unittest.TestCase):
    def test_conflicting_listings_are_queued_for_review(self):
        brotfabrik = _event("Gerüchteküche: Onkel Wanja", "Kulturzentrum Brotfabrik", "Bonn", "Brotfabrik Bonn",
                            "2026-10-04T19:30+02:00", event_id="a")
        aggregator = _event("Gerüchteküche: Onkel Wanja", "Kulturzentrum Brotfabrik", "Bonn", "Bonn.de Events",
                            "2026-10-04T18:00+02:00", event_id="b")
        elsewhere = _event("Gerüchteküche: Onkel Wanja", "Stadthalle", "Siegburg", "Siegburg",
                           "2026-10-04T18:00+02:00", event_id="c")

        [candidate] = duplicate_candidates([brotfabrik, aggregator, elsewhere])

        self.assertEqual((candidate["conflict"], candidate["event_ids"]), ("time", ["a", "b"]))


class AbbreviatedStreetAndUndatedTitleTests(unittest.TestCase):
    """Pairs published twice in the 2026-10-01 production feed."""

    def test_abbreviated_street_matches_the_venue_calendar_address(self):
        title = "MACBETH – William Shakespeare – Bearbeitung und Übersetzung von John von Düffel"
        aggregator = _event(
            title, "Kleines Theater Nachfolger 2019 e.V.", "Bonn", "Bonn.de Events",
            start="2026-10-05T19:30+02:00", venue_address="Koblenzer Str. 78, 53177 Bonn",
        )
        venue = _event(
            title.replace("–", "-"), "Kleines Theater Bad Godesberg", "Bonn-Bad Godesberg",
            "Kleines Theater Bad Godesberg", start="2026-10-05T19:30+02:00",
            venue_address="Koblenzer Straße 78, 53177 Bonn",
        )
        self.assertTrue(events_are_duplicates(aggregator, venue))
        self.assertTrue(events_are_duplicates(venue, aggregator))
        # The Sunday matinee conflict (19:30 vs 15:30) stays separate for review.
        venue_matinee = {**venue, "start_at": "2026-10-18T15:30+02:00", "date": "2026-10-18",
                         "start_date": "2026-10-18", "end_date": "2026-10-18"}
        aggregator_evening = {**aggregator, "start_at": "2026-10-18T19:30+02:00", "date": "2026-10-18",
                              "start_date": "2026-10-18", "end_date": "2026-10-18"}
        self.assertFalse(events_are_duplicates(aggregator_evening, venue_matinee))

    def test_one_sided_year_is_not_a_different_edition(self):
        dated = _event("Tag der Feuerwehr 2026", "Münsterplatz", "Bonn", "Bonn.de Events",
                       start="2026-10-17T10:00+02:00")
        undated = _event("Tag der Feuerwehr", "", "Bonn", "Bonn district festivals",
                         start="2026-10-17", start_at="", time="", all_day=True)
        self.assertTrue(events_are_duplicates(dated, undated))
        self.assertFalse(events_are_duplicates(
            _event("Stadtfest 2025", "Markt", "Bonn", "Bonn.de Events"),
            _event("Stadtfest 2026", "Markt", "Bonn", "Bonn district festivals"),
        ))


if __name__ == "__main__":
    unittest.main()
