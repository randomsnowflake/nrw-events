"""Independent Bonn sport teaser contract and bounded detail enrichment."""
import re
from collections.abc import Callable
from datetime import datetime
from typing import cast

from .. import common, detail_enrichment
from ..models import RawEvent
from ..normalization import comparison_text
from . import regional_common as rc
from .bonn_policy import _active_reviewed_map, _clean_event_href, _schedule_occurrences

_SPORTS_URL = "https://www.bonn.de/bonn-erleben/aktiv-und-unterwegs/sportveranstaltungen.php"

def _parse_sport_time(text: str) -> str:
    m = re.search(r"(\d{1,2}):(\d{2})", text or "")
    return f"{int(m.group(1)):02d}:{m.group(2)}" if m else ""


def events_from_sport_teasers(html: str) -> list:
    """Parse the Bonn.de Sportveranstaltungen teaser list into dated events."""
    source = "Bonn.de Sports"
    events, seen = [], set()
    for body in rc.class_tag_blocks(html, "article", "SP-Teaser"):
        href = rc.attribute_from_class_tag(body, "a", "SP-Teaser__inner", "href")
        title_m = re.search(r'<h1[^>]+class="[^"]*SP-Teaser__headline[^"]*"[^>]*>(.*?)</h1>', body, re.S | re.I)
        cat_m = re.search(r'<span[^>]+class="[^"]*SP-Kicker__text[^"]*"[^>]*>(.*?)</span>', body, re.S | re.I)
        if not (href and title_m):
            continue
        title = common.clean_html(title_m.group(1))
        category = common.clean_html(cat_m.group(1) if cat_m else "Sport") or "Sport"
        link = common.urllib.parse.urljoin(
            "https://www.bonn.de", _clean_event_href(href),
        )
        for date_text, time_raw in re.findall(
            r'<span[^>]+class="[^"]*SP-Scheduling__date[^"]*"[^>]*>\s*(\d{2}\.\d{2}\.\d{4})\s*</span>'
            r'(?:\s*<span[^>]+class="[^"]*SP-Scheduling__time[^"]*"[^>]*>\s*([^<]*?)\s*</span>)?',
            body, re.S | re.I,
        ):
            start = common.parse_date(date_text)
            time_text = _parse_sport_time(common.clean_html(time_raw))
            if start and time_text:
                hour, minute = map(int, time_text.split(":"))
                start = start.replace(hour=hour, minute=minute)
            key = (title.lower(), start.strftime("%Y-%m-%d") if start else date_text, time_text)
            if key in seen:
                continue
            seen.add(key)
            ev = common.make_event(
                title, start, start, "", "Bonn",
                common.factual_event_description(
                    title, date_value=start, time_text=time_text, city="Bonn"),
                link, source, category, trust=0.8, time_text=time_text,
            )
            if ev:
                events.append(ev)
    return events


def _apply_reviewed_sport_occurrence_corrections(events: list[dict]) -> list[dict]:
    """Collapse BonnFest teaser rows into the official 25–27 September range."""
    corrected: list[dict] = []
    seen: set[tuple[str, str, str, str]] = set()
    primary_urls = _active_reviewed_map("bonn_press_primary_urls")
    overrides = _active_reviewed_map("bonn_press_overrides")
    bonnfest_key = next(
        (key for key in primary_urls if key[0].casefold().startswith("bonnfest")),
        None,
    )
    bonnfest_start = datetime.fromisoformat(bonnfest_key[1]) if bonnfest_key else None
    bonnfest_end = datetime.fromisoformat(bonnfest_key[2]) if bonnfest_key else None
    for event in events:
        candidate = dict(event)
        event_date = common.parse_iso_date(str(candidate.get("start_date") or ""))
        detail_path = common.urllib.parse.urlparse(str(candidate.get("link") or "")).path
        if (
            bonnfest_key is not None
            and common.clean_html(str(candidate.get("title") or "")) == bonnfest_key[0]
            and event_date
            and bonnfest_start
            and bonnfest_end
            and bonnfest_start.date() <= event_date.date() <= bonnfest_end.date()
            and detail_path == common.urllib.parse.urlparse(
                str(primary_urls[bonnfest_key])
            ).path
        ):
            candidate.update({
                "date": bonnfest_key[1],
                "start_date": bonnfest_key[1],
                "end_date": bonnfest_key[2],
                "time": "",
                "start_at": "",
                "end_at": "",
                "all_day": True,
                "description_html": "",
                "description_source": "generated",
            })
            override = overrides.get(bonnfest_key)
            if isinstance(override, dict):
                candidate.update(override)
        key = (
            common.clean_html(str(candidate.get("title") or "")).casefold(),
            str(candidate.get("start_date") or ""),
            str(candidate.get("end_date") or ""),
            str(candidate.get("link") or ""),
        )
        if key in seen:
            continue
        seen.add(key)
        corrected.append(candidate)
    return corrected


def _sport_detail_occurrences(events: list[dict], document: str) -> list[dict]:
    """Complete an exact municipal schedule when it agrees with the teaser starts."""
    first = events[0]
    title = comparison_text(first["title"])
    if any(comparison_text(event["title"]) != title for event in events):
        return events
    matches = [
        item for item in common.jsonld_event_items(document, optional=True)
        if comparison_text(str(item.get("name") or "")) == title
    ]
    if len(matches) != 1:
        return events
    schedules = matches[0].get("eventSchedule")
    if isinstance(schedules, dict):
        schedules = [schedules]
    if not isinstance(schedules, list):
        return events

    listed = {(event["start_date"], event["time"].split("–", 1)[0]): event for event in events}
    window = common.runtime_window()
    parsed = _schedule_occurrences(schedules, window.start.date(), window.end.date())
    first_day = min(listed)[0]
    valid = [
        (day.isoformat(), start, end) for day, start, end in parsed
        if start and end and start < end and day.isoformat() >= first_day
    ]
    slots = {
        (day, start): end for day, start, end in valid
    }
    if len(slots) != len(valid) or not listed.keys() <= slots.keys():
        return events

    occurrences = []
    for (day, start), end in slots.items():
        start_at = datetime.fromisoformat(f"{day}T{start}")
        end_at = datetime.fromisoformat(f"{day}T{end}")
        event = listed.get((day, start))
        if event is None:
            event = common.make_event(
                first["title"], start_at, end_at, "", "Bonn",
                common.factual_event_description(first["title"], date_value=start_at, time_text=start, city="Bonn"),
                first["link"], first["source"], first["category"], trust=0.8, time_text=f"{start}–{end}",
            )
        elif not event.get("end_at"):
            event = {**event, "time": f"{start}–{end}",
                     "end_at": end_at.replace(tzinfo=common.LOCAL_TIMEZONE).isoformat()}
        if event:
            occurrences.append(event)
    return occurrences


def _enrich_sport_details(events: list[dict], detail_fetcher: Callable[[str], str]) -> list[dict]:
    """Recover the official location and any sessions beyond the teaser's limit."""
    enriched = []
    by_link: dict[str, list[dict]] = {}
    for event in events:
        event_date = common.parse_iso_date(str(event.get("start_date") or ""))
        if event.get("venue") or not event.get("link") or not common.window_contains(event_date):
            enriched.append(event)
        else:
            by_link.setdefault(event["link"], []).append(event)

    for link, group in by_link.items():
        try:
            document = detail_fetcher(link)
            occurrences = _sport_detail_occurrences(group, document)
            updates: list[dict] = []
            for event in occurrences:
                locked = cast(RawEvent, {**event, "identity_venue": "", "identity_venue_locked": True})
                context = detail_enrichment.extract_detail_context(document, locked)
                updates.append(dict(detail_enrichment.apply_detail_context(locked, context)))
            enriched.extend(updates)
        except Exception as exc:  # noqa: PERF203 - one unavailable page must not drop other fixtures
            common.log_source_error("Bonn.de Sports detail", exc)
            enriched.extend({**event, "identity_venue": "", "identity_venue_locked": True} for event in group)
    return enriched


def fetch_sports() -> list:
    source = "Bonn.de Sports"
    try:
        events = events_from_sport_teasers(common.fetch_url(_SPORTS_URL, timeout=20))
        return _apply_reviewed_sport_occurrence_corrections(
            _enrich_sport_details(
                events,
                lambda url: common.fetch_detail_url(
                    url,
                    cache_namespace="bonn-sports-detail",
                    timeout=15,
                    retry_attempts=1,
                ),
            ),
        )
    except Exception as e:
        common.log_source_error(source, e)
        return []

