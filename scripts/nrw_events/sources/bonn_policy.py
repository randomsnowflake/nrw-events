"""Shared official Bonn URL and reviewed occurrence rules."""
import re
from datetime import date, timedelta
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .. import reviewed_corrections
from ..dates import parse_iso_date
from ..run_state import runtime_window
from ..runtime import RunContext


def _active_reviewed_map(group: str, context: RunContext | None = None) -> dict[tuple[str, ...], object]:
    return {
        tuple(str(value) for value in entry["match"]): entry["value"]
        for entry in reviewed_corrections.active_entries(group, (context.window if context else runtime_window()).start)
    }


def _clean_event_href(href: str) -> str:
    """Remove Bonn's transient signature while preserving functional queries."""
    parsed = urlsplit(href)
    query = parse_qsl(parsed.query, keep_blank_values=True)
    query = [
        (key, value)
        for key, value in query
        if not (key == "p" and value.casefold().startswith("sig:"))
    ]
    return urlunsplit(
        (*parsed[:3], urlencode(query), parsed.fragment)
    )



_SCHEMA_WEEKDAYS = {
    name: index for index, name in enumerate(("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"))
}


def _clock(value: str) -> str:
    match = re.fullmatch(r"(\d{1,2}):(\d{2})(?::\d{2})?", (value or "").strip())
    if not match or (int(match.group(1)), int(match.group(2))) == (0, 0):
        return ""
    return f"{int(match.group(1)):02d}:{match.group(2)}"


def _schedule_occurrences(schedules: list, first_day: date, last_day: date) -> list[tuple[date, str, str]]:
    """Expand schema.org Schedules into (day, start, end) inside the window.

    Only single days and daily/weekly repeats are expanded; any other shape
    returns [] so the caller keeps just the occurrence the calendar listed.
    """
    occurrences: set[tuple[date, str, str]] = set()
    for schedule in schedules:
        if not isinstance(schedule, dict):
            return []
        start = parse_iso_date(str(schedule.get("startDate") or ""))
        end = parse_iso_date(str(schedule.get("endDate") or "")) or start
        if not start or not end or end < start:
            return []
        by_day = schedule.get("byDay") or []
        names = [str(day).rsplit("/", 1)[-1] for day in ([by_day] if isinstance(by_day, str) else by_day)]
        if any(name not in _SCHEMA_WEEKDAYS for name in names):
            return []
        weekdays = {_SCHEMA_WEEKDAYS[name] for name in names}
        frequency = schedule.get("repeatFrequency")
        if start.date() == end.date():
            weekdays = {start.weekday()}
        elif frequency == "P1W":
            weekdays = weekdays or {start.weekday()}
        elif frequency == "P1D":
            weekdays = weekdays or set(range(7))
        else:
            return []
        except_dates = schedule.get("exceptDate") or []
        excluded = {
            parsed.date()
            for value in ([except_dates] if isinstance(except_dates, str) else except_dates)
            if (parsed := parse_iso_date(str(value)))
        }
        clocks = (_clock(str(schedule.get("startTime") or "")), _clock(str(schedule.get("endTime") or "")))
        day = max(start.date(), first_day)
        while day <= min(end.date(), last_day):
            if day.weekday() in weekdays and day not in excluded:
                occurrences.add((day, *clocks))
            day += timedelta(days=1)
    return sorted(occurrences)
