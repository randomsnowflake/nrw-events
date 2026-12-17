"""Replace the city's repeated placeholder clocks with the circus's dated shows."""

from datetime import datetime
from typing import Any

from .. import detail_cache, http, run_state
from ..dates import LOCAL_TIMEZONE
from ..event_builder import window_contains
from ..identity import event_id
from ..jsonld import jsonld_event_items

_CITY_URL = (
    "https://www.bonn.de/veranstaltungskalender/veranstaltungen/hauptkalender/"
    "extern/Bonner-Wehnachtscircus"
)
_PLAYBILL_URL = "https://www.bonner-weihnachtscircus.de/spielplan"
_FIRST_DAY = "2026-12-17"
_LAST_DAY = "2027-01-03"
_SHOW_COUNT = 37
_PREMIERE_ID = "bonner-weihnachtscircus-5f1a85999b"


def _city_circus(event: dict) -> bool:
    link = str(event.get("link") or "").split("?", 1)[0].split("#", 1)[0].rstrip("/")
    return (
        link.removesuffix(".php") == _CITY_URL
        and _FIRST_DAY <= str(event.get("start_date", "")) <= _LAST_DAY
    )


def _shows(html: str) -> list[tuple[datetime, datetime, str]]:
    """Parse one complete edition before replacing any municipal records."""
    shows = []
    for item in jsonld_event_items(html, optional=True):
        if "Bonner Weihnachtscircus" not in str(item.get("name", "")):
            continue
        start = datetime.fromisoformat(item["startDate"])
        end = datetime.fromisoformat(item["endDate"])
        if start.utcoffset() is None or end.utcoffset() is None:
            raise ValueError("The circus playbill needs zoned show times")
        start = start.astimezone(LOCAL_TIMEZONE)
        end = end.astimezone(LOCAL_TIMEZONE)
        status = item.get("eventStatus", "").removeprefix("https://schema.org/")
        if (
            not _FIRST_DAY <= start.date().isoformat() <= _LAST_DAY
            or end <= start
            or status not in {"EventScheduled", "EventCancelled", "EventPostponed"}
        ):
            raise ValueError("Unexpected show date, duration or status in the circus playbill")
        shows.append((start, end, status))
    days = {start.date() for start, _, _ in shows}
    starts = {start for start, _, _ in shows}
    duration = datetime.fromisoformat(_LAST_DAY) - datetime.fromisoformat(_FIRST_DAY)
    if len(shows) == len(starts) == _SHOW_COUNT and len(days) == duration.days + 1:
        return sorted(shows)
    raise ValueError("The complete 2026/27 circus playbill was not found")


def reconcile(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    city_rows = [event for event in events if _city_circus(event)]
    if not city_rows:
        return events
    # A municipal cancellation or postponement deserves a review if sources
    # conflict. Retain those notices and leave their days out of the replacement.
    changed_days = {
        event["start_date"] for event in city_rows
        if event.get("status") in {"cancelled", "postponed"}
    }
    try:
        with http._optional_detail_request(_PLAYBILL_URL):
            html = detail_cache.fetch_detail_url(_PLAYBILL_URL, cache_namespace="bonn-circus-playbill", timeout=12)
        shows = _shows(html)
    except Exception as exc:
        run_state.log_source_error("Bonner Weihnachtscircus Spielplan", exc, error_type="OptionalDetailWarning")
        return events

    city_by_day: dict[str, list[dict[str, Any]]] = {}
    for event in city_rows:
        city_by_day.setdefault(event["start_date"], []).append(event)
    template = city_rows[0]
    corrected: list[dict[str, Any]] = []
    for start, scheduled_end, status in shows:
        end = scheduled_end
        day = start.date().isoformat()
        if day in changed_days or not window_contains(start.replace(tzinfo=None), end.replace(tzinfo=None)):
            continue
        day_rows = city_by_day.get(day, [])
        same_clock = next((event for event in day_rows if event.get("start_at", "")[11:16] == start.strftime("%H:%M")), None)
        original = same_clock or (day_rows[0] if day_rows else template)
        if day == "2026-12-31" and start.hour == 20 and status == "EventScheduled":
            # The ticket shop's gala FAQ specifies the show ends around 22:50.
            # Fireworks and the optional foyer programme follow.
            end = start.replace(hour=22, minute=50)
        show = {
            **original,
            "date": day,
            "start_date": day,
            "end_date": end.date().isoformat(),
            "time": f"{start:%H:%M}–{end:%H:%M}",
            "start_at": start.isoformat(timespec="minutes"),
            "end_at": end.isoformat(timespec="minutes"),
            "all_day": False,
            "ongoing": False,
            "identity_time": "",
            "identity_time_locked": False,
            "status": {"EventCancelled": "cancelled", "EventPostponed": "postponed"}.get(status, "scheduled"),
            "link": _PLAYBILL_URL,
            "link_kind": "detail",
            "source_links": [_PLAYBILL_URL, _CITY_URL],
            "previous_event_ids": list((same_clock or {}).get("previous_event_ids") or []),
        }
        if day == _FIRST_DAY and start.strftime("%H:%M") == "19:00":
            # The published premiere was enriched with a corrected venue name.
            show["preserved_event_id"] = _PREMIERE_ID
        corrected.append(show)
    # All legacy URLs lead to the same permanent guide. Keep an alias on the
    # nearest confirmed same-day show for any displaced municipal ID.
    corrected_by_day: dict[str, list[dict[str, Any]]] = {}
    for show in corrected:
        corrected_by_day.setdefault(show["start_date"], []).append(show)
    active_ids = {event_id(show) for show in corrected}
    for old in city_rows:
        old_id = old.get("event_id") or event_id(old)
        day_shows = corrected_by_day.get(old["start_date"])
        old_start = old.get("start_at")
        if old_id not in active_ids and day_shows and old_start:
            start = datetime.fromisoformat(old_start)
            nearest = min(day_shows, key=lambda show: abs(datetime.fromisoformat(show["start_at"]) - start))
            nearest.setdefault("previous_event_ids", []).append(old_id)
    return [
        event for event in events if not _city_circus(event) or event["start_date"] in changed_days
    ] + corrected
