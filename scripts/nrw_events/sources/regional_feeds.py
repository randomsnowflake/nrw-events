"""Structured regional feeds that are not large enough for dedicated modules."""

import re
import xml.etree.ElementTree as ET
from datetime import datetime

from .. import common
from . import regional_common as rc

_NEUNKIRCHEN_ICAL = "https://termine.wir-nkse.de/termine/liste/?ical=1"
_UNKEL_RSS = "https://rhein.info/?post_type=event&feed=eventical"
_UNKEL_EVENTS_URL = "https://rhein.info/unkel/"


def fetch() -> list:
    events = []
    events.extend(_fetch_neunkirchen_seelscheid())
    events.extend(_fetch_unkel_rss())
    return rc.dedupe([ev for ev in events if "abgesagt" not in ev["title"].lower()])


def _fetch_neunkirchen_seelscheid() -> list:
    try:
        events = common.fetch_ical(
            _NEUNKIRCHEN_ICAL,
            "Neunkirchen-Seelscheid",
            "Neunkirchen-Seelscheid",
            "neunkirchen-seelscheid lokal markt kultur",
            0.9,
        )
    except Exception as e:
        common.log_source_error("Neunkirchen-Seelscheid", e)
        return []
    # The organiser encoded Saturday as VEVENT and confirmed Sunday in its description.
    for event in events:
        if (
            event.get("link") == "https://termine.wir-nkse.de/termin/32-romantik-weihnachtsmarkt-am-3-advent/"
            and event.get("start_date") == event.get("end_date") == "2026-12-12"
            and event.get("status", "scheduled") == "scheduled"
            and "Sonntag, 13. Dezember von 11:00 bis 18:00 Uhr" in event.get("description", "")
        ):
            event.update(
                end_date="2026-12-13",
                daily_schedule=[
                    {"date": "2026-12-12", "start_at": event["start_at"], "end_at": event["end_at"]},
                    {"date": "2026-12-13", "start_at": "2026-12-13T11:00+01:00", "end_at": "2026-12-13T18:00+01:00"},
                ],
                time="", start_at="", end_at="",
            )
    return events


def _fetch_unkel_rss() -> list:
    try:
        root = ET.fromstring(common.fetch_url(
            _UNKEL_RSS,
            timeout=25,
            accept="application/rss+xml,application/xml;q=0.9,*/*;q=0.8",
            sec_fetch_mode="no-cors",
            sec_fetch_dest="empty",
        ))
    except Exception as e:
        common.log_source_error("VG Unkel", e)
        return []

    events = []
    for item in root.findall(".//item"):
        ev = _event_from_unkel_item(item)
        if ev:
            events.append(ev)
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
