import unittest
from itertools import permutations

from nrw_events import duplicate_identity, report
from nrw_events.identity import event_id


def _event(**updates):
    event = {
        "end_at": "",
        "city": "Bonn",
        "venue_id": "",
        "description": "",
        "price": "",
        "score": 1.0,
        "status": "scheduled",
    }
    event.update(updates)
    return event


def _day(date, start_at, end_at="", **updates):
    return _event(
        date=date, start_date=date, end_date=date,
        start_at=start_at, end_at=end_at, time=start_at[11:16], **updates,
    )


def _theater_werther(**updates):
    return _day(
        "2026-10-25", "2026-10-25T18:00+01:00",
        title="Die Leiden des jungen Werther",
        category_key="stage",
        source="Theater Bonn",
        source_id="theater-bonn",
        venue="Schauspielhaus Bad Godesberg",
        venue_id="schauspielhaus-bad-godesberg",
        venue_address="Am Michaelshof 9, 53177 Bonn",
        link="https://www.theater-bonn.de/de/programm/die-leiden-des-jungen-werther/235666",
        score=0.91,
    ) | updates


def _bonn_werther(**updates):
    return _day(
        "2026-10-25", "2026-10-25T19:30+01:00",
        title="Die Leiden des jungen Werther",
        category_key="stage",
        source="Bonn.de Events",
        source_id="bonn-de-events",
        venue="Schauspiel",
        venue_address="Theaterplatz 5, 53177 Bonn",
        link=(
            "https://www.bonn.de/veranstaltungskalender/veranstaltungen/"
            "hauptkalender/theater-bonn/die-leiden-des-jungen-werther.php"
        ),
    ) | updates


def _repair_cafe_workshop(**updates):
    return _day(
        "2026-11-06", "2026-11-06T17:30+01:00", "2026-11-06T20:00+01:00",
        title="Fahrrad-Selbsthilfe-Werkstatt Lannesdorf",
        category_key="workshop",
        source="Repair Cafés Bonn",
        source_id="repair-cafes-bonn",
        venue="Fahrrad-Selbsthilfe-Werkstatt Lannesdorf",
        venue_address="Ellesdorfer Str. 40 53179 Bonn",
        link=(
            "https://www.repaircafesbonn.de/mc-events/"
            "fahrrad-selbsthilfe-werkstatt-lannesdorf/?mc_id=3096"
        ),
        score=0.79,
    ) | updates


def _adfc_workshop(**updates):
    return _day(
        "2026-11-06", "2026-11-06T17:30+01:00", "2026-11-06T20:00+01:00",
        title="Fahrrad-Selbsthilfe-Werkstatt Lannesdorf/Mehlem",
        category_key="workshop",
        source="ADFC Bonn/Rhein-Sieg",
        source_id="adfc-bonn",
        venue="Ellesdorfer",
        venue_address="Ellesdorfer Straße 50, 53179 Bonn",
        link=(
            "https://touren-termine.adfc.de/radveranstaltung/"
            "183997-fahrradselbsthilfewerkstatt-lannesdorfmehlem"
        ),
        score=0.97,
    ) | updates


def _institut_fotowalk(**updates):
    return _day(
        "2026-10-30", "2026-10-30T15:00+01:00", "2026-10-30T19:00+01:00",
        title="Fotowalk französisches Bonn",
        category_key="workshop",
        source="Institut français Bonn",
        source_id="institut-francais-bonn",
        venue="LVR Landesmuseum bis Mediathek des Institut français Bonn",
        venue_address="Colmantstraße 14-16, 53115 Bonn",
        link=(
            "https://www.ifb.uni-bonn.de/kultur/veranstaltungen/"
            "copy_of_fotowalk-franzoesisches-bonn"
        ),
        score=0.98,
    ) | updates


def _bonn_fotowalk(**updates):
    return _day(
        "2026-10-30", "2026-10-30T15:00+01:00", "2026-10-30T19:00+01:00",
        title="Fotowalk",
        category_key="workshop",
        source="Bonn.de Events",
        source_id="bonn-de-events",
        venue="LVR-LandesMuseum Bonn",
        venue_id="lvr-landesmuseum-bonn",
        venue_address="Colmantstraße 14-16, Bonn",
        link=(
            "https://www.bonn.de/veranstaltungskalender/veranstaltungen/"
            "hauptkalender/extern/Fotowalk.php"
        ),
        score=0.91,
    ) | updates


def _brueckenforum_flohmarkt(**updates):
    return _day(
        "2026-10-25", "2026-10-25T11:00+01:00", "2026-10-25T17:00+01:00",
        title="Floh- und Trödelmarkt Beueler Rathausplatz",
        category_key="market",
        source="Brückenforum Bonn",
        source_id="brueckenforum-bonn",
        venue="Beueler Rathausplatz (Möhneplatz)",
        link=(
            "https://www.brueckenforum.de/events/"
            "ausser-haus-floh-und-troedelmarkt-auf-dem-rathausplatz-5/"
        ),
        score=0.95,
    ) | updates


def _beuel_net_flohmarkt(**updates):
    return _event(
        date="2026-10-25", start_date="2026-10-25", end_date="2026-10-25",
        start_at="", time="11:00–17:00",
        title="Flohmarkt am Beueler Rathaus",
        category_key="market",
        source="Beuel.net",
        source_id="beuel-net",
        city="Bonn-Beuel",
        venue="Möhneplatz",
        link="https://beuelhats.de/",
        score=0.9,
    ) | updates


class ReviewedSourceConflictDedupTests(unittest.TestCase):
    def test_new_year_linkup_keeps_the_organizers_afternoon_slot(self):
        official = _day(
            "2027-01-01", "2027-01-01T16:00+01:00", "2027-01-01T18:00+01:00",
            title="Casual Linkup@bitcircus101 (1FR)", source="bitcircus101", source_id="bitcircus101",
            venue="bitcircus101", link="https://bitcircus101.de/calendar/", category_key="other",
        )
        listing = _day(
            "2027-01-01", "2027-01-01T20:00+01:00", "2027-01-01T23:00+01:00",
            title="Casual Linkup@bitcircus101", source="Bonn.jetzt", source_id="bonn-jetzt",
            venue="bitcircus101", link="https://bonn.jetzt/event/casual-linkupbitcircus101-46", category_key="talk",
        )
        for pair in permutations((official, listing)):
            [merged] = report.deduplicate(list(pair))
            self.assertEqual(event_id(merged), event_id(official))
            self.assertEqual(merged["end_at"], official["end_at"])
            self.assertIn(event_id(listing), merged["previous_event_ids"])
        for change in ({"link": listing["link"] + "7"}, {"venue": "Other"}, {"start_at": "2027-01-01T21:00+01:00"}):
            self.assertEqual(len(report.deduplicate([official, listing | change])), 2)

    def test_tanzhaus_galaball_keeps_confirmed_overnight_clock_and_both_identities(self):
        venue = {"venue": "Brückenforum Bonn", "venue_id": "brueckenforum-bonn", "category_key": "stage"}
        city = _day(
            "2026-12-19", "2026-12-19T20:00:00+01:00", "2026-12-20T01:00:00+01:00",
            title="Galaball 2026", source="Bonn.de Events", source_id="bonn-de-events",
            link="https://www.bonn.de/veranstaltungskalender/veranstaltungen/hauptkalender/extern/Galaball-2026",
            **venue,
        ) | {"end_date": "2026-12-20"}
        hall = _day(
            "2026-12-19", "", title="Tanzball-Tanzhaus Bonn",
            source="Brückenforum Bonn", source_id="brueckenforum-bonn",
            link="https://www.brueckenforum.de/events/tanzball-tanzhaus-bonn/",
            all_day=True, **venue,
        )

        for events in permutations((city, hall)):
            with self.subTest(first=events[0]["source_id"]):
                [merged] = report.deduplicate(list(events))
                self.assertEqual(event_id(merged), event_id(city))
                self.assertIn(event_id(hall), merged["previous_event_ids"])
                self.assertEqual(merged["end_at"], city["end_at"])
                self.assertIn(hall["link"], merged["source_links"])

        for unrelated in (
            hall | {"start_at": "2026-12-19T18:00:00+01:00", "time": "18:00"},
            hall | {"venue_id": "other-venue"},
            hall | {"link": "https://www.brueckenforum.de/events/another-tanzball/"},
            hall | {"date": "2026-12-20", "start_date": "2026-12-20", "end_date": "2026-12-20"},
        ):
            self.assertEqual(len(report.deduplicate([city, unrelated])), 2)

    """Pairs from the 2026-10-19 release, reviewed against the publishers."""

    def assert_folds_into(self, confirmed, other, **expected):
        for events in ([confirmed, other], [other, confirmed]):
            with self.subTest(first_source=events[0]["source_id"]):
                [event] = report.deduplicate([dict(row) for row in events])
                for field, value in expected.items():
                    self.assertEqual(event[field], value)

    def test_bonn_calendar_werther_with_wrong_clock_folds_into_theater(self):
        self.assert_folds_into(
            _theater_werther(), _bonn_werther(),
            source_id="theater-bonn", start_at="2026-10-25T18:00+01:00",
        )

    def test_adfc_workshop_with_wrong_house_number_folds_into_repair_cafe(self):
        self.assert_folds_into(
            _repair_cafe_workshop(), _adfc_workshop(),
            source_id="repair-cafes-bonn",
            venue_address="Ellesdorfer Str. 40 53179 Bonn",
        )

    def test_generic_bonn_fotowalk_folds_into_institut_listing(self):
        self.assert_folds_into(
            _institut_fotowalk(), _bonn_fotowalk(),
            source_id="institut-francais-bonn",
        )

    def test_beuel_net_rathaus_flohmarkt_folds_into_brueckenforum(self):
        self.assert_folds_into(
            _brueckenforum_flohmarkt(), _beuel_net_flohmarkt(),
            source_id="brueckenforum-bonn",
        )

    def test_beuel_rathaus_flohmarkt_months_stay_apart(self):
        september = _beuel_net_flohmarkt(
            date="2026-09-27", start_date="2026-09-27", end_date="2026-09-27",
        )
        self.assertEqual(
            len(report.deduplicate([_brueckenforum_flohmarkt(), september])), 2
        )

    def test_reviewed_families_stay_apart_on_different_days(self):
        bonn = _bonn_werther(
            date="2026-11-16", start_date="2026-11-16", end_date="2026-11-16",
            start_at="2026-11-16T19:30+01:00",
        )
        self.assertEqual(len(report.deduplicate([_theater_werther(), bonn])), 2)

    def test_two_theater_performances_on_one_day_stay_apart(self):
        matinee = _theater_werther(
            start_at="2026-10-25T11:00+01:00", time="11:00",
            link=_theater_werther()["link"] + "#matinee",
        )
        self.assertEqual(len(report.deduplicate([_theater_werther(), matinee])), 2)

    def test_other_bonn_fotowalk_at_another_time_stays_apart(self):
        other = _bonn_fotowalk(start_at="2026-10-30T10:00+01:00", end_at="", time="10:00")
        self.assertEqual(len(report.deduplicate([_institut_fotowalk(), other])), 2)

    def test_january_walk_keeps_organizer_meeting_point_and_both_aliases(self):
        city_calendar = "https://www.bonn.de/veranstaltungskalender/veranstaltungen/hauptkalender/"
        confirmed = _day(
            "2027-01-07", "2027-01-07T17:30+01:00", "2027-01-07T19:00+01:00",
            title="Medizinverbrechen und NS-Krankenmorde in Bonn",
            source="Bonn.de Events", source_id="bonn-de-events", category_key="outdoor",
            venue="Treffpunkt: Café im Park", venue_address="Kaiser-Karl-Ring 20, Bonn",
            link=city_calendar + "gedenkstaette/medizinverbrechen-und-ns-krankenmorde-in-bonn",
        )
        city_copy = confirmed | {
            "title": "kostenloser Stadtrundgang", "venue": "Bundeskunsthalle",
            "end_at": "2027-01-07T19:15+01:00", "link": city_calendar + "extern/kostenloser-Stadtrundgang-",
        }
        museum_copy = city_copy | {
            "title": "Historischer Stadtrundgang I", "source": "Bundeskunsthalle", "source_id": "bundeskunsthalle",
            "link": "https://www.bundeskunsthalle.de/veranstaltungen/detail/10504",
        }
        for order in permutations([confirmed, city_copy, museum_copy]):
            [event] = report.deduplicate(list(order))
            self.assertEqual(event_id(event), event_id(confirmed))
            self.assertEqual(event["end_at"], confirmed["end_at"])
            self.assertEqual(event["venue_address"], confirmed["venue_address"])
            self.assertEqual(set(event["previous_event_ids"]), {event_id(city_copy), event_id(museum_copy)})
        other = city_copy | {"start_at": "2027-01-07T15:00+01:00", "time": "15:00"}
        self.assertEqual(len(report.deduplicate([confirmed, other])), 2)

    def test_all_day_installation_absorbs_city_mirror_but_not_a_timed_visit(self):
        run = _event(
            date="2026-12-06", start_date="2026-12-06", end_date="2027-01-24",
            title="Ei Arakawa-Nash Mega Please Draw Freely", all_day=True,
            source="Bundeskunsthalle", source_id="bundeskunsthalle", category_key="exhibition",
            venue="Bundeskunsthalle", venue_id="bundeskunsthalle",
            link="https://www.bundeskunsthalle.de/en/ei-arakawa-nash",
        )
        mirror = run | {
            "date": "2026-12-11", "start_date": "2026-12-11", "end_date": "2026-12-11",
            "title": "Mega Please Draw Freely von und mit Ei Arakawa-Nash", "source": "Bonn.de Events",
            "source_id": "bonn-de-events",
            "link": "https://www.bonn.de/veranstaltungskalender/veranstaltungen/hauptkalender/"
                    "extern/Mega-Please-Draw-Freely-von-und-mit-Ei-Arakawa-Nash-",
        }
        self.assert_folds_into(run, mirror, end_date="2027-01-24", previous_event_ids=[event_id(mirror)])
        timed = mirror | {"all_day": False, "start_at": "2026-12-11T13:00+01:00", "time": "13:00"}
        self.assertEqual(len(report.deduplicate([run, timed])), 2)


if __name__ == "__main__":
    unittest.main()


class AlfterWinterwerkstattTests(unittest.TestCase):
    def setUp(self):
        day = "2027-01-04"
        fields = {"city": "Alfter", "title": "Eine Stunde mit Klang – mit Martin Timm", "category_key": "concert"}
        self.bonn = _day(
            day, day + "T19:00+01:00", **fields, source="Bonn.de Events",
            source_id="bonn-de-events", venue="Alanus Hochschule – Campus I, Johannishof",
            venue_address="Johannishof 1, 53347 Alfter", price="frei",
            link="https://www.bonn.de/veranstaltungskalender/veranstaltungen/"
                 "hauptkalender/extern/Eine-Stunde-mit-Klang-mit-Martin-Timm",
        )
        self.bornheim = _day(
            day, day + "T19:00+01:00", day + "T20:00+01:00", **fields, source="Bornheim",
            source_id="bornheim-events", venue="Glashaus auf dem Johannishof",
            venue_address="Johannishof 1, 53347 Alfter",
            link="https://www.bornheim.de/freizeit-tourismus/veranstaltungen/veranstaltungskalender/"
                 "veranstaltung/veranstaltung/eine-stunde-mit-klang-mit-martin-timm",
        )

    def test_prefers_specific_room_and_preserves_fallback(self):
        for order in permutations([self.bonn, self.bornheim]):
            rows = report.deduplicate(list(order))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["source_id"], "bornheim-events")
            self.assertEqual(rows[0]["venue"], self.bornheim["venue"])
            self.assertEqual(rows[0]["end_at"], self.bornheim["end_at"])
            self.assertIn(self.bonn["link"], rows[0]["source_links"])
        self.assertEqual(report.deduplicate([self.bonn])[0]["source_id"], "bonn-de-events")

    def test_other_date_or_clock_does_not_get_reviewed_identity(self):
        for updates in (
            {"date": "2027-01-05", "start_date": "2027-01-05", "end_date": "2027-01-05",
                 "start_at": "2027-01-05T19:00+01:00"},
            {"start_at": "2027-01-04T21:00+01:00", "time": "21:00"},
            {"link": self.bonn["link"] + "-other-edition"},
        ):
            self.assertFalse(duplicate_identity._reviewed_source_conflict_matches(self.bonn | updates, self.bornheim))


class AlfterKraftzeitLectureTests(unittest.TestCase):
    def setUp(self):
        day = "2026-12-28"
        title = "Die Kraftzeit der 12 Heiligen Nächte"
        venue = "Glashaus auf dem Johannishof"
        fields = {"city": "Alfter", "category_key": "talk", "venue": venue}
        self.bonn = _day(
            day, day + "T19:00+01:00", day + "T20:30+01:00",
            **fields, title=title, source="Bonn.de Events", source_id="bonn-de-events",
            link="https://www.bonn.de/veranstaltungskalender/veranstaltungen/hauptkalender/"
                 "extern/Die-Kraftzeit-der-12-Heiligen-Naechte",
        )
        self.bornheim = _day(
            day, "", **fields, title=title + " – Vortrag von Andrea Heidekorn",
            source="Bornheim", source_id="bornheim-events",
            link="https://www.bornheim.de/freizeit-tourismus/veranstaltungen/veranstaltungskalender/"
                 "veranstaltung/veranstaltung/die-kraftzeit-der-12-heiligen-naechte-vortrag-von-andrea-heidekorn",
        )

    def test_keeps_bonn_clock_and_bornheim_provenance(self):
        for order in permutations([self.bonn, self.bornheim]):
            winner, = report.deduplicate(list(order))
            self.assertEqual(winner["source_id"], "bonn-de-events")
            self.assertEqual(winner["start_at"], self.bonn["start_at"])
            self.assertEqual(winner["end_at"], self.bonn["end_at"])
            self.assertIn(self.bornheim["link"], winner["source_links"])
            self.assertIn(event_id(self.bornheim), winner["previous_event_ids"])

    def test_each_listing_survives_alone(self):
        for row in (self.bonn, self.bornheim):
            self.assertEqual(event_id(report.deduplicate([row])[0]), event_id(row))

    def test_does_not_claim_a_different_session_or_url(self):
        for updates in (
            {"date": "2026-12-29", "start_date": "2026-12-29", "end_date": "2026-12-29"},
            {"start_at": "2026-12-28T21:00+01:00", "time": "21:00"},
            {"link": self.bornheim["link"] + "-other-edition"},
        ):
            self.assertFalse(duplicate_identity._reviewed_source_conflict_matches(self.bonn, self.bornheim | updates))


class TuringMatineeTests(unittest.TestCase):
    def test_matinee_folds_into_foyer_without_losing_later_or_standalone_entries(self):
        day = "2027-01-10"
        booking = "https://www.theater-bonn.de/de_DE/programm/turing.1400021?event_date=18020127"
        foyer = _day(day, day + "T11:00+01:00", title="Turing", category_key="stage",
                     source="Theater Bonn", source_id="theater-bonn", venue="Opernhaus Foyer",
                     price="frei", link=booking)
        civic = _day(day, day + "T11:00+01:00", title="Turing", category_key="stage",
                     source="Bonn.de Events", source_id="bonn-de-events", venue="Oper Bonn",
                     link="https://www.bonn.de/veranstaltungskalender/veranstaltungen/"
                          "hauptkalender/theater-bonn/turing")
        premiere = civic | {
            "date": "2027-01-24", "start_date": "2027-01-24", "end_date": "2027-01-24",
            "start_at": "2027-01-24T18:00+01:00", "time": "18:00",
        }
        for order in permutations((foyer, civic, premiere)):
            rows = report.deduplicate([dict(row) for row in order])
            self.assertEqual(len(rows), 2)
            matinee = next(row for row in rows if row["date"] == day)
            self.assertEqual((matinee["venue"], matinee["link"]), ("Opernhaus Foyer", booking))
            self.assertIn(civic["link"], matinee["source_links"])
            self.assertTrue(any(row["date"] == "2027-01-24" for row in rows))
        self.assertEqual(report.deduplicate([dict(civic)])[0]["source_id"], "bonn-de-events")


class AlfterWinterwerkstattTourTests(unittest.TestCase):
    def setUp(self):
        self.shared = {
            "title": "Offener Rundgang durch die Ateliers der Winterwerkstatt Alfter",
            "city": "Alfter",
            "venue": "Alanus Hochschule Alfter",
            "venue_address": "Johannishof 1, 53347 Alfter",
            "date": "2026-12-31",
            "start_date": "2026-12-31",
            "end_date": "2027-01-06",
            "dated_sessions": True,
            "daily_schedule": [
                {"date": day, "start_at": day + "T11:00:00+01:00", "end_at": ""}
                for day in ("2026-12-31", "2027-01-06")
            ],
            "status": "scheduled",
        }
        self.bonn = self.shared | {
            "source": "Bonn.de Events", "source_id": "bonn-de-events", "category_key": "exhibition",
            "price": "Eintritt frei", "score": 0.8,
            "link": "https://www.bonn.de/veranstaltungskalender/veranstaltungen/hauptkalender/"
                    "extern/Offener-Rundgang-durch-die-Ateliers-der-Winterwerkstatt-Alfter",
        }
        self.bornheim = self.shared | {
            "city": "Bornheim", "venue": "Johannishof 1", "venue_address": "53347 Alfter",
            "source": "Bornheim", "source_id": "bornheim-events", "category_key": "outdoor",
            "score": 1.0,
            "link": "https://www.bornheim.de/freizeit-tourismus/veranstaltungen/veranstaltungskalender/"
                    "veranstaltung/veranstaltung/offener-rundgang-durch-die-ateliers-der-winterwerkstatt-alfter",
        }

    def test_canonical_copy_keeps_both_sessions_and_source_links(self):
        for order in permutations((self.bonn, self.bornheim)):
            rows = report.deduplicate(list(order))
            self.assertEqual(len(rows), 1)
            winner = rows[0]
            self.assertEqual(winner["source_id"], "bonn-de-events")
            self.assertEqual(winner["city"], "Alfter")
            self.assertEqual(winner["price"], "Eintritt frei")
            self.assertEqual([s["date"] for s in winner["daily_schedule"]], ["2026-12-31", "2027-01-06"])
            self.assertIn(self.bornheim["link"], winner["source_links"])

    def test_other_schedule_does_not_get_reviewed_identity(self):
        changed = dict(self.bornheim)
        changed["daily_schedule"] = [dict(s) for s in self.bornheim["daily_schedule"]]
        changed["daily_schedule"][1]["start_at"] = "2027-01-06T15:00+01:00"
        self.assertFalse(duplicate_identity._reviewed_source_conflict_matches(self.bonn, changed))
        self.assertFalse(duplicate_identity._reviewed_source_conflict_matches(
            self.bonn, self.bornheim | {"link": self.bornheim["link"] + "-other"}))

    def test_partial_copies_keep_both_dates_and_redirect_in_any_order(self):
        first = self.bonn | {
            "end_date": "2026-12-31", "start_at": "2026-12-31T11:00:00+01:00",
            "dated_sessions": False, "daily_schedule": [],
        }
        second = self.bonn | {"daily_schedule": self.bonn["daily_schedule"][1:]}
        self.assertFalse(duplicate_identity.events_are_duplicates(first, second))
        for order in permutations((first, second, self.bornheim)):
            [winner] = report.deduplicate(list(order))
            self.assertEqual(winner["source_id"], "bornheim-events")
            self.assertEqual(winner["daily_schedule"], self.shared["daily_schedule"])
            self.assertEqual(set(winner["previous_event_ids"]), {
                "offener-rundgang-durch-die-ateliers-der-winterwerkstatt-91a308feb6",
                "offener-rundgang-durch-die-ateliers-der-winterwerkstatt-76119e98ff",
            })

    def test_january_single_day_matches_full_schedule_with_top_level_start(self):
        full = self.bornheim | {"start_at": "2026-12-31T11:00:00+01:00"}
        first = self.bonn | {
            "date": "2026-12-31", "start_date": "2026-12-31", "end_date": "2026-12-31",
            "start_at": "2026-12-31T11:00:00+01:00", "dated_sessions": False, "daily_schedule": [],
        }
        second = self.bonn | {
            "date": "2027-01-06", "start_date": "2027-01-06", "end_date": "2027-01-06",
            "start_at": "2027-01-06T11:00:00+01:00", "dated_sessions": False, "daily_schedule": [],
        }
        self.assertFalse(duplicate_identity.events_are_duplicates(first, second))
        self.assertTrue(duplicate_identity.events_are_duplicates(full, second))
        self.assertTrue(duplicate_identity.events_are_duplicates(second, full))
        for order in permutations((first, second, full)):
            [winner] = report.deduplicate(list(order))
            self.assertEqual(winner["source_id"], "bornheim-events")
            self.assertEqual(winner["daily_schedule"], self.shared["daily_schedule"])
            self.assertIn(self.bonn["link"], winner["source_links"])
        changed = second | {"start_at": "2027-01-06T12:00:00+01:00"}
        self.assertFalse(duplicate_identity._reviewed_source_conflict_matches(full, changed))

    def test_wrong_location_or_offset_is_not_a_reviewed_tour(self):
        for change in ({"venue": "Campus II"}, {"venue_address": "53332 Bornheim"}, {"city": "Bonn"}):
            self.assertFalse(duplicate_identity._reviewed_source_conflict_matches(
                self.bonn, self.bornheim | change))
        slots = [dict(s) for s in self.bornheim["daily_schedule"]]
        slots[0]["start_at"] = "2026-12-31T11:00+02:00"
        self.assertFalse(duplicate_identity._reviewed_source_conflict_matches(
            self.bonn, self.bornheim | {"daily_schedule": slots}))
