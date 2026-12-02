"""Structured regional feeds that are not large enough for dedicated modules."""

import re
import xml.etree.ElementTree as ET
from datetime import datetime
from typing import Any

from .. import common, http, run_state
from . import regional_common as rc

_NEUNKIRCHEN_ICAL = "https://www.wir-nkse.de/termine.ics"
_NEUNKIRCHEN_ID = "neunkirchen-seelscheid"
_UNKEL_RSS = "https://rhein.info/?post_type=event&feed=eventical"
_UNKEL_ID = "vg-unkel"
_UNKEL_EVENTS_URL = "https://rhein.info/unkel/"


def fetch() -> list:
    events = []
    events.extend(_fetch_neunkirchen_seelscheid())
    events.extend(_fetch_unkel_rss())
    return rc.dedupe([ev for ev in events if "abgesagt" not in ev["title"].lower()])


def _read_neunkirchen_calendar(url: str, **kwargs: Any) -> str:
    body = http.fetch_url(url, **kwargs)
    lines = body.strip().splitlines()
    if (not lines or lines[0] != "BEGIN:VCALENDAR" or lines[-1] != "END:VCALENDAR"
            or "VERSION:2.0" not in lines
            or lines.count("BEGIN:VEVENT") != lines.count("END:VEVENT")):
        http._record_endpoint(url, parser_type="ical", parser_empty=True)
        raise rc.ParserEmptyError("expected a complete iCalendar feed")
    return body


def _fetch_neunkirchen_seelscheid() -> list:
    try:
        events = common.fetch_ical(
            _NEUNKIRCHEN_ICAL,
            "Neunkirchen-Seelscheid",
            "Neunkirchen-Seelscheid",
            "neunkirchen-seelscheid lokal markt kultur",
            0.9,
            source_id=_NEUNKIRCHEN_ID,
            fetcher=_read_neunkirchen_calendar,
            empty_calendar_is_valid=True,
        )
    except Exception as e:
        run_state.log_source_error("Neunkirchen-Seelscheid", e, source_id=_NEUNKIRCHEN_ID)
        return []
    finally:
        http._record_endpoint(_NEUNKIRCHEN_ICAL, source_id=_NEUNKIRCHEN_ID)
    # The linked organiser page gives daily hours; the feed spans both days overnight.
    for event in events:
        if (
            event.get("link") == "https://www.wir-nkse.de/veranstaltungen/romantik-weihnachtsmarkt/"
            and event.get("start_at") == "2026-12-12T15:00+01:00"
            and event.get("end_at") == "2026-12-13T18:00+01:00"
            and event.get("status", "scheduled") == "scheduled"
        ):
            event.update(
                daily_schedule=[
                    {"date": "2026-12-12", "start_at": event["start_at"], "end_at": "2026-12-12T21:00+01:00"},
                    {"date": "2026-12-13", "start_at": "2026-12-13T11:00+01:00", "end_at": event["end_at"]},
                ],
                time="", start_at="", end_at="",
            )
        elif (
            event.get("link") == "https://www.wir-nkse.de/veranstaltungen/winterzauber-scherpemich/"
            and event.get("start_date") == "2026-12-19"
        ):
            # The migration changed both the title and URL of this published occurrence.
            event["preserved_event_id"] = "winterzauber-2026-bce0fa3ced"
    return events


def _fetch_unkel_rss() -> list:
    try:
        body = http.fetch_url(
            _UNKEL_RSS,
            timeout=25,
            accept="application/rss+xml,application/xml;q=0.9,*/*;q=0.8",
            sec_fetch_mode="no-cors",
            sec_fetch_dest="empty",
        )
        # The public feed needs no DTD or entity declarations.
        if "<!DOCTYPE" in body:
            raise rc.ParserEmptyError("unexpected RSS document type")
        root = ET.fromstring(body)
        channel = root.find("channel")
        if root.tag != "rss" or channel is None or not channel.findtext("title"):
            raise rc.ParserEmptyError("expected an RSS channel")
    except Exception as e:
        run_state.log_source_error("VG Unkel", e, source_id=_UNKEL_ID)
        return []
    finally:
        http._record_endpoint(_UNKEL_RSS, source_id=_UNKEL_ID)

    items = channel.findall("item")
    events = [event for item in items if (event := _event_from_unkel_item(item))]
    http._record_endpoint(
        _UNKEL_RSS, parser_type="rss", candidate_count=len(items),
        parsed_event_count=len(events), parser_empty=False,
    )
    return events


def _event_from_unkel_item(item: ET.Element) -> dict | None:
    title = item.findtext("title") or ""
    # The RSS feed exposes the actual event detail URL.  Keeping the shared
    # overview here used to prevent the universal detail pass from reaching
    # the event copy and made every occurrence look like the same document.
    link = (item.findtext("link") or "").strip() or _UNKEL_EVENTS_URL
    desc = item.findtext("description") or ""
    text = rc.clean(desc)
    if not any(place in f"{title} {text} {link}".lower()
               for place in ("unkel", "rheinbreitbach", "bruchhausen", "erpel")):
        return None

    start = rc.parse_dt(text)
    if not start:
        return None
    lines = [part.strip() for part in re.split(r"<br\s*/?>", desc) if rc.clean(part)]
    end = _unkel_end_date(lines[0] if lines else "", start)
    venue = rc.clean(lines[1]) if len(lines) > 1 else ""
    time_text = rc.time_text(text)
    if time_text in {"0:00", "00:00"}:
        time_text = ""
    description = _unkel_description(title, start, lines, time_text, end)
    return common.make_event(
        title,
        rc.with_time(start, text),
        end,
        venue,
        rc.city_from_text(text, "Unkel"),
        description,
        link,
        "VG Unkel",
        "unkel mittelrhein kultur konzert markt",
        0.86,
        time_text,
        source_id=_UNKEL_ID,
    )


def _unkel_end_date(date_line: str, start: datetime) -> datetime | None:
    """Events Manager writes multi-day runs as ``A - B - <times>`` in the first line."""
    parts = [part.strip() for part in rc.clean(date_line).split(" - ")]
    end = common.parse_date(parts[1]) if len(parts) > 1 else None
    return end if end and end.date() > start.date() else None


def _unkel_description(title: str, start: datetime, lines: list[str], time_text: str, end: datetime | None = None) -> str:
    date_label = start.strftime("%d.%m.%Y") if start else ""
    schedule = f" am {date_label}" if date_label else ""
    if end:
        # The feed's clock range may cover each day or the whole run; do not guess.
        schedule = f" vom {date_label} bis {end.strftime('%d.%m.%Y')}"
    elif time_text:
        times = re.findall(r"\d{1,2}:\d{2}", time_text)
        if len(times) >= 2:
            schedule += f" von {times[0]} bis {times[1]} Uhr"
        elif times:
            schedule += f" um {times[0]} Uhr"

    location_parts = []
    for raw_part in lines[1:]:
        part = rc.clean(raw_part)
        if part and part not in location_parts:
            location_parts.append(part)
    location = f" im {', '.join(location_parts)}" if location_parts else " in Unkel"
    return f"„{rc.clean(title)}“ findet{schedule}{location} statt."
