"""Owning implementation of duplicate identity; core is a compatibility facade."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from datetime import date, datetime, timedelta
from difflib import SequenceMatcher
from typing import Any
from urllib import parse as urlparse

from . import common, performance
from . import dedup_rules as _impl_dedup_rules
from .normalization import comparison_text

_TELEKOM_MARKET_PUBLISHERS = {
    "grote-hiller": (
        "bonnmaedelsflohmarktimtelekomdome",
        "https://www.grote-hiller.de/unsere-maerkte/bonn-maedelsflohmarkt-im-telekom-dome",
    ),
    "bonn-de-events": (
        "1maedelsflohmarktmitkinderspielzeugimtelekomdomeinbonn",
        "https://www.bonn.de/veranstaltungskalender/veranstaltungen/hauptkalender/extern/1.Maedelsflohmarkt-mit-Kinderspielzeug-im-TelekomDome-in-Bonn.php",
    ),
}



_MOEHNE_PUBLISHERS = {
    "2027-01-09": (
        "stadtrundgangmoehneverzaellaufdenspurenderweiberfastnacht",
        "https://karneval-in-bonn.de/aktuell/termine/49d29df7-fc91-4fe8-b1d5-66fa4f6327f0",
    ),
    "2027-01-16": (
        "stadtrundgangmoehneverzaellaufdenspurenderweiberfastnachtmitempfangderwaescherprinzessin",
        "https://karneval-in-bonn.de/aktuell/termine/a78c03a4-885f-4c98-85c6-e29bd871d59f",
    ),
}

def normalize_title(title: str) -> str:
    """Aggressively normalize a title for near-duplicate comparison."""
    t = (title or "").casefold().strip()
    t = re.sub(
        r"^\s*[-–—:()]*\s*(?:abgesagt|entfällt|entfaellt|fällt\s+aus|"
        r"faellt\s+aus)\s*[-–—:()]*\s*",
        "",
        t,
    )
    t = re.sub(
        r"^(?:(?:ausstellung|exhibition|konzert|concert)\b[:\s]*|"
        r"kostenloser\s+eintritt\b[:\s]*|eintritt\s+frei\b[:\s]*|tickets?\s+für\s+)",
        "",
        t,
    )
    t = re.sub(
        r"\bfloh\s*[-/&]?\s*und\s+trödelmarkt\s+am\b",
        "flohmarkt ",
        t,
    )
    # "A & B" and "A und B" are one title across calendars; "R&B" stays a word.
    return comparison_text(re.sub(r"\s&\s", " und ", t), separator="")


def _normalized_link_key(link: str) -> str:
    """Normalize equivalent web URLs for reuse counting, preserving app routes."""
    parsed = urlparse.urlsplit(link or "")
    if parsed.scheme.casefold() not in {"http", "https"} or not parsed.hostname:
        return link
    netloc = parsed.netloc.casefold()
    default_port = ":80" if parsed.scheme.casefold() == "http" else ":443"
    if netloc.endswith(default_port):
        netloc = netloc.rsplit(":", 1)[0]
    path = parsed.path.rstrip("/") or "/"
    if netloc == "www.bonn.de" and path.startswith("/veranstaltungskalender/veranstaltungen/hauptkalender/"):
        # Bonn's old event detail routes redirect to the same path without .php.
        path = path.removesuffix(".php")
    # Fragments are significant: ticket shops commonly put event routes after '#'.
    return urlparse.urlunsplit(("https", netloc, path, parsed.query, parsed.fragment))


def _link_route_depth(link: str) -> int:
    """Count concrete path/query components without guessing from URL length."""
    parsed = urlparse.urlsplit(link or "")
    path_parts = [part for part in parsed.path.split("/") if part]
    query_parts = urlparse.parse_qsl(parsed.query, keep_blank_values=True)
    fragment = urlparse.urlsplit(parsed.fragment)
    fragment_parts = [part for part in fragment.path.split("/") if part]
    fragment_query_parts = urlparse.parse_qsl(
        fragment.query, keep_blank_values=True,
    )
    return len(path_parts) + len(query_parts) + len(fragment_parts) + len(fragment_query_parts)


def _dedup_key(ev: Mapping[str, Any]) -> str:
    """Occurrence key: recurring appointments on different dates must survive."""
    norm = normalize_title(ev.get("title", ""))
    city = _normalized_city(ev.get("city", ""))
    start_date = ev.get("start_date") or (ev.get("date", "") or "").split("–", 1)[0]
    return "|".join((norm, city, str(start_date)))


def _occurrence_date_keys(event: Mapping[str, Any]) -> tuple[str, ...]:
    """Return bounded daily/coarse keys so overlapping runs share a bucket."""
    bounds = _date_bounds(event)
    if not bounds:
        raw = event.get("start_date") or (event.get("date", "") or "").split("–", 1)[0]
        return (str(raw),)
    start, end = bounds
    span_days = (end - start).days + 1
    # Every interval gets coarse century buckets. They let a short occurrence
    # enter the candidate set of a pathological multi-year range without
    # materializing every covered calendar day. The exact duplicate predicate
    # still decides whether the coarse candidate really overlaps.
    coarse = tuple(
        f"century:{century}"
        for century in range((start.year - 1) // 100, (end.year - 1) // 100 + 1)
    )
    if span_days > 92:
        return coarse
    daily = tuple(
        (start + timedelta(days=offset)).isoformat()
        for offset in range(span_days)
    )
    return (*daily, *coarse)


def _normalized_city(value: str) -> str:
    city = comparison_text(re.sub(r"\s*\([^)]*\)\s*$", "", value or ""))
    if city.startswith("bonn ") or city in {"bad godesberg", "rheinaue", "poppelsdorf"}:
        return "bonn"
    if city.startswith("koeln "):
        return "koeln"
    return city


def _same_explicit_start(left: str | None, right: str | None) -> bool:
    """Compare equivalent ISO timestamps independent of seconds formatting."""
    if left == right:
        return True
    if left is None or right is None:
        return False
    try:
        return datetime.fromisoformat(left.replace("Z", "+00:00")) == datetime.fromisoformat(
            right.replace("Z", "+00:00")
        )
    except ValueError:
        return False


# First-party performer calendars and the marker other listings use for them.
_PERFORMER_SOURCE_TITLE_MARKERS = {"wave-of-joy": "wave of joy"}


def _performer_appearance_matches(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    """Match another calendar's listing of a performer's own dated appearance.

    Wave of Joy lists "Jubiläumskonzert 30 Jahre Wave of Joy"; bonn.de and
    Beuel.net retitle the same evening ("Konzert mit Wave Of Joy"). A listing
    naming the performer on the same day at the same venue or minute is that
    appearance, whatever the editorial title.
    """
    for own, other in ((left, right), (right, left)):
        marker = _PERFORMER_SOURCE_TITLE_MARKERS.get(str(own.get("source_id") or ""))
        if (
            marker
            and other.get("source_id") != own.get("source_id")
            and marker in comparison_text(str(other.get("title") or ""))
            and _date_bounds(own) == _date_bounds(other)
            and (
                _venue_heads_overlap(own, other)
                or (bool(own.get("start_at") and other.get("start_at"))
                    and _same_explicit_start(own.get("start_at"), other.get("start_at")))
            )
        ):
            return True
    return False


def _medical_history_walk_priority(event: Mapping[str, Any]) -> int:
    if (
        str(event.get("start_date") or event.get("date") or "")[:10] != "2027-01-07"
        or _date_bounds(event) != (date(2027, 1, 7), date(2027, 1, 7))
        or not _same_explicit_start(str(event.get("start_at") or ""), "2027-01-07T17:30+01:00")
    ):
        return 0
    key = (str(event.get("source_id") or ""), _normalized_link_key(event.get("link", "")))
    return _impl_dedup_rules._BONN_MEDICAL_HISTORY_WALK_PUBLISHERS.get(key, 0)


def _reviewed_occurrence_alias_family(event: Mapping[str, Any]) -> str:
    """Return a source-backed identity for a reviewed civic calendar mismatch."""
    city = _normalized_city(event.get("city", ""))
    # Bornheim uses the calendar city even when its address says Alfter.
    # Limit that exception to this pair; Bonn puts the campus in the address.
    if city in {"alfter", "bornheim"}:
        source = str(event.get("source_id") or "")
        link = _normalized_link_key(event.get("link", ""))
        address = comparison_text(event.get("venue_address") or "")
        # The organizer confirms two public tours at Johannishof. A civic
        # copy can carry both dates, one dated slot in the run, or a single day.
        tour_link = {
            "bonn-de-events": "https://www.bonn.de/veranstaltungskalender/veranstaltungen/hauptkalender/"
                              "extern/Offener-Rundgang-durch-die-Ateliers-der-Winterwerkstatt-Alfter",
            "bornheim-events": "https://www.bornheim.de/freizeit-tourismus/veranstaltungen/"
                               "veranstaltungskalender/veranstaltung/veranstaltung/"
                               "offener-rundgang-durch-die-ateliers-der-winterwerkstatt-alfter",
        }.get(source)
        tour_days = {"2026-12-31", "2027-01-06"}
        tour_bounds = (date(2026, 12, 31), date(2027, 1, 6))
        bounds = _date_bounds(event)
        slots = event.get("daily_schedule") or []
        if (
            tour_link and (link == tour_link or (source == "bornheim-events" and link == tour_link + "-1"))
            and (city == "alfter" or (source == "bornheim-events" and address == "53347 alfter"))
            and normalize_title(event.get("title", "")) == "offenerrundgangdurchdieateliersderwinterwerkstattalfter"
            and (
                (bounds == tour_bounds and event.get("dated_sessions") and 1 <= len(slots) <= 2
                 and len({slot.get("date") for slot in slots}) == len(slots)
                 and all(
                     (day := slot.get("date")) in tour_days
                     and _same_explicit_start(slot.get("start_at"), f"{day}T11:00+01:00")
                     for slot in slots
                 ))
                or (not slots and bounds and bounds[0] == bounds[1]
                    and bounds[0].isoformat() in tour_days
                    and _same_explicit_start(event.get("start_at"), f"{bounds[0]}T11:00+01:00"))
            )
            and "johannishof" in (_venue_comparison_text(event) + " " + address).split()
        ):
            return "alfter-winterwerkstatt-tours-2026-27"
    if city == "alfter":
        # Both municipal calendars describe the same evening in the organizer's
        # Winterwerkstatt programme. Bornheim identifies the room, not just campus.
        source = str(event.get("source_id") or "")
        link = _normalized_link_key(event.get("link", ""))
        alfter_link = {
            "bonn-de-events": "https://www.bonn.de/veranstaltungskalender/veranstaltungen/hauptkalender/"
                              "extern/Eine-Stunde-mit-Klang-mit-Martin-Timm",
            "bornheim-events": "https://www.bornheim.de/freizeit-tourismus/veranstaltungen/"
                               "veranstaltungskalender/veranstaltung/veranstaltung/eine-stunde-mit-klang-mit-martin-timm",
        }.get(source)
        if (
            alfter_link
            and link == alfter_link
            and normalize_title(event.get("title", "")) == "einestundemitklangmitmartintimm"
            and _date_bounds(event) == (date(2027, 1, 4), date(2027, 1, 4))
            and _same_explicit_start(str(event.get("start_at") or ""), "2027-01-04T19:00+01:00")
        ):
            return "alfter-martin-timm-2027-01-04"
        # One Andrea Heidekorn lecture on the organizer's programme. Bonn
        # supplies the verified clock; the Bornheim copy may omit it.
        lecture_publisher = {
            "bonn-de-events": (
                "https://www.bonn.de/veranstaltungskalender/veranstaltungen/hauptkalender/"
                "extern/Die-Kraftzeit-der-12-Heiligen-Naechte",
                "diekraftzeitder12heiligennaechte",
            ),
            "bornheim-events": (
                "https://www.bornheim.de/freizeit-tourismus/veranstaltungen/veranstaltungskalender/"
                "veranstaltung/veranstaltung/die-kraftzeit-der-12-heiligen-naechte-vortrag-von-andrea-heidekorn",
                "diekraftzeitder12heiligennaechtevortragvonandreaheidekorn",
            ),
        }.get(source)
        lecture_start = str(event.get("start_at") or "")
        if (
            lecture_publisher == (link, normalize_title(event.get("title", "")))
            and _date_bounds(event) == (date(2026, 12, 28), date(2026, 12, 28))
            and (
                _same_explicit_start(lecture_start, "2026-12-28T19:00+01:00")
                or (source == "bornheim-events" and not lecture_start and not event.get("time"))
            )
        ):
            return "alfter-kraftzeit-2026-12-28"
    if city != "bonn":
        return ""
    source = " ".join(str(event.get("source") or "").casefold().split())
    source_id = str(event.get("source_id") or "").strip()
    title = normalize_title(event.get("title", ""))
    venue = _venue_comparison_text(event)
    # Reviewed 2026-12-28: Bonn Information organizes the same two 12–14h
    # Möhneverzäll walks the carnival committee advertises at Rathaus Beuel.
    # The published addresses name different sides of the Rathaus; the city
    # also supplies the authoritative duration. Keep each bookable day separate.
    day = str(event.get("start_date") or event.get("date") or "")
    # https://bitcircus101.de/e/747ef622c7e6/ confirms a single New Year's meetup.
    # Bonn.jetzt still lists the regular evening slot before editorial overrides.
    if day == "2027-01-01" and venue == "bitcircus101" and _date_bounds(event) == (date(2027, 1, 1),) * 2:
        if (
            source_id == "bitcircus101" and title == "casuallinkupbitcircus1011fr"
            and _same_explicit_start(event.get("start_at"), "2027-01-01T16:00+01:00")
        ):
            return "bonn-bitcircus-linkup-2027-01-01"
        if (
            source_id == "bonn-jetzt" and title == "casuallinkupbitcircus101"
            and event.get("link") == "https://bonn.jetzt/event/casual-linkupbitcircus101-46"
            and _same_explicit_start(event.get("start_at"), "2027-01-01T20:00+01:00")
        ):
            return "bonn-bitcircus-linkup-2027-01-01"
    if day in _MOEHNE_PUBLISHERS and _date_bounds(event) == (date.fromisoformat(day),) * 2 and (
        _same_explicit_start(event.get("start_at"), f"{day}T12:00+01:00")
    ):
        link = _normalized_link_key(event.get("link", ""))
        address = comparison_text(event.get("venue_address") or "")
        if (
            source_id == "bonn-de-events"
            and title == "karnevalistischefussfuehrungdurchbeuel"
            and link == ("https://www.bonn.de/veranstaltungskalender/veranstaltungen/hauptkalender/"
                         "bonn-information/jecke-moehneverzaell")
            and venue == "start am rathaus beuel"
            and address in {"", "friedrich breuer strasse 68 70 53225 bonn"}
            and _same_explicit_start(event.get("end_at"), f"{day}T14:00+01:00")
        ) or (
            source_id == "karneval-in-bonn" and (title, link) == _MOEHNE_PUBLISHERS[day]
            and venue == "rathaus beuel"
            and address in {
                "", "friedrich breuer strasse 65 53225 bonn",
                "rathaus beuel friedrich breuer strasse 65 53225 bonn",
                "vorplatz des rathauses beuel moehneplatz friedrich breuer strasse 65 53225 bonn",
            }
            and (not event.get("end_at") or any(
                _same_explicit_start(event.get("end_at"), f"{day}T{clock}+01:00")
                for clock in ("12:00", "13:00", "14:00")
            ))
        ):
            return f"bonn-moehneverzaell-{day}"
    # Reviewed 2026-12-31: the Bonn Information carnival bus tour is
    # advertised by both the city and the carnival committee. The committee
    # lists 11:00 and the CityTour stop; the city's published departure is
    # 11:11–14:11 but its venue field names the information office.
    if _date_bounds(event) == (date(2027, 1, 17),) * 2:
        link = _normalized_link_key(event.get("link", ""))
        address = comparison_text(event.get("venue_address") or "")
        if (
            source_id == "bonn-de-events"
            and title == "karnevalistischestadtrundfahrtinklfotostopps"
            and link == ("https://www.bonn.de/veranstaltungskalender/veranstaltungen/hauptkalender/"
                         "bonn-information/karneval")
            and (
                (venue == "information" and address in {"", "sternstrasse 81 53111 bonn"})
                or (venue == "haltestelle city tour" and address in {
                    "", "ecke budapester strasse sternstrasse bonn",
                    "haltestelle city tour ecke budapester strasse sternstrasse bonn",
                })
            )
            and _same_explicit_start(event.get("start_at"), "2027-01-17T11:11+01:00")
            and _same_explicit_start(event.get("end_at"), "2027-01-17T14:11+01:00")
        ) or (
            source_id == "karneval-in-bonn"
            and title == "stadtrundfahrtkarnevalistischerundfahrtinklusivefotostoppsmitverschiedenenbonnertollitaeten"
            and link == "https://karneval-in-bonn.de/aktuell/termine/a0aee1fc-2dcd-4666-8bd8-225a6e1e7301"
            and venue == "haltestelle city tour"
            and address in {
                "", "ecke budapester strasse sternstrasse bonn",
                "haltestelle city tour ecke budapester strasse sternstrasse bonn",
            }
            and any(_same_explicit_start(event.get("start_at"), f"2027-01-17T{clock}+01:00")
                    for clock in ("11:00", "11:11"))
            and (not event.get("end_at") or any(
                _same_explicit_start(event.get("end_at"), f"2027-01-17T{clock}+01:00")
                for clock in ("11:00", "11:11", "14:11")
            ))
        ):
            return "bonn-karneval-busrundfahrt-2027-01-17"
    # Theater Bonn confirms one introductory matinee, not a second performance
    # in the main auditorium. The municipal production also lists later dates.
    turing_url = {
        "theater-bonn": "https://www.theater-bonn.de/de_DE/programm/turing.1400021?event_date=18020127",
        "bonn-de-events": "https://www.bonn.de/veranstaltungskalender/veranstaltungen/hauptkalender/theater-bonn/turing",
    }.get(source_id)
    if (
        title == "turing" and turing_url
        and _normalized_link_key(event.get("link", "")) == turing_url
        and _date_bounds(event) == (date(2027, 1, 10), date(2027, 1, 10))
        and _same_explicit_start(str(event.get("start_at") or ""), "2027-01-10T11:00+01:00")
    ):
        return "bonn-turing-matinee-2027-01-10"
    friedenskirche_link = _impl_dedup_rules._FRIEDENSKIRCHE_ADVENT_CONCERT_PUBLISHERS.get((source_id, title))
    if (
        friedenskirche_link
        and _date_bounds(event) == (date(2026, 12, 20), date(2026, 12, 20))
        and friedenskirche_link == _normalized_link_key(event.get("link", ""))
        and _same_explicit_start(str(event.get("start_at") or ""), "2026-12-20T17:00+01:00")
    ):
        return "bonn-friedenskirche-blaeserkonzert-2026"
    if _medical_history_walk_priority(event):
        return "bonn-medical-history-walk-2027-01-07"
    galaball_link = _impl_dedup_rules._TANZHAUS_GALABALL_PUBLISHERS.get((source_id, title))
    start = str(event.get("start_at") or "")
    if (
        galaball_link
        and _normalized_link_key(event.get("link", "")) == galaball_link
        and event.get("venue_id") == "brueckenforum-bonn"
        and _evening_bounds(event) == (date(2026, 12, 19), date(2026, 12, 19))
        and (
            _same_explicit_start(start, "2026-12-19T20:00+01:00")
            or (source_id == "brueckenforum-bonn" and not (start or event.get("time")))
        )
    ):
        return "bonn-tanzhaus-galaball-2026"
    installation_link = _impl_dedup_rules._ARAKAWA_INSTALLATION_PUBLISHERS.get((source_id, title))
    if (
        installation_link
        and _normalized_link_key(event.get("link", "")) == installation_link
        and event.get("venue_id") == "bundeskunsthalle"
        and event.get("category_key") == "exhibition"
        and event.get("all_day") is True
        and not (event.get("start_at") or event.get("time") or event.get("dated_sessions"))
    ):
        return "bonn-arakawa-installation"
    place_copy = comparison_text(
        f"{event.get('venue', '')} {event.get('description', '')}"
    )
    # Reviewed 2026-10-02 against the organiser's two-day listing. Bonn.de
    # includes Early Bird and the edition number in its title/start time.
    expected = _TELEKOM_MARKET_PUBLISHERS.get(source_id)
    if (
        expected
        and title == expected[0]
        and _normalized_link_key(event.get("link", "")) == _normalized_link_key(expected[1])
        and comparison_text(venue, separator="") == "telekomdome"
        and str(event.get("start_date") or event.get("date")) in {"2026-10-03", "2026-10-04"}
    ):
        return "bonn-telekom-dome-maedelsflohmarkt-2026"
    # The two detail pages link to the same ticket (403) for this Tauftag concert.
    if (
        source_id in {"beethoven-haus-bonn", "bonn-de-events"}
        and _date_bounds(event) == (date(2026, 12, 17), date(2026, 12, 17))
        and _same_explicit_start(str(event.get("start_at") or ""), "2026-12-17T20:00+01:00")
    ):
        link = _normalized_link_key(event.get("link", ""))
        if (
            source_id == "beethoven-haus-bonn"
            and link.startswith("https://www.beethoven.de/de/termine/view/5132196155228160/")
        ) or (
            source_id == "bonn-de-events"
            and venue.startswith("beethovenhalle")
            and link == ("https://www.bonn.de/veranstaltungskalender/veranstaltungen/hauptkalender/"
                         "extern/Internationale-Stars-am-Rhein-Klassik-fuer-Bonn")
        ):
            return "bonn-daniel-hope-tauftagskonzert-2026"
    performance = _impl_dedup_rules._BROTFABRIK_PERFORMANCES.get(start)
    if performance and event.get("venue") in {"Brotfabrik Theater", "Kulturzentrum Brotfabrik", "Brotfabrik Bonn"}:
        family, publishers = performance
        if source_id in publishers and _normalized_link_key(event.get("link", "")) == publishers[source_id]:
            return family
    # Both publishers name Golda Schultz and Jonathan Ware for one recital.
    recital_link = _impl_dedup_rules._GOLDA_SCHULTZ_RECITAL_PUBLISHERS.get(source_id)
    if (
        recital_link
        and _normalized_link_key(event.get("link", "")) == recital_link
        and _date_bounds(event) == (date(2027, 1, 8), date(2027, 1, 8))
        and _same_explicit_start(start, "2027-01-08T19:30+01:00")
    ):
        return "bonn-golda-schultz-2027-01-08"
    # The city and the theatre use different names for the 13th AIDS gala.
    if (
        (source_id, title) in {
            ("theater-bonn", "operngalabonnfuerdiedeutscheaidsstiftung"),
            ("bonn-de-events", "13festlicheoperngalafuerdiedeutscheaidsstiftung"),
        }
        and venue in {"oper bonn", "opernhaus", "opernhaus bonn"}
        and _date_bounds(event) == (date(2026, 11, 28), date(2026, 11, 28))
        and _same_explicit_start(str(event.get("start_at") or ""), "2026-11-28T19:00+01:00")
    ):
        return "bonn-operngala-aids-stiftung-2026"
    # The official site locates the square at Uhlgasse 2; the city's
    # district-festival overview names only the street. Keep this equivalence
    # bound to the reviewed festival and its two publishers.
    if title == "weinfestlengsdorf" and (
        (source_id == "bonn-district-festivals" and venue == "uhlgasse")
        or (source_id == "lengsdorfer-weinfest" and venue == "lengsdorfer dorfplatz")
    ):
        return "bonn-lengsdorf-weinfest"
    if "rigal" in place_copy and "flohmarkt" in comparison_text(event.get("title", "")):
        return "bonn-rigalsche-wiese-flohmarkt"
    source_title_alias = _impl_dedup_rules._REVIEWED_OCCURRENCE_SOURCE_TITLE_ALIASES.get(
        (source_id, title), ""
    )
    if source_title_alias:
        return source_title_alias
    if (
        source == "bonn district festivals"
        and title == "weinfest"
        and venue == "muensterplatz"
    ):
        return "bonn-muensterplatz-weinfest"
    if (
        source == "bonn.de events"
        and title == "weinfestaufdembonnermuensterplatz"
        and venue in {"muensterplatz", "winzergemeinschaft bonn"}
    ):
        return "bonn-muensterplatz-weinfest"
    if (
        source == "bonn.de events"
        and title == "mirecourtplatzkonzert"
        and venue == "mirecourtplatz bonn beuel"
    ):
        return "bonn-mirecourtplatz-mitsingkonzert"
    if (
        source == "dein-phonzimmer.de"
        and title == "mitsingkonzertfranzoesischundkoelsch"
        and venue == "mirecourtplatz"
    ):
        return "bonn-mirecourtplatz-mitsingkonzert"
    return ""


def _reviewed_occurrence_alias_matches(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    left_family = _reviewed_occurrence_alias_family(left)
    if not left_family or left_family != _reviewed_occurrence_alias_family(right):
        return False
    if left_family == "alfter-winterwerkstatt-tours-2026-27":
        # A dated run's top-level start denotes its first slot, not every slot.
        # The reviewed family already checks the explicit 11:00 start per day.
        return bool(_alfter_tour_days(left) & _alfter_tour_days(right))
    left_start = str(left.get("start_at") or "")
    right_start = str(right.get("start_at") or "")
    return not (left_start and right_start and not _same_explicit_start(left_start, right_start))


def _alfter_tour_days(event: Mapping[str, Any]) -> set[str]:
    return {slot["date"] for slot in event.get("daily_schedule") or []} or {
        str(event.get("start_date") or event.get("date") or "")[:10]
    }


def _reviewed_source_conflict_matches(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    """Fold a reviewed family across one publisher's wrong clock or house number."""
    family = _reviewed_occurrence_alias_family(left)
    if family == "alfter-winterwerkstatt-tours-2026-27":
        return _reviewed_occurrence_alias_matches(left, right)
    if family == "bonn-medical-history-walk-2027-01-07":
        return bool(
            family == _reviewed_occurrence_alias_family(right)
            and _medical_history_walk_priority(left) != _medical_history_walk_priority(right)
        )
    if family == "bonn-tanzhaus-galaball-2026":
        return family == _reviewed_occurrence_alias_family(right) and left.get("source_id") != right.get("source_id")
    return bool(
        family in _impl_dedup_rules._REVIEWED_SOURCE_CONFLICT_FAMILIES
        and family == _reviewed_occurrence_alias_family(right)
        and left.get("source_id") != right.get("source_id")
        and _date_bounds(left)
        and _date_bounds(left) == _date_bounds(right)
    )


def _citywide_title_family(title: str) -> str:
    """Identify event formats whose source calendars commonly name an area differently."""
    words = comparison_text(title)
    if "street food festival" in words:
        return "street-food-festival"
    return ""


def _citywide_venue_alias_family(event: Mapping[str, Any], title_family: str) -> int | None:
    """Return the reviewed area-alias group for a citywide event format."""
    venue = _venue_comparison_text(event)
    for index, aliases in enumerate(
        _impl_dedup_rules._CITYWIDE_VENUE_ALIAS_FAMILIES.get(title_family, ())
    ):
        if venue in aliases:
            return index
    return None


def _concrete_numeric_units(value: str) -> set[str]:
    value = re.sub(r"[\u2010-\u2015\u2212]", "-", value.casefold())
    return {
        re.sub(r"\s+", "", match)
        for match in re.findall(
            r"(?<!\d)\d{1,4}(?:(?:\s*[a-z])|(?:\s*[/-]\s*\d{1,4}\s*[a-z]?))?(?!\d)",
            value,
        )
    }


def _concrete_venue_units(event: Mapping[str, Any]) -> set[str]:
    # A structured address is stronger place evidence than numbers embedded in
    # the venue name (for example "Halle 1"). Only fall back to the name when
    # the address carries no house or unit number.
    address_units = _concrete_numeric_units(str(event.get("venue_address", "")))
    return address_units or _concrete_numeric_units(str(event.get("venue", "")))


def _title_venue_street_matches(event: Mapping[str, Any], other: Mapping[str, Any]) -> bool:
    """An aggregator may repeat the title as place name ("Antik Markt Bonn").

    Then the street of its own structured address is the real venue and may
    match the other record's venue or street ("Friedensplatz").
    """
    venue_tokens = set(_venue_comparison_text(event).split())
    if not venue_tokens or not venue_tokens <= set(comparison_text(event.get("title", "")).split()):
        return False

    def street(value: object) -> str:
        first = str(value or "").split(",", 1)[0]
        return comparison_text(re.sub(r"\b\d{5}\b|\b\d{1,4}\s*[a-z]?\b", " ", first, flags=re.I), separator="")

    own_street = street(event.get("venue_address"))
    return len(own_street) >= 4 and own_street in {
        comparison_text(_venue_comparison_text(other), separator=""),
        street(other.get("venue_address")),
    }


def _street_key(address: str) -> str:
    """Expand the "Str." abbreviation so "Koblenzer Str. 78" equals "Koblenzer Straße 78"."""
    return re.sub(r"str\b", "strasse", address)


def _venue_echoes_title(event: Mapping[str, Any]) -> bool:
    """A directory venue that repeats the title ("SCHALLPLATTENBÖRSE Bonn") names no place."""
    venue = comparison_text(event.get("venue", ""))
    return bool(venue) and venue == comparison_text(event.get("title", ""))


def _locations_compatible(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    left_venue_text = "" if _venue_echoes_title(left) else _venue_comparison_text(left)
    right_venue_text = "" if _venue_echoes_title(right) else _venue_comparison_text(right)
    left_venue = comparison_text(left_venue_text, separator="")
    right_venue = comparison_text(right_venue_text, separator="")
    left_venue_tokens = set(left_venue_text.split())
    right_venue_tokens = set(right_venue_text.split())
    # Ignore five-digit postcodes but retain house/unit numbers, including
    # forms such as 10a. Shared postcodes must not hide a 10-vs-100 conflict.
    left_venue_numbers = _concrete_venue_units(left)
    right_venue_numbers = _concrete_venue_units(right)
    cities_match = (
        _normalized_city(left.get("city", ""))
        == _normalized_city(right.get("city", ""))
    )
    if cities_match:
        # Concrete address evidence outranks source ownership and fuzzy venue
        # aliases. This prevents same-source records at house numbers 10 and
        # 100 (or units 10a and 10b) from collapsing into one occurrence.
        if (
            left_venue_numbers
            and right_venue_numbers
            and left_venue_numbers.isdisjoint(right_venue_numbers)
        ):
            return False
        # A cultural complex may expose the building and an in-house theatre as
        # separate registered venues.  Matching full structured addresses with
        # a concrete unit is stronger place evidence than those differing labels.
        left_address_raw = str(left.get("venue_address") or "")
        right_address_raw = str(right.get("venue_address") or "")
        left_address = _street_key(comparison_text(left_address_raw))
        right_address = _street_key(comparison_text(right_address_raw))
        if (
            left_address
            and left_address == right_address
            and _concrete_numeric_units(left_address_raw)
            and _concrete_numeric_units(right_address_raw)
        ):
            return True
        # A stable detail URL is stronger continuity evidence than a changed
        # venue label on a retained record from the same publisher.
        left_link = _normalized_link_key(left.get("link", ""))
        right_link = _normalized_link_key(right.get("link", ""))
        if (
            left_link
            and left_link == right_link
            and left.get("source") == right.get("source")
        ):
            return True
        if _reviewed_occurrence_alias_matches(left, right):
            return True
        left_title = normalize_title(left.get("title", ""))
        right_title = normalize_title(right.get("title", ""))
        left_place_copy = comparison_text(
            f"{left.get('venue', '')} {left.get('description', '')}"
        )
        right_place_copy = comparison_text(
            f"{right.get('venue', '')} {right.get('description', '')}"
        )
        if (
            "rigal" in left_place_copy
            and "rigal" in right_place_copy
            and "flohmarkt" in comparison_text(left.get("title", ""))
            and "flohmarkt" in comparison_text(right.get("title", ""))
        ):
            return True
        if (
            left_title == right_title
            and left.get("source") != right.get("source")
            and re.search(r"(?:floh|troedel|trödel|antik|kunst|abend)?markt", left_venue_text + " " + str(left.get("title", "")), re.I)
        ):
            return True
        if left_title == right_title and (not left_venue or not right_venue):
            return True
        left_citywide_family = _citywide_title_family(left.get("title", ""))
        right_citywide_family = _citywide_title_family(right.get("title", ""))
        if left_title == right_title and left_citywide_family == right_citywide_family:
            left_alias_family = _citywide_venue_alias_family(
                left, left_citywide_family
            )
            right_alias_family = _citywide_venue_alias_family(
                right, right_citywide_family
            )
            if left_alias_family is not None and left_alias_family == right_alias_family:
                return True
        if any(
            left_venue_text in aliases and right_venue_text in aliases
            for aliases in _impl_dedup_rules._REVIEWED_VENUE_ALIAS_FAMILIES
        ):
            return True
        if not left_venue or not right_venue:
            return True
        if _title_venue_street_matches(left, right) or _title_venue_street_matches(right, left):
            return True
        return bool(
            left_venue == right_venue
            or left_venue in right_venue
            or right_venue in left_venue
            or SequenceMatcher(None, left_venue, right_venue).ratio() >= 0.82
            or (
                min(len(left_venue_tokens), len(right_venue_tokens)) >= 2
                and (
                    left_venue_tokens <= right_venue_tokens
                    or right_venue_tokens <= left_venue_tokens
                )
            )
        )
    if left_venue and left_venue == right_venue:
        return True
    left_title = normalize_title(left.get("title", ""))
    right_title = normalize_title(right.get("title", ""))
    return (
        not left_venue
        and not right_venue
        and min(len(left_title), len(right_title)) >= 24
        and SequenceMatcher(None, left_title, right_title).ratio() >= 0.92
    )


def _venue_comparison_text(event: Mapping[str, Any]) -> str:
    """Normalize a venue while ignoring a redundant leading city label."""
    venue = comparison_text(event.get("venue", ""))
    venue = re.sub(r"^treffpunkt\s+", "", venue)
    if len(comparison_text(venue, separator="")) < 2:
        return ""
    city = _normalized_city(event.get("city", ""))
    if city and venue.startswith(f"{city} "):
        return venue[len(city) + 1:]
    return venue


def _date_bounds(ev: Mapping[str, Any]) -> tuple[date, date] | None:
    """Return the inclusive date interval represented by an event."""
    start_value = ev.get("start_date") or (ev.get("date", "") or "").split("–", 1)[0]
    end_value = ev.get("end_date") or start_value
    try:
        start = date.fromisoformat(str(start_value))
        end = date.fromisoformat(str(end_value))
    except ValueError:
        return None
    return (start, max(start, end))


def _evening_bounds(ev: Mapping[str, Any]) -> tuple[date, date] | None:
    """Return date bounds, counting a night that ends before 06:00 as its start day.

    A party from 21:00 to 03:00 runs over midnight, so a ticket shop dates it
    31.10.–01.11. while the venue's calendar says 31.10. Only a timed start and
    an end within the following early morning qualify; real two-day runs keep
    their range.
    """
    bounds = _date_bounds(ev)
    if not bounds or (bounds[1] - bounds[0]).days != 1:
        return bounds
    try:
        start = datetime.fromisoformat(str(ev.get("start_at") or "").replace("Z", "+00:00"))
        end = datetime.fromisoformat(str(ev.get("end_at") or "").replace("Z", "+00:00"))
    except ValueError:
        return bounds
    if (
        start.date() == bounds[0]
        and end.date() == bounds[1]
        and end.hour < 6
        and timedelta(0) < end - start <= timedelta(hours=12)
    ):
        return (bounds[0], bounds[0])
    return bounds


def _secondary_calendar_schedule_matches(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    """Allow a small Bonn.jetzt opening-time discrepancy for one named event."""
    sources = {str(row.get("source") or "").casefold() for row in (left, right)}
    if "bonn.jetzt" not in sources or len(sources) != 2:
        return False
    title = normalize_title(left.get("title", ""))
    city = _normalized_city(left.get("city", ""))
    if (
        len(title) < 12 or title != normalize_title(right.get("title", ""))
        or not city or city != _normalized_city(right.get("city", ""))
        or not _date_bounds(left) or _date_bounds(left) != _date_bounds(right)
        or not _venue_comparison_text(left) or not _venue_comparison_text(right)
        or not _locations_compatible(left, right)
        or (set(_venue_comparison_text(left).split()) - set(city.split()))
        != (set(_venue_comparison_text(right).split()) - set(city.split()))
    ):
        return False
    try:
        starts = [datetime.fromisoformat(str(row["start_at"]).replace("Z", "+00:00"))
                  for row in (left, right)]
        ends = [datetime.fromisoformat(str(row["end_at"]).replace("Z", "+00:00"))
                for row in (left, right)]
        return bool(
            ends[0] == ends[1] and starts[0].date() == starts[1].date()
            and timedelta(0) < abs(starts[0] - starts[1]) <= timedelta(minutes=30)
            and max(starts) < ends[0]
        )
    except (KeyError, ValueError, TypeError):
        return False


def _reviewed_telekom_market_occurrence_matches(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    """Match only the reviewed regular/Early Bird clocks of the same market day."""
    if (
        {left.get("source_id"), right.get("source_id")} != {"grote-hiller", "bonn-de-events"}
        or _reviewed_occurrence_alias_family(left) != "bonn-telekom-dome-maedelsflohmarkt-2026"
        or _reviewed_occurrence_alias_family(right) != "bonn-telekom-dome-maedelsflohmarkt-2026"
        or _date_bounds(left) != _date_bounds(right)
        or not _locations_compatible(left, right)
    ):
        return False
    bounds = _date_bounds(left)
    if not bounds or bounds[0] != bounds[1]:
        return False
    day = bounds[0].isoformat()
    return all(
        _same_explicit_start(row.get("start_at"), f"{day}T{clock}+02:00")
        and _same_explicit_start(row.get("end_at"), f"{day}T15:30+02:00")
        for row, clock in (
            (left, "11:00" if left.get("source_id") == "grote-hiller" else "10:30"),
            (right, "11:00" if right.get("source_id") == "grote-hiller" else "10:30"),
        )
    )


def _same_occurrence(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    """Return whether two records describe the same city/date occurrence."""
    # A first-party calendar may offer the same programme several times on one
    # day.  Those are separate bookable occurrences, not duplicate metadata.
    if (
        str(left.get("start_at") or "")[:10]
        == str(right.get("start_at") or "")[:10]
        and left.get("start_at")
        and right.get("start_at")
        and not _same_explicit_start(left["start_at"], right["start_at"])
    ):
        return False
    left_bounds = _date_bounds(left)
    right_bounds = _date_bounds(right)
    if left_bounds and right_bounds:
        if left.get("source") != right.get("source"):
            # Independent calendars frequently disagree by one day about when
            # a multi-day festival ends (for example Sunday versus Monday).
            # Matching the same start date with only that narrow discrepancy is
            # conservative enough to fold the duplicate without absorbing a
            # separately scheduled occurrence later inside a longer run.
            dates_match = (
                left_bounds == right_bounds
                or (
                    left_bounds[0] == right_bounds[0]
                    and abs((left_bounds[1] - right_bounds[1]).days) <= 1
                )
            )
            if not dates_match:
                left_single_day = left_bounds[0] == left_bounds[1]
                right_single_day = right_bounds[0] == right_bounds[1]
                syndicated_daily_occurrence = (
                    (
                        normalize_title(left.get("title", ""))
                        == normalize_title(right.get("title", ""))
                        or _reviewed_occurrence_alias_matches(left, right)
                    )
                    and (
                        min(
                            _impl_dedup_rules.source_authority(left.get("source", "")),
                            _impl_dedup_rules.source_authority(right.get("source", "")),
                        ) <= 2
                        or _same_place_evidence(left, right)
                    )
                    and (
                        (left_single_day and right_bounds[0] <= left_bounds[0] <= right_bounds[1])
                        or (right_single_day and left_bounds[0] <= right_bounds[0] <= left_bounds[1])
                    )
                )
                # A reviewed alias family is one event; publishers may disagree
                # about how long it runs, so any overlap folds it.
                reviewed_run = _reviewed_occurrence_alias_matches(left, right) and (
                    left_bounds[0] <= right_bounds[1] and right_bounds[0] <= left_bounds[1]
                )
                dates_match = syndicated_daily_occurrence or reviewed_run
        else:
            dates_match = (left_bounds[0] <= right_bounds[1]
                           and right_bounds[0] <= left_bounds[1])
    else:
        dates_match = (_dedup_key(left).rsplit("|", 1)[-1]
                       == _dedup_key(right).rsplit("|", 1)[-1])
    return dates_match and _locations_compatible(left, right)


def _same_place_evidence(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    """Require more than a shared title between two first-party listings.

    Two organisers can run a "Weihnachtsmarkt" in one city, so a day only folds
    into a run at the same named venue, or when one record names no venue. A
    timed day stays bookable on its own: the Skulpturenpark's 15:00 tour is not
    absorbed by the open-data entry spanning its whole season.
    """
    if _explicit_start(left if _duration_days(left) == 0 else right):
        return False
    if _normalized_city(left.get("city", "")) != _normalized_city(right.get("city", "")):
        return False
    left_id = str(left.get("venue_id") or "")
    if left_id and left_id == str(right.get("venue_id") or ""):
        return True
    return (
        not _venue_comparison_text(left)
        or not _venue_comparison_text(right)
        or _venue_heads_overlap(left, right)
    )


def _single_day_inside_run(day: Mapping[str, Any], run: Mapping[str, Any]) -> bool:
    day_bounds = _date_bounds(day)
    run_bounds = _date_bounds(run)
    return bool(
        day_bounds and run_bounds
        and day_bounds[0] == day_bounds[1]
        and run_bounds[0] < run_bounds[1]
        and run_bounds[0] <= day_bounds[0] <= run_bounds[1]
    )


def _explicit_start(event: Mapping[str, Any]) -> datetime | None:
    start = str(event.get("start_at") or "")
    if not start or event.get("all_day") or "T00:00" in start:
        return None
    try:
        return datetime.fromisoformat(start.replace("Z", "+00:00"))
    except ValueError:
        return None


def _close_start_key(event: Mapping[str, Any]) -> tuple[str, str, str, str] | None:
    """Group timed one-day records by normalized title, day, city and venue name."""
    bounds = _date_bounds(event)
    venue = comparison_text(str(event.get("venue") or "").split(",", 1)[0], separator="")
    title = normalize_title(event.get("title", ""))
    # Two listings without any venue still match on title, day and town; the empty venue must then match too.
    if not bounds or bounds[0] != bounds[1] or not title or not _explicit_start(event):
        return None
    return (title, bounds[0].isoformat(), _normalized_city(event.get("city", "")), venue)


def _close_start_copy_matches(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    """Match two sources disagreeing by up to an hour about one start (doors vs. show)."""
    key = _close_start_key(left)
    left_start, right_start = _explicit_start(left), _explicit_start(right)
    if (
        not key or key != _close_start_key(right)
        or not left_start or not right_start
        or left.get("source") == right.get("source")
        or left.get("status", "scheduled") != "scheduled"
        or right.get("status", "scheduled") != "scheduled"
        or not _locations_compatible(left, right)
        # An exhibition's opening hours are no copy of the 11:15 tour through it.
        or "exhibition" in {left.get("category_key"), right.get("category_key")}
    ):
        return False
    try:
        return abs(left_start - right_start) <= timedelta(minutes=60)
    except TypeError:  # one timestamp lacks an offset, so the gap is unknown
        return False


def _duration_days(ev: Mapping[str, Any]) -> int:
    bounds = _date_bounds(ev)
    return (bounds[1] - bounds[0]).days if bounds else 0


def _titles_match(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    """Match exact titles and very close cross-source title variants."""
    left_title = normalize_title(left.get("title", ""))
    right_title = normalize_title(right.get("title", ""))
    if left_title == right_title:
        return True
    if _reviewed_occurrence_alias_matches(left, right):
        return True
    # Direct calendars omit the municipality in a named district market,
    # while directories often insert it between the format and district.
    if (left.get("source") != right.get("source")
            and _normalized_city(left.get("city", "")) == _normalized_city(right.get("city", ""))):
        left_market = _district_market_title_identity(left)
        if left_market and left_market == _district_market_title_identity(right):
            return True
    # Fair calendars inconsistently add a locative "in" and the edition year.
    # The funfair taxonomy plus the independent date/place guards make this a
    # narrow event-family identity rule rather than a global stop-word rewrite.
    left_funfair = _funfair_title_identity(left)
    right_funfair = _funfair_title_identity(right)
    if left_funfair and left_funfair == right_funfair:
        return True
    left_without_year = tuple(
        word for word in comparison_text(left.get("title", "")).split()
        if not re.fullmatch(r"(?:19|20)\d{2}", word)
    )
    right_without_year = tuple(
        word for word in comparison_text(right.get("title", "")).split()
        if not re.fullmatch(r"(?:19|20)\d{2}", word)
    )
    recurring_title = " ".join(left_without_year)
    if (
        left_without_year
        and left_without_year == right_without_year
        and re.search(r"(?:sommer|stadtteil|strassen|straßen|dorf|wein|kunst|abend)fest$", recurring_title)
    ):
        return True
    left_words = tuple(comparison_text(left.get("title", "")).split())
    right_words = tuple(comparison_text(right.get("title", "")).split())
    shorter, longer = (
        (left_words, right_words) if len(left_words) <= len(right_words)
        else (right_words, left_words)
    )
    word_containment = bool(shorter) and any(
        longer[index:index + len(shorter)] == shorter
        for index in range(len(longer) - len(shorter) + 1)
    )
    if not word_containment:
        shorter_flat = "".join(shorter)
        longer_flat = "".join(longer)
        start = longer_flat.find(shorter_flat)
        boundaries = {0}
        total = 0
        for word in longer:
            total += len(word)
            boundaries.add(total)
        word_containment = (
            start >= 0
            and start in boundaries
            and start + len(shorter_flat) in boundaries
        )
    if min(len(left_title), len(right_title)) >= 12 and word_containment:
        return True
    return SequenceMatcher(None, left_title, right_title).ratio() >= 0.88


def _district_market_title_identity(event: Mapping[str, Any]) -> tuple[str, ...]:
    """Ignore redundant municipality and locative words, preserving the district."""
    if event.get("category_key") != "market":
        return ()
    words = tuple(comparison_text(event.get("title", "")).split())
    if not words or words[0] not in {"dorfflohmarkt", "garagenflohmarkt", "hofflohmarkt"}:
        return ()
    city_words = set(_normalized_city(event.get("city", "")).split())
    if not city_words:
        return ()
    place = tuple(word for word in words[1:] if word not in city_words and word not in {"in", "im"})
    return (words[0], *place) if place else ()


def _funfair_title_identity(event: Mapping[str, Any]) -> tuple[str, ...]:
    if "funfair" not in (event.get("event_types") or ()):
        return ()
    identity = tuple(
        token
        for token in comparison_text(event.get("title", "")).split()
        if token != "in" and not re.fullmatch(r"20\d{2}", token)
    )
    # "Kirmes" alone is not an identity: two neighbourhood fairs can share a
    # date while an aggregator omits both exact places. Require the place/name
    # token that makes the reviewed Röttgen variant safe to compare.
    return identity if len(identity) >= 2 else ()


def _same_funfair_title_identity(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    left_identity = _funfair_title_identity(left)
    return bool(left_identity and left_identity == _funfair_title_identity(right))


def _title_words_without_venue_suffix(event: Mapping[str, Any]) -> tuple[str, ...]:
    """Drop an exact venue suffix added by directory-style event titles."""
    words = tuple(comparison_text(event.get("title", "")).split())
    venue_words = tuple(_venue_comparison_text(event).split())
    if venue_words and len(words) > len(venue_words) and words[-len(venue_words):] == venue_words:
        return words[:-len(venue_words)]
    return words


def _aggregator_title_variant_matches(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    """Match a concise aggregator title to a fuller authoritative title."""
    left_authority = _impl_dedup_rules.source_authority(left.get("source", ""))
    right_authority = _impl_dedup_rules.source_authority(right.get("source", ""))
    if min(left_authority, right_authority) > 1 or max(left_authority, right_authority) < 2:
        return False
    source_ids = {left.get("source_id", ""), right.get("source_id", "")}
    left_start = left.get("start_at")
    right_start = right.get("start_at")
    if left_start and right_start and not _same_explicit_start(left_start, right_start):
        return False
    if "kunstrasen-bonn" not in source_ids and (not left_start or not right_start):
        return False
    left_words = set(_title_words_without_venue_suffix(left))
    right_words = set(_title_words_without_venue_suffix(right))
    # KUNST!RASEN's first-party ticket shop deliberately uses the headliner as
    # its concise title, while Bonn.jetzt appends guests or tour copy.  The
    # shared exact start, venue, date, category and authority guards above keep
    # this exception occurrence-specific instead of turning artist names into
    # global aliases.
    if "kunstrasen-bonn" in source_ids:
        shorter, longer = sorted((left_words, right_words), key=len)
        if shorter <= longer and len(shorter) >= 1 and len("".join(shorter)) >= 3:
            return True
    return (
        min(len(left_words), len(right_words)) >= 3
        and (left_words <= right_words or right_words <= left_words)
    )


def _venue_qualified_aggregator_title_matches(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    """Match a directory clone whose title appends its exact venue.

    The venue, city, category and occurrence checks remain independent guards.
    Removing only an exact suffix avoids treating a genuinely named programme
    point at the same fair as another spelling of the fair itself.
    """
    left_authority = _impl_dedup_rules.source_authority(left.get("source", ""))
    right_authority = _impl_dedup_rules.source_authority(right.get("source", ""))
    if min(left_authority, right_authority) > 1 or max(left_authority, right_authority) < 2:
        return False
    if not left.get("category_key") or left.get("category_key") != right.get("category_key"):
        return False
    if _normalized_city(left.get("city", "")) != _normalized_city(right.get("city", "")):
        return False
    left_venue = _venue_comparison_text(left)
    right_venue = _venue_comparison_text(right)
    if not left_venue or left_venue != right_venue:
        return False
    left_words = _title_words_without_venue_suffix(left)
    right_words = _title_words_without_venue_suffix(right)
    if min(len(left_words), len(right_words)) < 2:
        return False
    left_title = "".join(left_words)
    right_title = "".join(right_words)
    return (
        min(len(left_title), len(right_title)) >= 12
        and SequenceMatcher(None, left_title, right_title).ratio() >= 0.92
    )


_AGE_MARKER = re.compile(
    r"\(\s*\d{1,2}\s*\+\s*\)|\b\d{1,2}\s*\+|\bab\s+\d{1,2}(?:\s*(?:jahren|jahre|j\.))?"
    r"|\bfsk\s*\d{1,2}\b|\b\d{1,2}\s*[-–]\s*\d{1,2}\s*jahre\b",
    re.IGNORECASE,
)


# Only a bare "DD.MM." stamp without a year: a full date or range in a title
# ("20.08.2026 - 23.08.2026 Weinfest") marks a different listing on purpose.
_DAY_MONTH_STAMP = re.compile(r"(?<![\d.])\d{1,2}\.\d{1,2}\.(?!\d)")


def _series_tokens(title: str) -> tuple[str, ...]:
    """Return numeric and explicit Roman-numeral episode markers in a title.

    Age ratings such as "(10+)" or "ab 6 Jahren" describe the audience, not an
    episode, and one calendar often omits them.
    """
    # A bare day-month stamp ("11.11. Sessions-Start") dates the listing; it
    # is not an episode, and the venue's own calendar usually leaves it out.
    words = comparison_text(_DAY_MONTH_STAMP.sub(" ", _AGE_MARKER.sub(" ", title or "")))
    # A year is never an episode, including a club's founding year ("Stadtsoldaten-Corps von 1872").
    numbers = [
        token for token in re.findall(r"\b\d+\b", words)
        if not re.fullmatch(r"(?:1[5-9]|20)\d{2}", token)
    ]
    roman_episodes = re.findall(
        r"\b(?:teil|folge|part|episode|band|kapitel)\s+([ivxlcdm]+)\b",
        words,
    )
    return tuple(numbers + [f"roman:{token}" for token in roman_episodes])


def _venue_occurrence_identity(event: Mapping[str, Any]) -> str:
    """Return the registered venue id, or the venue name for market records.

    A kindergarten or club house that hosts one flea market a year never earns
    a registry entry, so its duplicates across a civic calendar and the town
    calendar have no shared id. The market branch below still requires the same
    market family and compatible start times, which keeps the name fallback
    from folding two different formats at one address.
    """
    venue_id = str(event.get("venue_id") or "").strip()
    if venue_id:
        return f"id:{venue_id}"
    if event.get("category_key") != "market":
        return ""
    venue = _venue_comparison_text(event)
    city = _normalized_city(event.get("city", ""))
    # Unlike a registry id, a venue name is only unique inside its town:
    # "Marktplatz" exists in every neighbouring municipality.
    return f"venue:{city}|{venue}" if venue and city else ""


_FREE_ADMISSION_COLLECTION_TITLE = re.compile(
    r"\s*(?:kostenloser\s+eintritt|eintritt\s+frei)\b", re.IGNORECASE,
)


_PROGRAMME_FORMAT_WORDS = {"ausstellung", "fuehrung", "kuratorenfuehrung", "museum"}


def _titles_share_a_word(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    """Compare titles without format and venue words; "Karnevalseröffnung" contains "Eröffnung"."""
    ignored = (
        _PROGRAMME_FORMAT_WORDS
        | set(_venue_comparison_text(left).split())
        | set(_venue_comparison_text(right).split())
    )
    left_words = set(_significant_title_words(left.get("title", ""))) - ignored
    right_words = set(_significant_title_words(right.get("title", ""))) - ignored
    return any(
        one == other or (min(len(one), len(other)) >= 6 and (one in other or other in one))
        for one in left_words
        for other in right_words
    )


def _same_registered_venue_occurrence(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    """Match cross-source records by canonical venue, date, and category."""
    if not left.get("source") or left.get("source") == right.get("source"):
        return False
    # "Eintritt frei – Interactions 2026" is a civic collection row: one listing
    # stamps its programme label and price onto every slot of a whole festival.
    # Venue and time alone would fold it into an unrelated ticketed concert in
    # that slot. Such rows may only match by title (see ``normalize_title``).
    if any(_FREE_ADMISSION_COLLECTION_TITLE.match(str(row.get("title") or "")) for row in (left, right)):
        return False
    # A museum or theatre can host several events in the same category on one
    # day. Distinct explicit starts normally prove separate occurrences. Market
    # sources are the exception only when their normalized names share specific
    # evidence beyond the venue and broad market format.
    left_start = left.get("start_at")
    right_start = right.get("start_at")
    start_times_conflict = bool(
        left_start
        and right_start
        and not _same_explicit_start(left_start, right_start)
    )
    left_category = left.get("category_key")
    left_identity = _venue_occurrence_identity(left)
    left_bounds = _date_bounds(left)
    right_bounds = _date_bounds(right)
    same_identity = bool(
        left_identity
        and left_identity == _venue_occurrence_identity(right)
        and left_category
        and left_category == right.get("category_key")
        and left_bounds is not None
        and right_bounds is not None
    )
    if not same_identity or left_bounds is None or right_bounds is None:
        return False
    if left_category != "market":
        if start_times_conflict:
            return False
        # A venue runs several programmes on one day, so venue and date do not
        # prove that two different titles are one event. A workshop title names
        # the venue's only offer in free words ("Repair Café").
        if left_category != "workshop" and not _titles_share_a_word(left, right):
            return False
        if left_bounds == right_bounds:
            return True
        # A ticket shop dates a party that ends at 03:00 over two days. Only
        # then, and only with two shared title words besides the venue, is the
        # night the venue's one-day listing: a venue can host a kids' party
        # and a club night on the same date.
        if _evening_bounds(left) != _evening_bounds(right):
            return False
        venue_words = set(_venue_comparison_text(left).split()) | set(_venue_comparison_text(right).split())
        shared = (
            set(_significant_title_words(left.get("title", "")))
            & set(_significant_title_words(right.get("title", "")))
        ) - venue_words
        return len(shared) >= 2
    # A registered market area may host different market formats on one day.
    # Require the same narrow family before accepting exact or overlapping
    # source ranges (for example a city listing with only the first day).
    left_family = _market_title_family(left.get("title", ""))
    right_family = _market_title_family(right.get("title", ""))
    return bool(
        left_family
        and left_family == right_family
        and left_bounds[0] <= right_bounds[1]
        and right_bounds[0] <= left_bounds[1]
        and (
            not start_times_conflict
            or _market_title_evidence_matches(left, right)
        )
    )


def _market_title_family(title: str) -> str:
    """Return a conservative market format shared across title variants."""
    words = comparison_text(title)
    if "antik" in words and "markt" in words:
        return "antik"
    if any(marker in words for marker in ("floh", "troedel")):
        return "secondhand"
    if "wochenmarkt" in words:
        return "weekly"
    if any(marker in words for marker in ("kunsthandwerkermarkt", "kunstmarkt")):
        return "craft"
    return ""


_MARKET_TITLE_GENERIC_WORDS = frozenset({
    "am", "an", "auf", "aus", "bei", "bonn", "das", "der", "die", "ein",
    "eine", "ferien", "flohmarkt", "im", "in", "markt", "mit", "und", "vom",
    "von", "zur", "zum", "troedelmarkt",
})


def _market_title_evidence_tokens(event: Mapping[str, Any]) -> set[str]:
    """Keep the title words that identify one market beyond venue and format."""
    title_words = set(comparison_text(event.get("title", "")).split())
    venue_words = set(_venue_comparison_text(event).split())
    return title_words - venue_words - _MARKET_TITLE_GENERIC_WORDS


def _market_title_evidence_matches(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    """Require shared normalized naming evidence when source times disagree."""
    left_tokens = _market_title_evidence_tokens(left)
    right_tokens = _market_title_evidence_tokens(right)
    return bool(left_tokens and right_tokens and left_tokens & right_tokens)


def _has_separate_admission_charge(event: Mapping[str, Any]) -> bool:
    text = " ".join((event.get("description", ""), event.get("price", ""))).casefold()
    return common.has_paid_visitor_access(text)


def _paid_admission_identity(event: Mapping[str, Any]) -> tuple[object, str] | None:
    admission = event.get("admission")
    if not isinstance(admission, dict) or admission.get("isFree") is not False:
        return None
    amount = admission.get("amount")
    if amount is None or isinstance(amount, bool):
        return None
    currency = str(admission.get("currency") or "").strip().upper()
    return amount, currency


def _price_has_currency(value: object) -> bool:
    return bool(re.search(r"(?:€|\bEUR\b|\bEuro\b)", str(value or ""), re.I))


def _is_radio_aggregation_link(link: str) -> bool:
    parsed = urlparse.urlsplit(link or "")
    hostname = (parsed.hostname or "").casefold().removeprefix("www.")
    return (
        hostname == "radiobonn.de"
        and parsed.path.rstrip("/")
        == "/artikel/was-geht-unsere-veranstaltungstipps-2674962"
    )


_TITLE_FILLER_WORDS = frozenset({
    "aus", "das", "dem", "den", "der", "die", "ein", "eine", "einem", "einen",
    "einer", "für", "fuer", "im", "in", "liest", "mit", "und", "von", "vom", "zum", "zur",
    "the", "and", "of",
})


_KIDS_SECONDHAND_MARKET = re.compile(r"\bkinder ?(?:sachen|kleider|kleidungs)? ?(?:flohmarkt|troedelmarkt|basar)\b")


def _significant_title_words(title: str) -> tuple[str, ...]:
    # Directories and organisers spell one format differently: "Kinderflohmarkt", "Kindersachen-Flohmarkt", "Kinderbasar".
    return tuple(
        word for word in _KIDS_SECONDHAND_MARKET.sub("kinderflohmarkt", comparison_text(title)).split()
        if len(word) >= 3
        and word not in _TITLE_FILLER_WORDS
        and not re.fullmatch(r"(?:19|20)\d{2}", word)
    )


def _venue_heads_overlap(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    """Return whether one venue's name (before its first comma) names the other."""
    left_venue = str(left.get("venue") or "")
    right_venue = str(right.get("venue") or "")
    left_head = comparison_text(left_venue.split(",", 1)[0], separator="")
    right_head = comparison_text(right_venue.split(",", 1)[0], separator="")
    left_flat = comparison_text(left_venue, separator="")
    right_flat = comparison_text(right_venue, separator="")
    return (
        (len(left_head) >= 5 and left_head in right_flat)
        or (len(right_head) >= 5 and right_head in left_flat)
    )


def _same_timed_venue_occurrence(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    """Match independent listings of one performance by minute, venue and title.

    Aggregators file regional concerts under a district spelling or even the
    wrong municipality ("Bonn" for Burg Namedy), and editors add words such as
    "liest aus" or the ensemble type. An identical explicit start minute at the
    same named venue is stronger place evidence than the city label, so the
    title only needs to share its lead word and contain the shorter title's
    significant words ("Kinderflohmarkt an der Rochus-Kirmes" still differs
    from "Kaldauer Rochus Kirmes"). Conflicting times or venues stay separate
    and surface in the duplicate-candidate report.
    """
    if left.get("source") == right.get("source") or left.get("all_day") or right.get("all_day"):
        return False
    left_start = str(left.get("start_at") or "")
    right_start = str(right.get("start_at") or "")
    if (
        not left_start or not right_start
        or "T00:00" in left_start
        or not _same_explicit_start(left_start, right_start)
        or not _venue_heads_overlap(left, right)
    ):
        return False
    if normalize_title(left.get("title", "")) == normalize_title(right.get("title", "")):
        return True
    left_words = _significant_title_words(left.get("title", ""))
    right_words = _significant_title_words(right.get("title", ""))
    shorter, longer = sorted((left_words, right_words), key=len)
    if len(shorter) >= 2 and shorter[0] == longer[0] and set(shorter) <= set(longer):
        return True
    # Venue and city calendars put performer and programme in either order
    # ("Georg Brinkmann & Stefan Horz: Klezmerdialog" / "Klezmerdialog - Georg
    # Brinkmann & Stefan Horz"). The same words in another order, or four or
    # more words fully contained in the other title, are enough at one minute
    # and one venue; a short generic title still needs the shared lead word.
    return len(set(shorter)) >= 2 and (
        set(shorter) == set(longer)
        or (len(set(shorter)) >= 4 and set(shorter) <= set(longer))
    )


def _secondary_copy_matches(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    """Match a directory or city-calendar copy of an organiser's listing.

    Secondary calendars rename venues ("Bad Godesberger Innenstadt" for
    Theaterplatz, "Toom Baumarkt Spich" for the market's own name) and split
    festival runs into daily rows, so venue equality is not available. Instead
    the copy's day must lie inside the organiser's run in the same city label,
    explicit starts of equal spans must agree, venues must share a place word,
    house numbers must not conflict, and every significant word of the copy's
    title (ignoring an appended city) must appear in the organiser's title
    under the same lead word. A copy that adds words ("Kuratorenführung") stays a separate
    programme point; two-word formats ("Öffentliche Führung") are too generic.
    """
    copy, primary = sorted((left, right), key=lambda row: _impl_dedup_rules.source_authority(row.get("source", "")))
    if (
        _impl_dedup_rules.source_authority(copy.get("source", "")) not in {1, 2}
        or _impl_dedup_rules.source_authority(primary.get("source", "")) != 3
    ):
        return False
    city = comparison_text(copy.get("city", ""))
    copy_bounds = _date_bounds(copy)
    primary_bounds = _date_bounds(primary)
    if (
        not city or city != comparison_text(primary.get("city", ""))
        or not copy_bounds or not primary_bounds
        or not primary_bounds[0] <= copy_bounds[0] <= copy_bounds[1] <= primary_bounds[1]
    ):
        return False
    if (
        copy_bounds == primary_bounds
        and copy.get("start_at") and primary.get("start_at")
        and not _same_explicit_start(copy.get("start_at"), primary.get("start_at"))
    ):
        return False
    copy_units = _concrete_numeric_units(str(copy.get("venue_address", "")))
    primary_units = _concrete_numeric_units(str(primary.get("venue_address", "")))
    if copy_units and primary_units and not copy_units & primary_units:
        return False
    # Renamed venues still share a place word ("Poppelsdorf", "Spich"), or the
    # copy's venue names a place in the organiser's title ("Bad Godesberger").
    municipality = set(_normalized_city(city).split())
    copy_place, primary_place = (
        {word for word in _venue_comparison_text(row).split() if len(word) >= 3} - municipality
        for row in (copy, primary)
    )
    if copy_place and primary_place and not (
        copy_place & (primary_place | set(comparison_text(primary.get("title", "")).split()))
    ):
        return False
    copy_words = _significant_title_words(copy.get("title", ""))
    primary_words = _significant_title_words(primary.get("title", ""))
    city_words = set(city.split()) - set(primary_words)
    return (
        len(copy_words) >= 3
        and bool(primary_words) and copy_words[0] == primary_words[0]
        and all(
            word in city_words
            or any(word.startswith(other) or other.startswith(word) for other in primary_words)
            for word in copy_words
        )
    )


def _same_publisher_copy_matches(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    """Match one publisher listing an event in two of its own calendars.

    Troisdorf files its Oktoberfest under general events (doors, 16:30) and
    under the Stadthalle (show, 17:30) with the same copy. A shared opening
    passage plus close starts at one venue identify the occurrence; matinee
    and evening performances are further apart and stay separate.
    """
    if not left.get("source") or left.get("source") != right.get("source"):
        return False
    left_bounds = _date_bounds(left)
    right_bounds = _date_bounds(right)
    if not left_bounds or not right_bounds or left_bounds[0] != right_bounds[0]:
        return False
    try:
        starts = [datetime.fromisoformat(str(row["start_at"]).replace("Z", "+00:00")) for row in (left, right)]
    except (KeyError, ValueError, TypeError):
        return False
    if abs(starts[0] - starts[1]) > timedelta(hours=1):
        return False
    left_copy = comparison_text(str(left.get("description") or ""))
    right_copy = comparison_text(str(right.get("description") or ""))
    shorter, longer = sorted((left_copy, right_copy), key=len)
    return (
        len(shorter) >= 200 and shorter[:200] in longer
        and _titles_match(left, right)
        and _locations_compatible(left, right)
    )


def _pre_programme_occurrence(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    """Match a venue listing that starts with its introduction.

    The Bundeskunsthalle announces a concert from its 18:45 pre-concert talk
    to 21:30; the Beethovenfest lists the same concert at 19:30. Accept the
    later start at most an hour into the earlier listing's short interval, at
    one registered venue, in one category, with contained title words. An
    all-day exhibition interval is too long to absorb a tour on that day.
    """
    venue_id = str(left.get("venue_id") or "").strip()
    if (
        left.get("source") == right.get("source")
        or not venue_id
        or venue_id != str(right.get("venue_id") or "").strip()
        or not left.get("category_key")
        or left.get("category_key") != right.get("category_key")
    ):
        return False
    try:
        early, late = sorted(
            (left, right),
            key=lambda row: datetime.fromisoformat(str(row["start_at"]).replace("Z", "+00:00")),
        )
        early_start = datetime.fromisoformat(str(early["start_at"]).replace("Z", "+00:00"))
        late_start = datetime.fromisoformat(str(late["start_at"]).replace("Z", "+00:00"))
        early_end = datetime.fromisoformat(str(early["end_at"]).replace("Z", "+00:00"))
    except (KeyError, ValueError, TypeError):
        return False
    if not (
        timedelta(0) < late_start - early_start <= timedelta(hours=1)
        and late_start < early_end
        and early_end - early_start <= timedelta(hours=4)
    ):
        return False
    shorter, longer = sorted(
        (_significant_title_words(left.get("title", "")), _significant_title_words(right.get("title", ""))),
        key=len,
    )
    return len(shorter) >= 2 and set(shorter) <= set(longer)


def events_are_duplicates(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    """Return whether two canonical records represent the same occurrence."""
    performance.count("dedup_comparisons")
    if (
        _reviewed_telekom_market_occurrence_matches(left, right)
        or _reviewed_source_conflict_matches(left, right)
        or _performer_appearance_matches(left, right)
    ):
        return True
    # Distinct dates of the reviewed tour must survive until a full schedule
    # arrives. The generic range and title match would drop one of their IDs.
    if (
        "winterwerkstatt" in str(left.get("title") or "").casefold()
        and _reviewed_occurrence_alias_family(left) == "alfter-winterwerkstatt-tours-2026-27"
        and _reviewed_occurrence_alias_family(right) == "alfter-winterwerkstatt-tours-2026-27"
    ):
        return False
    left_years = set(re.findall(r"\b(?:19|20)\d{2}\b", str(left.get("title", ""))))
    right_years = set(re.findall(r"\b(?:19|20)\d{2}\b", str(right.get("title", ""))))
    left_without_year = tuple(
        token for token in comparison_text(left.get("title", "")).split()
        if not re.fullmatch(r"(?:19|20)\d{2}", token)
    )
    right_without_year = tuple(
        token for token in comparison_text(right.get("title", "")).split()
        if not re.fullmatch(r"(?:19|20)\d{2}", token)
    )
    same_yearless_title = bool(
        left_without_year and left_without_year == right_without_year
    )
    recurring_edition = bool(
        same_yearless_title
        and re.search(
            r"(?:sommer|stadtteil|strassen|straßen|dorf|wein|kunst|abend)fest$",
            " ".join(left_without_year),
        )
    )
    # Only two stated years can conflict: "Tag der Feuerwehr 2026" and an
    # undated "Tag der Feuerwehr" on the same date are one occurrence.
    if (
        same_yearless_title
        and left_years
        and right_years
        and left_years != right_years
        and not recurring_edition
        and not _same_funfair_title_identity(left, right)
    ):
        return False
    if (
        _series_tokens(left.get("title", ""))
        != _series_tokens(right.get("title", ""))
        and not _same_funfair_title_identity(left, right)
    ):
        return False
    left_link = _normalized_link_key(left.get("link", ""))
    right_link = _normalized_link_key(right.get("link", ""))
    same_detail_occurrence = bool(
        left_link
        and left_link == right_link
        and left.get("source") != right.get("source")
        and _titles_match(left, right)
        and _date_bounds(left) == _date_bounds(right)
        and (
            not left.get("start_at")
            or not right.get("start_at")
            or _same_explicit_start(left.get("start_at"), right.get("start_at"))
        )
    )
    return (
        same_detail_occurrence
        or _same_timed_venue_occurrence(left, right)
        or _pre_programme_occurrence(left, right)
        or _secondary_copy_matches(left, right)
        or _same_publisher_copy_matches(left, right)
        or _secondary_calendar_schedule_matches(left, right)
        or _same_registered_venue_occurrence(left, right)
        or (
            _same_occurrence(left, right)
            and (
                _titles_match(left, right)
                or _aggregator_title_variant_matches(left, right)
                or _venue_qualified_aggregator_title_matches(left, right)
            )
        )
    )


def _municipality(event: Mapping[str, Any]) -> str:
    return _normalized_city(str(event.get("city") or "").split("-", 1)[0])


def duplicate_candidates(events: Sequence[Mapping[str, Any]], *, limit: int = 50) -> list[dict[str, Any]]:
    """List published cross-source pairs that look like one occurrence.

    Deduplication merges only on strong evidence. Pairs with the same date and
    a matching title in one municipality or venue that it kept apart usually
    disagree on time or venue; one source is wrong and needs review. Each
    reviewed pair belongs in a regression test, not in a new special rule.
    """
    by_date: dict[str, list[Mapping[str, Any]]] = {}
    for event in events:
        if event.get("status", "scheduled") == "scheduled":
            by_date.setdefault(str(event.get("start_date") or ""), []).append(event)
    candidates = []
    for day, day_events in sorted(by_date.items()):
        for index, left in enumerate(day_events):
            left_words = _significant_title_words(left.get("title", ""))
            for right in day_events[index + 1:]:
                if left.get("source") == right.get("source"):
                    continue
                right_words = _significant_title_words(right.get("title", ""))
                shorter, longer = sorted((left_words, right_words), key=len)
                same_title = normalize_title(left.get("title", "")) == normalize_title(right.get("title", ""))
                contained = len(shorter) >= 2 and shorter[0] == longer[0] and set(shorter) <= set(longer)
                same_place = _venue_heads_overlap(left, right) or (
                    _municipality(left) and _municipality(left) == _municipality(right)
                )
                if not ((same_title or contained) and same_place):
                    continue
                left_start, right_start = left.get("start_at") or "", right.get("start_at") or ""
                conflict = (
                    "time" if left_start and right_start and not _same_explicit_start(left_start, right_start)
                    else "venue" if not _venue_heads_overlap(left, right)
                    else "title"
                )
                candidates.append({
                    "date": day,
                    "conflict": conflict,
                    "event_ids": [left.get("event_id", ""), right.get("event_id", "")],
                    "sources": [left.get("source", ""), right.get("source", "")],
                    "titles": [left.get("title", ""), right.get("title", "")],
                    "venues": [left.get("venue", ""), right.get("venue", "")],
                    "times": [left.get("time", ""), right.get("time", "")],
                })
                if len(candidates) >= limit:
                    return candidates
    return candidates
