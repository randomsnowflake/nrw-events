"""SiteKit teaser calendars for municipal sources on the Sitepark CMS."""

import os
import re
import time
import urllib.parse
from datetime import datetime
from functools import partial

from .. import common, components, richtext
from ..jsonld import jsonld_event_status
from . import regional_common as rc

_SOURCE = "SiteKit regional"
_MAX_PAGES = 30
_CALENDARS = [
    ("Brühl", "sitekit-bruehl", "https://www.bruehl.de/tksf/veranstaltungskalender/veranstaltungskalender.php", 0.9),
    ("Wesseling", "sitekit-wesseling", "https://www.wesseling.de/kultur-sport/veranstaltungskalender.php", 0.86),
    ("Frechen", "sitekit-frechen", "https://www.stadt-frechen.de/veranstaltungskalender", 0.9),
    ("Hürth", "sitekit-huerth", "https://www.huerth.de/veranstaltungskalender.php", 0.9),
    ("Erftstadt", "sitekit-erftstadt", "https://www.erftstadt.de/aktuelles/terminkalender.php", 0.9),
    ("Zülpich", "sitekit-zuelpich", "https://www.zuelpich.de/kultur-sport/veranstaltungskalender.php", 0.88),
]


def _pagination_max(html: str) -> int:
    return rc.pagination_max(html)


def _page_url(url: str, page: int) -> str:
    if page <= 1:
        return url
    separator = "&" if "?" in url else "?"
    query = urllib.parse.urlencode({"sp:page[eventSearch-1.form][0]": page})
    return f"{url}{separator}{query}"


def _page_starts_after_window(html: str) -> bool:
    parsed = [
        rc.parse_dt(value)
        for value in re.findall(
            r'class="SP-Scheduling__date"[^>]*>([^<]+)',
            html or "",
            re.I,
        )
    ]
    dates = [value for value in parsed if value]
    return bool(dates) and min(dates) > common.runtime_window().end


def _frechen_empty_calendar(html: str) -> bool:
    # A generic zero-hit message can also belong to the site search.
    result, closed, _ = html.partition('id="eventSearch-1-resultSets"')[2].partition("</section>")
    empty = (
        'data-sp-search-result="{&quot;resultCount&quot;:0,&quot;resultCountMessage&quot;:&quot;0 Treffer&quot;,'
        '&quot;pageCount&quot;:0,&quot;pageCurrent&quot;:1}" id="eventSearch-1-0-result"'
    )
    return (
        html.rstrip().endswith("</html>")
        and html.count('data-sp-search-result="') == 1
        and bool(closed) and empty in result
        and "<span>Ihre Suche ergab keine Treffer.</span>" in result
        and not re.search(r"SP-Teaser|SP-Scheduling|SP-Pagination|/veranstaltungskalender/", html)
    )


def _fetch_calendar(city: str, source_id: str, url: str, trust: float) -> list:
    page_limit = {"value": 1}

    def stop_when(html: str, page: int) -> bool:
        if page == 1:
            page_limit["value"] = min(_pagination_max(html), _MAX_PAGES)
        return _page_starts_after_window(html) or page >= page_limit["value"]

    return rc.fetch_html_events(
        f"{_SOURCE} ({city})",
        url,
        lambda html: _events_from_teasers(html, url, city, trust, source_id),
        timeout=25,
        source_id=source_id,
        empty_is_healthy=_frechen_empty_calendar if source_id == "sitekit-frechen" else False,
        page_urls=_page_url,
        stop_when=stop_when,
        max_pages=_MAX_PAGES,
    )


def _merge_detail_context(event: dict, context: dict[str, str]) -> dict:
    """Replace generated copy, but keep richer prose already scraped from the listing."""
    description = context.get("description", "").strip()
    current = event.get("description", "").strip()
    should_replace = (
        description
        and (
            event.get("description_source") == "generated"
            or len(description) > len(current)
        )
    )
    if should_replace:
        event["description"] = description
        event["description_source"] = "scraped"
        event["description_html"] = context.get("description_html", "")
    else:
        context.pop("description", None)
        context.pop("description_html", None)
    return event


def fetch() -> list:
    events = components.run([
        components.Job(calendar[2], partial(_fetch_calendar, *calendar))
        for calendar in _CALENDARS
    ])
    events = rc.dedupe(events)
    for event in events:
        # A venue recovered for an empty teaser is display enrichment. Lock
        # that original blank so useful location facts never move an already
        # published event URL. Existing teaser venues keep normal identity.
        if not event.get("venue"):
            event["identity_venue"] = ""
            event["identity_venue_locked"] = True
    if components.enabled():
        # Deduplication still precedes enrichment. Keep one shared phase budget
        # and restore the original event order after independent hosts finish.
        deadline = time.monotonic() + max(0.0, min(120.0, float(os.environ.get("NRW_EVENTS_DETAIL_BATCH_TIMEOUT_SECONDS", "120"))))
        groups: dict[str, list[tuple[int, dict]]] = {}
        for index, event in enumerate(events):
            host = urllib.parse.urlsplit(event.get("link", "")).hostname or ""
            groups.setdefault(host, []).append((index, event))
        enriched = components.run([
            components.Job(f"https://{host}", partial(_enrich_group, rows, deadline))
            for host, rows in groups.items()
        ])
        for index, event in enriched:
            if index is None:
                events.append(event)
            else:
                events[index] = event
    else:
        events = _enrich_details(events)
    for event in events:
        if event.get("category_key") != "other":
            continue
        canonical = common.category_taxonomy.categorize_event(
            event.get("category", ""),
            event.get("title", ""),
            event.get("description", ""),
            venue=event.get("venue", ""),
            source=event.get("source", ""),
        )
        event.update({
            "category_key": canonical["key"],
            "category_label": canonical["label"],
            "category_confidence": canonical.get("confidence", 0),
            "category_reason": canonical.get("reason", ""),
        })
    return _correct_categories(events)


def _enrich_group(indexed_events: list, deadline: float) -> list:
    rows = _enrich_details([event for _index, event in indexed_events], batch_timeout=deadline - time.monotonic())
    count = len(indexed_events)
    originals = [(indexed[0], row) for indexed, row in zip(indexed_events, rows[:count], strict=True)]
    return originals + [(None, row) for row in rows[count:]]


def _enrich_details(events: list, *, batch_timeout: float = 120) -> list:
    linked_schedules = {}

    def extract_context(html: str, event: dict) -> dict:
        if _has_dated_wesseling_teaser(event):
            linked_schedules[event["link"]] = _linked_occurrence_times(html, event)
        return _detail_context(html, event.get("city", ""), event.get("title", ""))

    events = rc.enrich_descriptions(
        events,
        source=_SOURCE,
        cache_namespace="regional-sitekit-detail",
        extract_context=extract_context,
        fallback=lambda event: event.get("description", ""),
        needs_enrichment=lambda event: (
            event.get("description_source") == "generated"
            or not event.get("venue")
            or event.get("category_key") == "other"
            or _has_dated_wesseling_teaser(event)
        ),
        detail_fetcher=lambda url: common.fetch_detail_url(
            url,
            cache_namespace="regional-sitekit-detail",
            timeout=15,
            retry_attempts=1,
        ),
        merge_context=_merge_detail_context,
        # Six municipal calendars currently contribute roughly 140 in-window
        # detail pages. The shared 45-second default consistently stops inside
        # Brühl and starves every later municipality of structured venues.
        batch_timeout=batch_timeout,
    )
    # Keep separately listed teasers, even without a date key in their links.
    listed = {
        (_page_url_without_query(event["link"]), event["start_date"])
        for event in events if event.get("source_id") == "sitekit-wesseling"
        and event.get("link") and event.get("start_date")
    }
    additional = []
    for event in events:
        for link, start, end in linked_schedules.get(event.get("link"), []):
            key = (_page_url_without_query(link), start.date().isoformat())
            if key not in listed:
                additional.append(_additional_occurrence(event, link, start, end))
                listed.add(key)
    return [*events, *additional]


def _page_url_without_query(link: str) -> str:
    parts = urllib.parse.urlsplit(link)
    return parts._replace(query="", fragment="").geturl()


def _date_key(link: str) -> str:
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(link).query)
    dates = query.get("sp:startDateKey", [])
    return dates[0] if len(dates) == 1 else ""


def _has_dated_wesseling_teaser(event: dict) -> bool:
    if event.get("source_id") != "sitekit-wesseling" or not event.get("start_date"):
        return False
    return _date_key(event.get("link", "")) == event["start_date"]


def _same_detail_url(page: str, href: object) -> str:
    if not isinstance(href, str) or not href.strip():
        return ""
    try:
        link = rc.abs_url(page, href)
        return link if _page_url_without_query(link) == page else ""
    except ValueError:
        return ""


def _linked_occurrence_times(html: str, event: dict) -> list[tuple[str, datetime, datetime]]:
    page = _page_url_without_query(event["link"])
    items = [
        item for item in common.jsonld_event_items(html, optional=True)
        if _same_detail_url(page, item.get("url"))
    ]
    if len(items) != 1 or jsonld_event_status(items[0].get("eventStatus")) or event.get("status") != "scheduled":
        return []

    links = {}
    for entry in rc.class_tag_blocks(html, "li", "SP-EventInformation__moreDates__item"):
        anchor = re.search(r"<a\b[^>]*>", entry, re.I)
        if not anchor:
            continue
        link = _same_detail_url(page, rc.html_attribute(anchor[0], "href"))
        if link and (day := _date_key(link)):
            links[day] = link

    schedules = items[0].get("eventSchedule")
    if not links or not isinstance(schedules, list):
        return []
    times: dict[str, set[tuple[datetime, datetime]]] = {}
    for schedule in schedules:
        if not isinstance(schedule, dict) or schedule.get("repeatCount", 1) != 1 or schedule.get("repeatFrequency"):
            continue
        schedule_day = schedule.get("startDate")
        if not isinstance(schedule_day, str) or schedule_day != schedule.get("endDate"):
            continue
        start = _schedule_time(schedule_day, schedule.get("startTime"))
        end = _schedule_time(schedule_day, schedule.get("endTime"))
        if start and end and start < end:
            times.setdefault(schedule_day, set()).add((start, end))

    # Require the detail schedule to corroborate the teaser's existing clock.
    start = common.parse_iso_date(event.get("start_at", ""))
    end = common.parse_iso_date(event.get("end_at", ""))
    if times.get(event["start_date"]) != {(start, end)}:
        return []
    return [
        (links[day], start, end)
        for day, slots in times.items()
        if day in links and day != event["start_date"] and len(slots) == 1
        for start, end in slots
        if common.window_contains(start, end)
    ]


def _schedule_time(day: str, clock: object) -> datetime | None:
    if not isinstance(clock, str) or not re.fullmatch(r"\d{2}:\d{2}", clock) or clock == "00:00":
        return None
    try:
        return datetime.fromisoformat(f"{day}T{clock}")
    except ValueError:
        return None


def _additional_occurrence(event: dict, link: str, start: datetime, end: datetime) -> dict:
    day = start.date().isoformat()
    time_text = f"{start:%H:%M}–{end:%H:%M}"
    additional = {
        **event,
        "link": link,
        "date": day,
        "start_date": day,
        "end_date": day,
        "start_at": start.replace(tzinfo=common.LOCAL_TIMEZONE).isoformat(timespec="minutes"),
        "end_at": end.replace(tzinfo=common.LOCAL_TIMEZONE).isoformat(timespec="minutes"),
        "time": time_text,
        "all_day": False,
        "ongoing": False,
    }
    if additional.get("description_source") == "generated":
        description = common.factual_event_description(
            event["title"], date_value=start, time_text=time_text,
            venue=event.get("venue", ""), city=event["city"],
        )
        additional.update(description=description, description_html=richtext.from_plain_text(description))
    return additional


def _correct_categories(events: list) -> list:
    """Apply reviewed SiteKit format signals that generic hints cannot express."""
    for event in events:
        title = event.get("title", "")
        description = event.get("description", "")
        key = ""
        if re.search(r"\bkinotag\b", title, re.I):
            key = "cinema"
        elif title.casefold().startswith("adfc:") and re.search(
            r"\b(?:rundtour|radtour|strecke|\d+\s*km)\b", description, re.I
        ):
            key = "outdoor"
        elif re.search(r"\bgig\b", title, re.I) and re.search(
            r"\b(?:blues|jazz|rock|musik|konzert)\b", f"{title} {description}", re.I
        ):
            key = "concert"
        # A reviewed source-format signal may promote an agreeing generic
        # classification to deterministic confidence, but it must not replace
        # a different, stronger category selected from the actual event topic.
        if not key or event.get("category_key") not in {"other", key}:
            continue
        category = common.category_taxonomy.CATEGORY_BY_KEY[key]
        event.update({
            "category_key": category["key"],
            "category_label": category["label"],
            "category_confidence": 1.0,
            "category_reason": f"source-format:{key}",
        })
    return events


def _detail_description(html: str) -> str:
    """Prefer visible SiteKit body copy over a teaser synopsis.

    Only the bare `SP-Paragraph` block is body copy. SiteKit reuses the class
    with a modifier for the town-hall footer (`--footer`: postal address, phone,
    Bürgeramt opening hours), the venue contact card (`SP-Contact__…`) and the
    cookie banner, all of which used to land in the description and drown the
    two sentences that actually describe the event.
    """
    paragraphs = [
        rc.clean_blocks(fragment)
        for fragment in re.findall(
            r'<div[^>]+class="SP-Paragraph"[^>]*>(.*?)</div>',
            html or "",
            re.S | re.I,
        )
    ]
    paragraphs = [paragraph for paragraph in paragraphs if paragraph]
    return common.concise_description("\n\n".join(paragraphs))


def _detail_rich_text(html: str) -> str:
    """The same body copy with its headings, lists and emphasis intact."""
    fragments = re.findall(
        r'<div[^>]+class="SP-Paragraph"[^>]*>(.*?)</div>', html or "", re.S | re.I,
    )
    return richtext.sanitize_rich_text("".join(fragments))


def _visible_venue_context(html: str) -> dict[str, str]:
    """Read SiteKit's visible venue section when its JSON-LD Place is empty."""
    parser = rc.ClassScopedTextParser({
        "venue": lambda _tag, attrs: (
            (attrs.get("aria-labelledby") or "").casefold() == "veranstaltungsort"
        ),
    })
    parser.feed(html or "")
    lines = [
        rc.clean(line)
        for line in parser.block_text("venue").splitlines()
        if rc.clean(line)
    ]
    if lines and lines[0].casefold() == "veranstaltungsort":
        lines.pop(0)
    if "Kontakt" in lines:
        lines = lines[:lines.index("Kontakt")]
    # SiteKit's contact card repeats its heading/place name and includes a
    # Maps action with screen-reader text. None of those are address lines.
    lines = [line for line in lines if line.casefold() != "ort" and not re.match(
        r"^(?:Karte öffnen\b|\(Öffnet in einem neuen Tab\))", line, re.I,
    )]
    if not lines:
        return {}
    lines = [lines[0], *(line for line in lines[1:] if line != lines[0])]

    if len(lines) == 1:
        parts = [part.strip() for part in lines[0].split(",") if part.strip()]
        if len(parts) >= 3:
            return {"venue": parts[0], "venue_address": ", ".join(parts[1:])}
        return {"venue": lines[0]}
    return {"venue": lines[0], "venue_address": ", ".join(lines[1:])}


def _detail_context(
    html: str, city_name: str = "", event_title: str = "",
) -> dict[str, str]:
    """Return the SiteKit detail copy and its schema.org place fields."""
    context = {
        "description": _detail_description(html),
        "description_html": _detail_rich_text(html),
    }
    items = common.jsonld_event_items(html)
    location = items[0].get("location") if items else None
    if isinstance(location, list):
        location = location[0] if location else None
    if isinstance(location, dict):
        venue = rc.clean(str(location.get("name") or ""))
        address = location.get("address")
        address_parts = []
        if isinstance(address, dict):
            street = rc.clean(str(address.get("streetAddress") or ""))
            postcode = rc.clean(str(address.get("postalCode") or ""))
            city = rc.clean(str(address.get("addressLocality") or ""))
            locality = " ".join(part for part in (postcode, city) if part)
            address_parts = [part for part in (street, locality) if part]
        elif isinstance(address, str):
            address_parts = [rc.clean(address)]

        if venue:
            context["venue"] = venue
        if address_parts:
            context["venue_address"] = ", ".join(address_parts)

    for key, value in _visible_venue_context(html).items():
        context.setdefault(key, value)

    # This municipal calendar uses the named attraction as the title prefix
    # while omitting its Place object. Keep the inference deliberately narrow.
    if not context.get("venue"):
        named_attraction = re.match(r"^(Kletterwald\s+[^:]+):", event_title, re.I)
        if named_attraction:
            context["venue"] = rc.clean(named_attraction.group(1))

    # Some SiteKit calendars publish an empty JSON-LD location while their
    # visible body names a precise, labelled meeting point. Structured data
    # remains authoritative; prose only fills fields it left blank.
    prose_place = rc.explicit_place_context(context["description"], city_name)
    for key, value in prose_place.items():
        context.setdefault(key, value)
    return context


def _events_from_teasers(html: str, base: str, city: str, trust: float,
                         source_id: str) -> list:
    events = []
    for block in rc.class_tag_blocks(html, "article", "SP-Teaser"):
        href = rc.attribute_from_class_tag(block, "a", "SP-Teaser__inner", "href")
        date = re.search(r'<span class="SP-Scheduling__date">([^<]+)', block, re.S | re.I)
        title = re.search(r'<(h[24]) class="SP-Teaser__headline">(.*?)</\1>', block, re.S | re.I)
        desc = re.search(r'<div class="SP-Teaser__abstract">(.*?)</div>', block, re.S | re.I)
        if not (date and title):
            continue
        text = rc.clean(block)
        time_text = rc.time_text(text)
        # SiteKit uses midnight when editors leave the time empty. Publishing
        # it as a real start time misleads visitors; retain the date as all-day.
        if time_text == "00:00":
            time_text = ""
        start = rc.with_time(rc.parse_dt(date.group(1)), time_text)
        # A multi-day teaser names its last day in a separate end block.
        last_day = re.search(
            r'class="SP-Scheduling__end">\s*<span class="SP-Scheduling__date">([^<]+)</span>'
            r'(?:\s*<span class="SP-Scheduling__time">([^<]+))?',
            block, re.S | re.I,
        )
        end = rc.with_time(rc.parse_dt(last_day.group(1)), last_day.group(2) or "") if last_day else start
        description = rc.clean(desc.group(1) if desc else "")
        ev = common.make_event(
            rc.clean(title.group(2)),
            start,
            end,
            city,
            city,
            description,
            rc.abs_url(base, href),
            _SOURCE,
            "kommunal kultur markt ausstellung konzert führung",
            trust,
            time_text,
            source_id=source_id,
        )
        if ev:
            if len(description) < 40:
                fallback = common.factual_event_description(
                    ev["title"],
                    date_value=start,
                    time_text=ev.get("time", ""),
                    venue=city,
                    city=city,
                    calendar_name=city,
                )
                separator = (
                    " " if not description or description.endswith((".", "!", "?"))
                    else ". "
                )
                ev["description"] = common.GeneratedDescription(
                    f"{description}{separator}{fallback}".strip()
                )
                ev["description_source"] = "generated"
            events.append(ev)
    return events
