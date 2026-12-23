"""One-day courses, talks and tours of the VHS Bonn from its course sitemap.

The theme pages list courses by date but leave out talks without a theme, and
robots.txt closes the search and the calendar export. Only the sitemap names every
course, so each course page is read once, and again on the days its date matters.
"""

import re
from datetime import datetime
from html import unescape

from .. import detail_cache, event_builder, http, run_state, text
from ..models import RawEvent
from . import regional_common as rc

_SOURCE = "VHS Bonn"
_SOURCE_ID = "vhs-bonn"
_SITEMAP = "https://vhs-bonn.de/sitemap.xml"
_CACHE = "vhs-bonn-course-v2"
# The first digit is the department. 3 and 4 are language courses, 9 holds internal
# room bookings; "ON" marks online courses, "DF" training for the VHS's own teachers.
_COURSE = re.compile(r"<loc>\s*(https://vhs-bonn\.de/kurs/[A-Z][12567]\w*(?<!ON)(?<!DF))\s*</loc>")
# A page takes about two seconds; a new semester therefore fills up over a few nights.
_NEW_PAGES_PER_RUN = 100


def _moment(page: str, label: str) -> datetime | None:
    match = re.search(
        rf"{label}:\s*</div>\s*\w+\.\s*(\d{{2}}\.\d{{2}}\.\d{{4}})\s*<br\s*/?>\s*(\d{{2}}:\d{{2}})\s*Uhr", page)
    return datetime.strptime(" ".join(match.groups()), "%d.%m.%Y %H:%M") if match else None


def _session(page: str) -> tuple[datetime, datetime] | None:
    """Return start and end of a one-day course; a series prints a table of sessions instead."""
    start, end = _moment(page, "Start"), _moment(page, "Ende")
    return (start, end) if start and end and start.date() == end.date() else None


def _place(page: str) -> tuple[str, str]:
    """Return venue and address from the "Ort" box, which is structured or one free line."""
    name, street, city, room = (
        rc.first_group_clean(rf'<span class="venue{part}">(.*?)</span>', page)
        for part in ("Name", "Street", "City", "Number")
    )
    if not (name or street):
        line = rc.first_group_clean(r"<strong>\s*Ort:\s*</strong>\s*<div[^>]*>(.*?)</div>", page)
        name, _, street = line.partition(", ")
    if name.startswith("Mülheimer Platz 1"):  # "Mülheimer Platz 1, Garten der Bildung"
        name, street, room = "VHS", "Mülheimer Platz 1", name.partition(", ")[2] or street.removeprefix(name).strip(", ")
    if name == "VHS":
        name = "Haus der Bildung" if street == "Mülheimer Platz 1" else "VHS Bonn"
    elif re.search(r"\d\s?[a-z]?$", name):  # a bare street and number names no place
        name, street = "", street if name == street else f"{name}, {street}"
    address = ", ".join(part for part in (street, room, city) if part)
    return re.sub(r"^Treff(?:punkt)?:\s*", "", name), address


def event_from_page(page: str, url: str) -> RawEvent | None:
    session = _session(page)
    heading = re.search(r"<h1[^>]*>(.*?)(?:<small[^>]*>(.*?)</small>\s*)?</h1>", page, re.S)
    status = rc.first_group(r'<i class="bk-icon ([^"]*)"', page)
    if not (session and heading) or "coursecancelled" in status or "coursecompleted" in status:
        return None
    start, end = session
    title, subtitle = (rc.clean(part or "") for part in heading.groups())
    venue, address = _place(page)
    event = event_builder.make_event(
        f"{title.rstrip(' :')} – {subtitle}" if subtitle else title, start, end, venue,
        rc.city_from_text(address, "Bonn"),
        text.concise_description(rc.clean_blocks(rc.first_group(r'course-desc">\s*<div>(.*?)</div>', page)) or subtitle),
        url, _SOURCE, "Vortrag Bildung", 1.0,
        time_text=f"{start:%H:%M}–{end:%H:%M}", source_id=_SOURCE_ID,
    )
    if not event:
        return None
    event["_detail_page_enriched"] = True  # type: ignore[typeddict-unknown-key]  # this is the detail page
    if address:
        event["venue_address"] = address
    if fee := rc.first_group_clean(r'<span class="fs-2">(.*?)</span>', page):
        event["price"] = "kostenlos" if fee == "Entgeltfrei" else fee
    if "bk-av-soldout" in status:
        event["availability"] = "SoldOut"
    return event


def _course(url: str, *, cached: bool) -> RawEvent | None:
    """Read one course; a cached page only decides whether its day is in the window.

    shortcut: a course moved into the window is noticed when its cached page expires;
    use the sitemap's lastmod once it is known to follow real edits.
    """
    page = detail_cache.fetch_detail_url(url, cache_namespace=_CACHE, timeout=20)
    session = _session(page)
    if not (session and event_builder.window_contains(*session)):
        return None
    return event_from_page(http.fetch_url(url, timeout=20) if cached else page, url)


def events_from_sitemap(sitemap: str) -> list:
    events = []
    new_pages = 0
    for url in sorted(set(_COURSE.findall(sitemap))):
        cached = detail_cache.is_detail_cached(url, cache_namespace=_CACHE)
        if not cached:
            if new_pages == _NEW_PAGES_PER_RUN:
                continue
            new_pages += 1
        try:
            event = _course(url, cached=cached)
        except Exception as exc:
            run_state.log_source_error(f"{_SOURCE} course", exc, source_id=_SOURCE_ID)
            continue
        if event:
            events.append(event)
    return events


def _course_sitemap(url: str, *, timeout: int) -> str:
    """Join every course section; the index starts a new one after 1,000 courses."""
    links = re.findall(r"<loc>([^<]*sitemap=courses[^<]*)</loc>", http.fetch_url(url, timeout=timeout))
    if not links:
        raise rc.ParserEmptyError("VHS sitemap names no course section")
    return "\n".join(http.fetch_url(unescape(link), timeout=timeout) for link in links)


def fetch() -> list:
    return rc.fetch_html_events(
        _SOURCE, _SITEMAP, events_from_sitemap, timeout=45, source_id=_SOURCE_ID, fetcher=_course_sitemap,
        # Between semesters no course may fall into the window; a sitemap without courses is a fault.
        empty_is_healthy=lambda sitemap: bool(_COURSE.search(sitemap)),
    )
