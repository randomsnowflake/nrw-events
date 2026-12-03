import unittest

from nrw_events.exhibition_runs import fold_secondary_copies_into_primary, merge_exhibition_opening_days
from nrw_events.identity import assign_event_ids, event_id
from nrw_events.identity_reconciliation import _reconcile_published_ids
from nrw_events.validation import validate_event


def _day(day: str, *, time: str = "14:00–18:00", title: str = "Ausstellung 100 Jahre Bad Godesberg",
         status: str = "scheduled", city: str = "Bonn-Bad Godesberg", **extra):
    return validate_event({
        **extra,
        "status": status,
        "title": title,
        "source": "Bonn.de Events",
        "source_id": "bonn-de-events",
        "start_date": day,
        "time": time,
        "venue": "Haus an der Redoute",
        "city": city,
        "category_key": "exhibition",
        "link": "https://www.bonn.de/ausstellung.php",
        "link_kind": "detail",
        "score": 1.0,
    })


def _offer(day: str, *, time: str = "", **extra):
    """A self-guided tour that bonn.de repeats daily, with a start address but no venue name."""
    return validate_event({
        **extra,
        "status": "scheduled",
        "title": 'Spotlight Secrets Rätseltour "Zurück ins Mittelalter"',
        "source": "Bonn.de Events",
        "source_id": "bonn-de-events",
        "start_date": day,
        "time": time,
        "venue": "",
        "venue_address": "Markt 4, 53111 Bonn",
        "city": "Bonn",
        "category_key": "outdoor",
        "link": "https://www.bonn.de/rätseltour.php",
        "link_kind": "detail",
        "score": 1.0,
    })


def _show(day: str, *, time: str = "19:30–21:00", title: str = "Berühmt - von Markus Barth", source_id: str = "kleines-theater", **extra):
    """One performance of a play; the source lists every evening separately."""
    return validate_event({
        **extra,
        "status": "scheduled",
        "title": title,
        "source": "kleines theater",
        "source_id": source_id,
        "start_date": day,
        "time": time,
        "venue": "Kleines Theater Bad Godesberg",
        "city": "Bonn-Bad Godesberg",
        "category": "theater",
        "category_key": "stage",
        "link": f"https://kleinestheater.eu/event/beruehmt/{day}",
        "link_kind": "detail",
        "score": 1.0,
    })


class ExhibitionRunTests(unittest.TestCase):
    def test_opening_days_become_one_ranged_event_with_stable_id(self):
        days = [_day("2026-10-01"), _day("2026-10-02"), _day("2026-10-04")]
        day_ids = [event_id(day) for day in days]

        published_days = {"events": [{"event_id": identifier} for identifier in day_ids[:2]]}
        [merged] = merge_exhibition_opening_days(days, published_days)

        self.assertEqual((merged.start_date, merged.end_date), ("2026-10-01", "2026-10-04"))
        self.assertEqual([slot["date"] for slot in merged.daily_schedule], ["2026-10-01", "2026-10-02", "2026-10-04"])
        self.assertEqual((merged.time, merged.start_at), ("", ""))
        self.assertEqual(merged.previous_event_ids, day_ids[:2])  # the unpublished day needs no alias
        self.assertFalse(merged.dated_sessions)  # opening hours, not dated sessions

        # Next day: the first date has passed and left the window. The run
        # keeps its start, so the public ID does not move.
        published = assign_event_ids([merged])[0]
        [next_day] = merge_exhibition_opening_days(days[1:], {"events": [published]})
        self.assertEqual(next_day.start_date, "2026-10-01")
        self.assertEqual(event_id(next_day), published["event_id"])

    def test_final_opening_day_keeps_published_run_identity(self):
        for time in ("14:00–18:00", ""):
            with self.subTest(time=time):
                days = [_day("2026-10-01", time=time), _day("2026-10-04", time=time)]
                [published] = assign_event_ids(merge_exhibition_opening_days(days, {}))
                [last_day] = merge_exhibition_opening_days(days[-1:], {"events": [published]})
                self.assertEqual((last_day.start_date, last_day.end_date), ("2026-10-01", "2026-10-04"))
                self.assertEqual(event_id(last_day), published["event_id"])
                self.assertEqual(last_day.all_day, not bool(time))

    def test_new_standalone_day_and_unrelated_old_run_stay_separate(self):
        day = _day("2026-11-01")
        [old] = assign_event_ids(merge_exhibition_opening_days([_day("2026-10-01"), _day("2026-10-02")], {}))
        for previous in ({}, {"events": [old]}):
            self.assertEqual(merge_exhibition_opening_days([day], previous), [day])

    def test_retained_run_absorbs_one_fresh_day(self):
        [run] = merge_exhibition_opening_days([_day("2026-10-01"), _day("2026-10-02")], {})
        [merged] = merge_exhibition_opening_days([run, _day("2026-10-03")], {})
        self.assertEqual((merged.start_date, merged.end_date), ("2026-10-01", "2026-10-03"))
        self.assertEqual(event_id(merged), event_id(run))

    def test_day_labelled_with_the_municipality_joins_the_district_run(self):
        [run] = merge_exhibition_opening_days([_day("2026-10-01"), _day("2026-10-02")], {})
        [merged] = merge_exhibition_opening_days([run, _day("2026-10-03", city="Bonn")], {})
        self.assertEqual((merged.start_date, merged.end_date, merged.city), ("2026-10-01", "2026-10-03", "Bonn-Bad Godesberg"))
        self.assertEqual(event_id(merged), event_id(run))

    def test_performance_availability_follows_each_start_time(self):
        sold = _show("2026-11-26", time="20:00", start_at="2026-11-26T20:00+01:00", availability="SoldOut")
        limited = _show("2026-11-28", time="11:00", start_at="2026-11-28T11:00+01:00", availability="LimitedAvailability")
        later = _show("2026-11-28", time="15:00", start_at="2026-11-28T15:00+01:00")
        [run] = merge_exhibition_opening_days([sold, limited, later], {})
        self.assertEqual(run.availability, "")
        self.assertEqual(
            [(slot["start_at"][11:16], slot.get("availability")) for slot in run.daily_schedule],
            [("20:00", "SoldOut"), ("11:00", "LimitedAvailability"), ("15:00", None)],
        )
        [sold_out_run] = merge_exhibition_opening_days(
            [sold, _show("2026-11-28", time="20:00", start_at="2026-11-28T20:00+01:00", availability="SoldOut")], {},
        )
        self.assertEqual(sold_out_run.availability, "SoldOut")

    def test_tours_and_same_day_sessions_become_dated_sessions(self):
        tours = [_day("2026-10-01", time="15:00–16:00"), _day("2026-10-02", time="15:00–16:00")]
        [tour_run] = merge_exhibition_opening_days(tours, {})
        self.assertEqual((tour_run.dated_sessions, len(tour_run.daily_schedule)), (True, 2))
        # An evening on an opening day is no single opening slot: the times stay dates.
        sessions = [_day("2026-10-01"), _day("2026-10-01", time="18:00–22:00"), _day("2026-10-02")]
        [run] = merge_exhibition_opening_days(sessions, {})
        self.assertEqual(
            [(slot["date"], slot["start_at"][11:16]) for slot in run.daily_schedule],
            [("2026-10-01", "14:00"), ("2026-10-01", "18:00"), ("2026-10-02", "14:00")],
        )
        self.assertTrue(run.dated_sessions)

    def test_retained_run_absorbs_fresh_days_instead_of_colliding(self):
        [run] = merge_exhibition_opening_days([_day("2026-10-01"), _day("2026-10-02")], {})
        [merged] = merge_exhibition_opening_days([run, _day("2026-10-02"), _day("2026-10-03")], {})
        self.assertEqual((merged.start_date, merged.end_date), ("2026-10-01", "2026-10-03"))
        self.assertEqual(event_id(merged), event_id(run))

    def test_untimed_days_and_closing_days_fold_into_an_all_day_run(self):
        days = [_day("2026-10-01", time=""), _day("2026-10-03", time="")]
        closing_day = _day("2026-10-02", time="", status="cancelled")
        after_run = _day("2026-10-09", time="", status="cancelled")
        published = {"events": [{"event_id": event_id(day)} for day in (*days, closing_day)]}

        # A carried-over cancellation can be a plain snapshot record.
        merged, kept = merge_exhibition_opening_days([*days, closing_day.to_dict(), after_run.to_dict()], published)

        self.assertEqual((merged.start_date, merged.end_date, merged.all_day), ("2026-10-01", "2026-10-03", True))
        self.assertEqual(merged.daily_schedule, [])
        self.assertIn(event_id(closing_day), merged.previous_event_ids)
        self.assertEqual(kept, after_run.to_dict())

    def test_mixed_hours_publish_no_partial_schedule(self):
        [merged] = merge_exhibition_opening_days([_day("2026-10-01"), _day("2026-10-02", time="")], {})
        self.assertEqual((merged.daily_schedule, merged.all_day), ([], True))

    def test_day_that_only_names_its_opening_time_joins_the_run(self):
        [run] = merge_exhibition_opening_days([_day("2026-10-03", time=""), _day("2026-10-04", time="")], {})
        opens = _day("2026-10-11", time="12:00", time_note="Sonntag ab 12:00 Uhr")
        [merged] = merge_exhibition_opening_days([run, opens], {"events": [{"event_id": event_id(opens)}]})
        self.assertEqual((merged.start_date, merged.end_date, merged.all_day), ("2026-10-03", "2026-10-11", True))
        self.assertEqual(merged.time_note, "")  # one day's note does not describe the run
        self.assertIn(event_id(opens), merged.previous_event_ids)

        tour = _day("2026-10-11", time="12:00", time_note="Führung um 12:00 Uhr")
        self.assertEqual(merge_exhibition_opening_days([run, tour], {}), [run, tour])

    def test_labelled_final_date_extends_the_run(self):
        final = {"details": {"final_date": "2026-12-20"}}
        [merged] = merge_exhibition_opening_days([_day("2026-10-17", time="", **final), _day("2026-10-18", time="", **final)], {})
        self.assertEqual((merged.start_date, merged.end_date), ("2026-10-17", "2026-12-20"))
        [unchanged] = merge_exhibition_opening_days([_day("2026-10-17", time=""), _day("2026-10-18", time="")], {})
        self.assertEqual(unchanged.end_date, "2026-10-18")

    def test_run_keeps_the_weekly_opening_days(self):
        weekend = {"details": {"final_date": "2026-12-20", "open_weekdays": [5, 6]}}
        [merged] = merge_exhibition_opening_days([_day("2026-10-17", time="", **weekend), _day("2026-10-18", time="", **weekend)], {})
        self.assertEqual(merged.details, {"final_date": "2026-12-20", "open_weekdays": [5, 6]})

    def test_final_date_beyond_timed_days_publishes_an_untimed_range(self):
        # Slots for the listed days only would present every later opening day as closed.
        final = {"details": {"final_date": "2026-12-20"}}
        [merged] = merge_exhibition_opening_days([_day("2026-10-17", **final), _day("2026-10-18", **final)], {})
        self.assertEqual((merged.end_date, merged.daily_schedule, merged.all_day), ("2026-12-20", [], True))

    def test_weekly_hours_keep_a_cancelled_day_closed(self):
        note = "Öffnungszeiten: Mittwoch bis Freitag, 16 bis 19 Uhr"
        days = [_day(day, time="16:00–19:00", time_note=note) for day in ("2026-10-14", "2026-10-16")]
        cancelled = _day("2026-10-15", time="16:00–19:00", time_note=note, status="cancelled")

        [merged] = merge_exhibition_opening_days([*days, cancelled], {})

        self.assertEqual([slot["date"] for slot in merged.daily_schedule], ["2026-10-14", "2026-10-16"])

    def test_labelled_weekly_hours_beat_the_clock_copied_onto_every_repeat(self):
        note = "Öffnungszeiten: Mittwoch bis Freitag, 16 bis 19 Uhr; Samstag bis Sonntag, 14 bis 19 Uhr"
        days = [_day(f"2026-10-{day}", time="16:00–19:00", time_note=note) for day in range(10, 25)]

        [merged] = merge_exhibition_opening_days(days, {})

        hours = {slot["date"]: (slot["start_at"][11:16], slot["end_at"][11:16]) for slot in merged.daily_schedule}
        self.assertEqual((merged.start_date, merged.end_date, merged.time_note), ("2026-10-10", "2026-10-24", note))
        self.assertEqual(hours["2026-10-10"], ("14:00", "19:00"))  # Saturday
        self.assertEqual(hours["2026-10-14"], ("16:00", "19:00"))  # Wednesday
        self.assertNotIn("2026-10-12", hours)  # Monday is closed
        self.assertNotIn("2026-10-13", hours)  # Tuesday is closed
        self.assertEqual(len(hours), 11)

    def test_short_labelled_opening_hours_fold_but_short_tours_do_not(self):
        note = "Öffnungszeiten: Dienstag bis Freitag: 15.00-17.00 Uhr, Sonntag: 11.00-18.00 Uhr"
        days = [_day("2026-10-18", time="11:00–18:00", time_note=note),
                *(_day(f"2026-10-{day}", time="15:00–17:00", time_note=note) for day in range(20, 24))]

        [merged] = merge_exhibition_opening_days(days, {})

        self.assertEqual((merged.start_date, merged.end_date), ("2026-10-18", "2026-10-23"))
        self.assertEqual(len(merged.daily_schedule), 5)
        tours = [_day(day, time="15:00–16:00", time_note=note) for day in ("2026-10-20", "2026-10-21")]
        [tour_run] = merge_exhibition_opening_days(tours, {})
        self.assertTrue(tour_run.dated_sessions)  # tours are dated sessions, not opening days

    def test_daily_untimed_offer_becomes_one_run_and_redirects_its_day_pages(self):
        days = [_offer(f"2026-10-{day}", details={"final_date": "2027-12-31"}) for day in range(18, 30)]
        day_ids = [event_id(day) for day in days]

        [merged] = merge_exhibition_opening_days(days, {"events": [{"event_id": identifier} for identifier in day_ids]})

        self.assertEqual((merged.start_date, merged.end_date, merged.all_day), ("2026-10-18", "2027-12-31", True))
        self.assertEqual(event_id(merged), day_ids[0])  # the first day page becomes the run
        self.assertEqual(merged.previous_event_ids, day_ids)

        # Next import: the window moved one day and a new future day appeared.
        published = assign_event_ids([merged])[0]
        later = [_offer(f"2026-10-{day}", details={"final_date": "2027-12-31"}) for day in range(19, 31)]
        [next_day] = merge_exhibition_opening_days(later, {"events": [published]})
        self.assertEqual(event_id(next_day), published["event_id"])
        self.assertEqual(next_day.start_date, "2026-10-18")

        # The last listed days of a published run stay in it.
        [tail] = merge_exhibition_opening_days(later[-2:], {"events": [published]})
        self.assertEqual(event_id(tail), published["event_id"])

    def test_untimed_days_with_a_gap_or_too_few_become_untimed_sessions(self):
        # An all-day range would present the skipped days as open; untimed slots name the days.
        cases = {
            "too few days": [_offer(f"2026-10-{day}") for day in range(18, 24)],
            "skipped day": [_offer(f"2026-10-{day}") for day in (*range(18, 24), 25, 26)],
        }
        for name, days in cases.items():
            with self.subTest(name):
                [run] = merge_exhibition_opening_days(days, {})
                self.assertEqual([slot["date"] for slot in run.daily_schedule], [day.start_date for day in days])
                self.assertEqual({(slot["start_at"], slot["end_at"]) for slot in run.daily_schedule}, {("", "")})
                self.assertEqual((run.dated_sessions, run.all_day), (True, False))
        # Untimed and timed rows of one title are separate offers.
        mixed = [_offer("2026-10-18"), _offer("2026-10-19", time="10:00–12:00")]
        self.assertEqual(merge_exhibition_opening_days(mixed, {}), mixed)


    def test_stage_run_becomes_one_event_with_its_performances(self):
        shows = [_show("2026-11-02"), _show("2026-11-05", time="19:30", start_at="2026-11-05T19:30+01:00"), _show("2026-11-08", time="15:30–17:00")]
        show_ids = [event_id(show) for show in shows]

        [run] = merge_exhibition_opening_days(shows, {"events": [{"event_id": identifier} for identifier in show_ids]})

        self.assertEqual((run.start_date, run.end_date, run.all_day, run.time), ("2026-11-02", "2026-11-08", False, ""))
        self.assertEqual(
            [(slot["date"], slot["start_at"][11:16], slot["end_at"][11:16]) for slot in run.daily_schedule],
            [("2026-11-02", "19:30", "21:00"), ("2026-11-05", "19:30", ""), ("2026-11-08", "15:30", "17:00")],
        )
        self.assertEqual(run.previous_event_ids, show_ids)
        self.assertTrue(run.dated_sessions)

        # Played performances leave the schedule; the public ID stays.
        published = assign_event_ids([run])[0]
        [later] = merge_exhibition_opening_days([*shows[1:], _show("2026-11-09")], {"events": [published]})
        self.assertEqual(event_id(later), published["event_id"])
        self.assertEqual([slot["date"] for slot in later.daily_schedule], ["2026-11-05", "2026-11-08", "2026-11-09"])
        [retained] = merge_exhibition_opening_days([run, _show("2026-11-09")], {})
        self.assertEqual([slot["date"] for slot in retained.daily_schedule], ["2026-11-09"])

    def test_weekly_meetups_and_timed_daily_offers_become_session_runs(self):
        weekly = [_offer(day, time="16:00–19:00") for day in ("2026-10-23", "2026-10-30", "2026-11-06")]
        rally = [_offer(f"2026-10-{day}", time="08:00–20:00") for day in range(18, 30)]
        for name, rows, dates in (("weekly", weekly, 3), ("daily rally", rally, 12)):
            with self.subTest(name):
                [run] = merge_exhibition_opening_days(rows, {})
                self.assertEqual((run.start_date, run.end_date), (rows[0].start_date, rows[-1].start_date))
                self.assertEqual((len(run.daily_schedule), run.dated_sessions, run.all_day), (dates, True, False))
        # The flag describes a schedule; without one it is dropped.
        self.assertFalse(validate_event({**weekly[0].to_dict(), "dated_sessions": True}).dated_sessions)

    def test_festival_listed_once_per_day_becomes_one_run_redirecting_its_day_pages(self):
        # Troisdorf's ICS lists its Street Food Festival 16.–18.10.2026 as three VEVENTs;
        # imported before session runs existed, they became three competing detail pages.
        days = [
            validate_event({
                "status": "scheduled", "title": "Street Food Festival", "source": "Troisdorf", "source_id": "troisdorf",
                "start_date": day, "time": time, "venue": "Fußgängerzone Troisdorf", "city": "Troisdorf", "category_key": "food",
                "link": f"https://www.troisdorf.de/de/kalender/startseite/allgemeine-veranstaltungen/2026/oktober/{day}-street-food-festival/",
                "link_kind": "detail", "score": 0.95,
            })
            for day, time in (("2026-10-16", "17:00–22:00"), ("2026-10-17", "15:00–22:00"), ("2026-10-18", "12:00–19:00"))
        ]
        day_ids = ["street-food-festival-e6e4e35943", "street-food-festival-dec8741b34", "street-food-festival-5f7db16201"]
        self.assertEqual([event_id(day) for day in days], day_ids)

        [run] = merge_exhibition_opening_days(days, {"events": [{"event_id": identifier} for identifier in day_ids]})

        self.assertEqual((run.start_date, run.end_date, run.dated_sessions), ("2026-10-16", "2026-10-18", True))
        self.assertEqual(
            [(slot["start_at"][:16], slot["end_at"][11:16]) for slot in run.daily_schedule],
            [("2026-10-16T17:00", "22:00"), ("2026-10-17T15:00", "22:00"), ("2026-10-18T12:00", "19:00")],
        )
        self.assertEqual(run.previous_event_ids, day_ids)
        self.assertEqual(len(run.source_links), 3)

    def test_exhibition_tours_become_session_runs_without_the_exhibition_end(self):
        final = {"details": {"final_date": "2026-12-20"}}
        tours = [_day(day, time="15:00–16:00", title="Führung durch die Ausstellung", **final) for day in ("2026-10-04", "2026-10-11", "2026-10-18")]
        [run] = merge_exhibition_opening_days(tours, {})
        self.assertEqual((run.end_date, len(run.daily_schedule), run.dated_sessions), ("2026-10-18", 3, True))

    def test_run_prefers_a_summary_that_names_no_date(self):
        rows = [
            _offer("2026-10-23", time="16:00–19:00", ai_summary="Am 23. Oktober öffnet das Repair-Café."),
            _offer("2026-10-30", time="16:00–19:00", ai_summary="Im Repair-Café reparieren Ehrenamtliche Geräte."),
            _offer("2026-11-06", time="16:00–19:00", ai_summary="Am 6. November öffnet das Repair-Café."),
        ]
        [run] = merge_exhibition_opening_days(rows, {})
        self.assertEqual(run.ai_summary, "Im Repair-Café reparieren Ehrenamtliche Geräte.")

    def test_two_performances_and_two_shows_a_day_become_one_run(self):
        [pair] = merge_exhibition_opening_days([_show("2026-11-02"), _show("2026-11-03")], {})
        self.assertEqual(len(pair.daily_schedule), 2)
        [run] = merge_exhibition_opening_days([_show("2026-11-02"), _show("2026-11-02", time="15:00–16:30"), _show("2026-11-03")], {})
        self.assertEqual(
            [(slot["date"], slot["start_at"][11:16]) for slot in run.daily_schedule],
            [("2026-11-02", "15:00"), ("2026-11-02", "19:30"), ("2026-11-03", "19:30")],
        )

    def test_curated_and_sparse_stage_dates_keep_their_pages(self):
        cases = {
            "gap over two weeks": [_show(day) for day in ("2026-11-02", "2026-11-03", "2026-11-20")],
            "curated per date": [_show(day, title="Die Zauberflöte", source_id="theater-bonn") for day in ("2026-11-02", "2026-11-03", "2026-11-05")],
        }
        for name, shows in cases.items():
            with self.subTest(name):
                self.assertEqual(merge_exhibition_opening_days(shows, {}), shows)


class ListedTwiceTests(unittest.TestCase):
    """Brühl lists its market as 06.-08.11. and once more as the Friday alone."""

    HOURS = "Geöffnet ist der Markt Fr 14-19 Uhr; Sa/So 11-19 Uhr. Dazu verkaufsoffener Sonntag von 13 bis 18 Uhr."

    def _market(self, start, end, time, *, title="Martinsmarkt (06.-08.11.)", link="range"):
        return validate_event({
            "status": "scheduled", "title": title, "source": "SiteKit regional", "source_id": "sitekit-bruehl",
            "start_date": start, "end_date": end, "time": time, "venue": "Brühler Innenstadt", "city": "Brühl",
            "category_key": "market", "link": f"https://www.bruehl.de/{link}.php", "link_kind": "detail",
            "score": 1.0, "description": self.HOURS, "description_source": "scraped",
            "identity_venue": "", "identity_venue_locked": True,
        })

    def test_day_inside_the_range_becomes_a_redirect_with_the_run_hours(self):
        run = self._market("2026-11-06", "2026-11-08", "")
        day = self._market("2026-11-06", "2026-11-06", "14:00–19:00", link="friday")

        merged = merge_exhibition_opening_days([run, day], {})

        self.assertEqual([event.start_date for event in merged], ["2026-11-06"])
        self.assertEqual(merged[0].end_date, "2026-11-08")
        self.assertEqual(merged[0].previous_event_ids, [event_id(day)])
        self.assertEqual(
            [(slot["date"], slot["start_at"][11:16], slot["end_at"][11:16]) for slot in merged[0].daily_schedule],
            [("2026-11-06", "14:00", "19:00"), ("2026-11-07", "11:00", "19:00"), ("2026-11-08", "11:00", "19:00")],
        )

    def test_other_offers_keep_their_pages(self):
        run = self._market("2026-11-06", "2026-11-08", "")
        for name, other in {
            "outside the range": self._market("2026-11-09", "2026-11-09", "14:00–19:00", link="later"),
            "other title": self._market("2026-11-06", "2026-11-06", "14:00–19:00", title="Laternenbasteln", link="basteln"),
        }.items():
            with self.subTest(name):
                self.assertEqual(len(merge_exhibition_opening_days([run, other], {})), 2)

    def test_prose_hours_ignore_a_hotline_in_brackets(self):
        event = validate_event({
            "status": "scheduled", "title": "Familienführung", "source": "Museum", "source_id": "museum",
            "start_date": "2026-11-02", "end_date": "2026-11-20", "venue": "Museum", "city": "Bonn",
            "category_key": "exhibition", "link": "https://example.test/f", "link_kind": "detail", "score": 1.0,
            "description": "Anmeldung: 0228 123 (Di, Do, Fr 10–13 Uhr) oder per E-Mail.", "description_source": "scraped",
        })
        self.assertEqual(event.daily_schedule, [])


if __name__ == "__main__":
    unittest.main()


def _listing(source: str, source_id: str, start: str, end: str = "", *, time: str = "", title: str = "Radio 350 Hertz",
             category_key: str = "stage", venue: str = "Theater Marabu"):
    return validate_event({
        "status": "scheduled",
        "title": title,
        "source": source,
        "source_id": source_id,
        "start_date": start,
        "end_date": end or start,
        "time": time,
        "start_at": f"{start}T{time[:5]}+01:00" if time else "",
        "venue": venue,
        "city": "Bonn-Beuel",
        "category_key": category_key,
        "link": f"https://example.org/{source_id}/{start}",
        "link_kind": "detail",
        "score": 1.0,
    })


class FoldSecondaryCopiesTests(unittest.TestCase):
    def test_aggregator_day_inside_organiser_run_redirects_to_it(self):
        run = _listing("Theater Marabu", "theater-marabu", "2026-11-08", "2026-11-11")
        copy = _listing("Bonn.de Events", "bonn-de-events", "2026-11-10", time="10:00–11:00")

        [kept] = fold_secondary_copies_into_primary([copy, run])

        self.assertEqual(kept.source_id, "theater-marabu")
        self.assertIn(event_id(copy), kept.previous_event_ids)

    def test_organiser_tours_stay_beside_aggregator_exhibition_run(self):
        exhibition = _listing("Bonn.de Events", "bonn-de-events", "2026-10-15", "2028-06-11",
                              title="Kraftfelder", category_key="exhibition")
        tour = _listing("Kunstmuseum Bonn", "kunstmuseum-bonn", "2026-11-14", time="11:15",
                        title="Kraftfelder", category_key="exhibition")

        self.assertEqual(len(fold_secondary_copies_into_primary([exhibition, tour])), 2)
        # Also when the museum's own tours are its venue's programme.
        own_tour = validate_event({**tour.to_dict(), "venue_id": "kunstmuseum-bonn", "venue": "Kunstmuseum Bonn"})
        own_exhibition = validate_event({**exhibition.to_dict(), "venue_id": "kunstmuseum-bonn", "venue": "Kunstmuseum Bonn"})
        self.assertEqual(len(fold_secondary_copies_into_primary([own_exhibition, own_tour])), 2)

    def test_same_day_with_other_clock_time_is_another_session(self):
        primary = _listing("Theater Marabu", "theater-marabu", "2026-11-10", time="15:00")
        copy = _listing("Bonn.de Events", "bonn-de-events", "2026-11-10", time="10:00")

        self.assertEqual(len(fold_secondary_copies_into_primary([primary, copy])), 2)

    def test_other_venue_or_dates_outside_the_run_stay(self):
        run = _listing("Theater Marabu", "theater-marabu", "2026-11-08", "2026-11-11")
        later = _listing("Bonn.de Events", "bonn-de-events", "2026-11-30")
        elsewhere = _listing("Bonn.de Events", "bonn-de-events", "2026-11-10", venue="Junges Theater Bonn")

        self.assertEqual(len(fold_secondary_copies_into_primary([run, later, elsewhere])), 3)

    def test_three_ranks_fold_the_same_whatever_the_input_order(self):
        organiser = _listing("Theater Marabu", "theater-marabu", "2026-11-10", time="15:00")
        civic = _listing("Bonn.de Events", "bonn-de-events", "2026-11-10")
        other_session = _listing("Bonn.jetzt", "bonn-jetzt", "2026-11-10", time="10:00")

        for events in ([other_session, civic, organiser], [organiser, civic, other_session]):
            kept = fold_secondary_copies_into_primary(events)
            # The 10:00 session must not vanish by folding into the civic copy that then folds away.
            self.assertEqual(sorted(event.source_id for event in kept), ["bonn-jetzt", "theater-marabu"])
            self.assertIn(event_id(civic), next(e for e in kept if e.source_id == "theater-marabu").previous_event_ids)

    def test_unregistered_aggregator_venue_name_still_matches(self):
        garden = validate_event({**_listing("Botanische Gärten Bonn", "botanische-gaerten-bonn", "2026-11-14",
                                            time="15:00", title="Was Blätter alles können").to_dict(),
                                 "venue": "Botanische Gärten Bonn", "venue_id": "botanische-gaerten-bonn", "city": "Bonn"})
        copy = validate_event({**_listing("Bonn.de Events", "bonn-de-events", "2026-11-14",
                                          title="Was Blätter alles können").to_dict(),
                               "venue": "Botanische Gärten der Universität Bonn", "venue_id": "", "city": "Bonn"})

        [kept] = fold_secondary_copies_into_primary([copy, garden])

        self.assertEqual(kept.source_id, "botanische-gaerten-bonn")


def _sessions(source: str, source_id: str, slots: list[tuple[str, str, str]], *, title: str, venue: str,
              city: str, category_key: str = "concert"):
    """A run whose dated sessions the source lists, each as (date, start, end)."""
    schedule = [{"date": day, "start_at": f"{day}T{start}:00+01:00", "end_at": f"{day}T{end}:00+01:00"}
                for day, start, end in slots]
    return validate_event({
        "status": "scheduled", "title": title, "source": source, "source_id": source_id,
        "start_date": slots[0][0], "end_date": slots[-1][0], "time": "", "venue": venue, "city": city,
        "category_key": category_key, "link": f"https://example.org/{source_id}", "link_kind": "detail",
        "score": 1.0, "daily_schedule": schedule, "dated_sessions": True,
    })


class FoldSecondaryDatesTests(unittest.TestCase):
    def test_opera_runs_with_different_anchors_share_the_same_remaining_performance(self):
        title = "Das Mädchen aus dem goldenen Westen"
        slots = [("2026-12-04", "19:30", "22:15")]
        primary = _sessions("Theater Bonn", "theater-bonn", slots, title=title, venue="Opernhaus", city="Bonn")
        primary = validate_event({**primary.to_dict(), "start_date": "2026-11-26", "daily_schedule": [
            {**primary.daily_schedule[0], "end_at": "", "availability": "SoldOut"},
        ]})
        copy = _sessions("Bonn.de Events", "bonn-de-events", slots, title=title, venue="Oper Bonn", city="Bonn")
        copy = validate_event({**copy.to_dict(), "start_date": "2026-11-21"})

        [kept] = fold_secondary_copies_into_primary([copy, primary])

        self.assertEqual(event_id(kept), event_id(primary))
        self.assertIn(event_id(copy), kept.previous_event_ids)
        self.assertEqual(kept.daily_schedule, [{**copy.daily_schedule[0], "availability": "SoldOut"}])
        later = validate_event({**copy.to_dict(), "daily_schedule": [
            {**copy.daily_schedule[0], "start_at": "2026-12-04T20:00+01:00"},
        ]})
        self.assertEqual(fold_secondary_copies_into_primary([later, primary]), [later, primary])

        [refreshed] = _reconcile_published_ids([primary], {"events": [
            {**copy.to_dict(), "event_id": event_id(copy)}, {**later.to_dict(), "event_id": "different-performance"},
        ]})
        self.assertIn(event_id(copy), refreshed.get("previous_event_ids"))
        self.assertNotIn("different-performance", refreshed.get("previous_event_ids"))

    def test_opera_run_keeps_anchor_from_before_the_venue_alias(self):
        title = "Jesus Christ Superstar"
        prior = _sessions("Theater Bonn", "theater-bonn", [("2026-12-05", "19:30", "22:00")],
                          title=title, venue="Oper Bonn", city="Bonn")
        legacy = {**prior.to_dict(), "venue": "Opernhaus", "venue_id": "", "start_date": "2026-11-27"}
        row = _listing("Theater Bonn", "theater-bonn", "2026-12-05", time="19:30", title=title, venue="Opernhaus")

        [kept] = merge_exhibition_opening_days([row], {"events": [legacy]})

        self.assertEqual(kept.start_date, "2026-11-27")
        self.assertEqual([slot["date"] for slot in kept.daily_schedule], ["2026-12-05"])

    def test_date_in_a_gap_of_the_organisers_schedule_folds_without_adding_it(self):
        marabu = [_listing("Theater Marabu", "theater-marabu", day, time="10:00")
                  for day in ("2026-11-09", "2026-11-11", "2026-12-17")]
        copy = _listing("Bonn.de Events", "bonn-de-events", "2026-11-10", time="10:00–11:00")

        kept = fold_secondary_copies_into_primary([*marabu, copy])

        self.assertEqual([event.start_date for event in kept], ["2026-11-09", "2026-11-11", "2026-12-17"])
        self.assertIn(event_id(copy), kept[0].previous_event_ids)

    def test_date_near_a_venues_own_programme_folds_without_adding_it(self):
        marabu = _listing("Theater Marabu", "theater-marabu", "2026-11-21", time="15:00", title="Summ & Brumm")
        copy = _listing("Bonn.de Events", "bonn-de-events", "2026-11-07", time="15:00", title="Summ & Brumm")

        [kept] = fold_secondary_copies_into_primary([copy, marabu])

        self.assertEqual((kept.start_date, kept.end_date), ("2026-11-21", "2026-11-21"))
        self.assertIn(event_id(copy), kept.previous_event_ids)

    def test_multi_stage_organiser_programme_is_complete_too(self):
        werther = validate_event({**_listing("Theater Bonn", "theater-bonn", "2026-11-14", time="19:30",
                                             title="Die Leiden des jungen Werther",
                                             venue="Schauspielhaus Bad Godesberg").to_dict(), "venue_id": "schauspielhaus"})
        copy = validate_event({**_listing("Bonn.de Events", "bonn-de-events", "2026-11-12", time="19:30",
                                          title="Die Leiden des jungen Werther",
                                          venue="Schauspielhaus Bad Godesberg").to_dict(), "venue_id": "schauspielhaus"})

        [kept] = fold_secondary_copies_into_primary([copy, werther])

        self.assertEqual((kept.start_date, kept.end_date), ("2026-11-14", "2026-11-14"))
        self.assertIn(event_id(copy), kept.previous_event_ids)

    def test_date_before_a_calendars_sessions_extends_them_under_the_same_url(self):
        title, venue = "Ins Bewußtsein singen! Kennenlernabend", "Studio Schatzinsel"
        calendar = _sessions("ionas4 regional", "ionas4-bad-honnef",
                             [("2026-11-12", "19:00", "21:00"), ("2026-11-26", "19:00", "21:00")],
                             title=title, venue=venue, city="Bad Honnef")
        copy = _sessions("Bonn.de Events", "bonn-de-events", [("2026-11-10", "19:00", "21:00")],
                         title=title, venue=venue, city="Bad Honnef")

        [kept] = fold_secondary_copies_into_primary([copy, calendar])

        self.assertEqual(event_id(kept), event_id(calendar))
        self.assertEqual((kept.start_date, kept.end_date), ("2026-11-10", "2026-11-26"))
        self.assertEqual([slot["date"] for slot in kept.daily_schedule], ["2026-11-10", "2026-11-12", "2026-11-26"])
        self.assertIn(event_id(copy), kept.previous_event_ids)

    def test_aggregator_run_with_identical_sessions_at_a_misfiled_venue_redirects(self):
        slots = [("2026-11-27", "10:00", "12:30"), ("2026-11-27", "19:30", "22:30"), ("2026-12-12", "19:30", "22:30")]
        jtb = _sessions("Junges Theater Bonn", "junges-theater-bonn", slots,
                        title="Dear Evan Hansen", venue="Junges Theater Bonn", city="Bonn-Beuel", category_key="stage")
        copy = _sessions("Bonn.de Events", "bonn-de-events", slots,
                         title="Dear Evan Hansen", venue="Oper Bonn", city="Bonn", category_key="stage")

        [kept] = fold_secondary_copies_into_primary([copy, jtb])

        self.assertEqual(event_id(kept), event_id(jtb))
        self.assertEqual(kept.venue, "Junges Theater Bonn")
        self.assertIn(event_id(copy), kept.previous_event_ids)
        # One differing clock time is another production, not a misfiled venue.
        other = _sessions("Bonn.de Events", "bonn-de-events", [*slots[:2], ("2026-12-12", "18:00", "21:00")],
                          title="Dear Evan Hansen", venue="Oper Bonn", city="Bonn", category_key="stage")
        self.assertEqual(len(fold_secondary_copies_into_primary([other, jtb])), 2)
        # Stage runs retained from before ``dated_sessions`` existed still fold.
        nightly = [("2026-11-27", "19:30", "22:30"), ("2026-11-28", "19:30", "22:30"), ("2026-12-12", "19:30", "22:30")]
        legacy = [validate_event({**event.to_dict(), "category_key": "stage", "category_label": "Theater & Bühne",
                                  "dated_sessions": False})
                  for event in (_sessions("Bonn.de Events", "bonn-de-events", nightly, title="Dear Evan Hansen",
                                          venue="Oper Bonn", city="Bonn"),
                                _sessions("Junges Theater Bonn", "junges-theater-bonn", nightly, title="Dear Evan Hansen",
                                          venue="Junges Theater Bonn", city="Bonn-Beuel"))]
        self.assertEqual(len(fold_secondary_copies_into_primary(legacy)), 1)

    def test_matching_opening_hours_do_not_fold_exhibitions_at_different_venues(self):
        slots = [("2026-11-27", "10:00", "17:00"), ("2026-11-28", "10:00", "17:00")]
        primary = _sessions("LVR-LandesMuseum Bonn", "lvr-landesmuseum-bonn", slots,
                            title="Jahresausstellung", venue="LVR-LandesMuseum Bonn", city="Bonn",
                            category_key="exhibition")
        copy = _sessions("Bonn.de Events", "bonn-de-events", slots,
                         title="Jahresausstellung", venue="Stadtmuseum Bonn", city="Bonn",
                         category_key="exhibition")
        exhibitions = [validate_event({**event.to_dict(), "dated_sessions": False}) for event in (primary, copy)]
        self.assertEqual(fold_secondary_copies_into_primary(exhibitions), exhibitions)

    def test_aggregator_run_around_the_listed_day_adds_its_other_days(self):
        day = validate_event({
            "status": "scheduled", "title": "Flatland", "source": "Siegburg", "source_id": "siegburg",
            "start_date": "2026-11-07", "time": "14:00–22:00", "start_at": "2026-11-07T14:00+01:00",
            "end_at": "2026-11-07T22:00+01:00", "venue": "Künstlerischer Projektraum", "city": "Siegburg",
            "venue_address": "Kaiserstraße 130, 53721 Siegburg",
            "category_key": "concert", "link": "https://events.siegburg.de/flatland", "link_kind": "detail",
            "score": 1.0,
        })
        run = validate_event({**_sessions(
            "Bonn.de Events", "bonn-de-events", [("2026-11-06", "19:00", "21:00"), ("2026-11-08", "14:00", "18:00")],
            title="Flatland", venue="Projektraum für zeitgenössische Kunst", city="Siegburg",
        ).to_dict(), "venue_address": "Kaiserstraße 130, 53721 Siegburg"})

        [kept] = fold_secondary_copies_into_primary([run, day])

        self.assertEqual(event_id(kept), event_id(day))
        self.assertEqual([slot["date"] for slot in kept.daily_schedule], ["2026-11-06", "2026-11-07", "2026-11-08"])
