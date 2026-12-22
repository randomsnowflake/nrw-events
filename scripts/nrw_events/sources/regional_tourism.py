"""Nearby tourism and destination calendars around Bonn."""

import re
from collections.abc import Callable
from datetime import datetime

from .. import common, jsonld
from ..models import RawEvent
from . import regional_common as rc

_RHEINBACH_MARKET_URL = "https://www.rhein-voreifel-touristik.de/event/rheinbacher-weihnachtsmarkt"
_RHEINBACH_MARKET_SOURCE = "rhein-voreifel-touristik-weihnachtsmarkt"
_LINZ_URL = "https://www.linz.de/startseite/tourismus-freizeit/veranstaltungen"
_AHRWEILER_MARKET_URL = "https://www.ahrtal.com/de/events/weihnachtsmarkt-ahrweiler/event.html"
_BAD_MUENSTEREIFEL_MARKET_URL = (
    "https://www.bad-muenstereifel.de/leben-in-bad-muenstereifel/neuigkeiten/details/news/"
    "historische-altstadt-in-weihnachtlichem-glanz"
)


def fetch() -> list:
    ahrtal_url = "https://www.ahrtal.com/de/events"
    events = []
    events.extend(rc.fetch_html_events(
        "Ahrtal",
        ahrtal_url,
        lambda html: _events_from_shapehub(
            html,
            "Ahrtal",
            "https://www.ahrtal.com",
            ahrtal_url,
            "Ahrweiler",
            "ahrtal wein wanderung führung kultur ausstellung",
            0.86,
            detail_fetcher=lambda detail_url: common.fetch_detail_url(
                detail_url,
                cache_namespace="ahrtal-shapehub-detail",
                timeout=20,
                retry_attempts=1,
                accepted_http_statuses=(410,),
            ),
        ),
     source_id="ahrtal-tourismus"))
    window = common.runtime_window()
    # The dedicated page returns 410 after the final market day (20 Dec 2026).
    if window.includes_any_month(11, 12) and (
        window.start < datetime(2026, 12, 21) or window.end >= datetime(2027, 11, 1)
    ):
        events.extend(rc.fetch_html_events(
            "Ahrtal", _AHRWEILER_MARKET_URL, _events_from_ahrweiler_market,
            source_id="ahrtal-tourismus",
        ))
    events.extend(_fetch_linz())
    events.extend(rc.fetch_html_events(
        "Bad Münstereifel",
        "https://www.bad-muenstereifel.de/tourismus-freizeit/veranstaltungskalender",
        _events_from_bad_muenstereifel,
     source_id="bad-muenstereifel-tourismus"))
    if common.window_contains(datetime(2026, 11, 20), datetime(2026, 12, 30)):
        events.extend(rc.fetch_html_events(
            "Bad Münstereifel", _BAD_MUENSTEREIFEL_MARKET_URL, _events_from_bad_muenstereifel_market,
            source_id="bad-muenstereifel-tourismus",
        ))
    events.extend(rc.fetch_html_events(
        "Kultur Euskirchen",
        "https://www.kultur-euskirchen.de/stadttheater/veranstaltungen",
        _events_from_euskirchen,
     source_id="kultur-euskirchen"))
    # The single-event page disappeared after 13 December. Check again
    # as soon as the import window reaches the next Advent season.
    if window.start < datetime(2026, 12, 14) or window.end >= datetime(2027, 11, 1):
        events.extend(rc.fetch_html_events(
            "Rhein-Voreifel Touristik",
            _RHEINBACH_MARKET_URL,
            _events_from_rheinbach_market,
            source_id=_RHEINBACH_MARKET_SOURCE,
        ))
    return rc.dedupe(events)


def _events_from_ahrweiler_market(html: str) -> list[RawEvent]:
    events = jsonld.events_from_jsonld(
        html, "Ahrtal", "Bad Neuenahr-Ahrweiler", "weihnachtsmarkt", 0.95,
        _AHRWEILER_MARKET_URL, "ahrtal-tourismus",
    )
    market = [
        event for event in events
        if event["title"] == "Weihnachtsmarkt Ahrweiler"
        and event.get("city") == "Bad Neuenahr-Ahrweiler"
    ]
    for event in market:
        if not event.get("venue"):
            event["venue"] = "Marktplatz Ahrweiler"
    return market


def _events_from_bad_muenstereifel_market(html: str) -> list[RawEvent]:
    text = rc.clean(html)
    if not re.search(
        r"Weihnachtsmarkt ist vom 20\. November bis zum 30\. Dezember 2026",
        text, re.I,
    ):
        return []
    event = common.make_event(
        "Weihnachtsmarkt Bad Münstereifel",
        datetime(2026, 11, 20), datetime(2026, 12, 30),
        "Historische Altstadt Bad Münstereifel", "Bad Münstereifel",
        "Der Weihnachtsmarkt erstreckt sich durch die historische Altstadt.",
        _BAD_MUENSTEREIFEL_MARKET_URL, "Stadt Bad Münstereifel", "weihnachtsmarkt",
        source_id="bad-muenstereifel-tourismus", all_day=True,
    )
    return [event] if event else []


def _events_from_rheinbach_market(html: str) -> list[RawEvent]:
    events = jsonld.events_from_jsonld(
        html, "Rhein-Voreifel Touristik", "Rheinbach", "weihnachtsmarkt", 0.95,
        _RHEINBACH_MARKET_URL, _RHEINBACH_MARKET_SOURCE,
    )
    for event in events:
        # The 2026 visitor text gives 11–13 December. The structured all-day
        # end is exclusive midnight on 14 December.
        if (
            event.get("title") == "Rheinbacher Weihnachtsmarkt"
            and event.get("all_day")
            and event.get("start_date") == "2026-12-11"
            and event.get("end_date") == "2026-12-14"
        ):
            event["end_date"] = "2026-12-13"
    return events


def _shapehub_detail_context(html: str, city: str) -> dict[str, str]:
    description = re.search(
        r'<div[^>]+class="[^"]*\bshapehub-detail-description\b[^"]*"[^>]*>'
        r'(.*?)</div>',
        html or "",
        re.S | re.I,
    )
    text = rc.clean_blocks(description.group(1) if description else "")
    context = {"description": text}
    category_parser = rc.ClassScopedTextParser({
        # Shapehub's accordion values also contain broad audience facets such
        # as "Nur Wanderer". The headers carry the focused event themes
        # (for example "Genuss" or "Ausstellungen") without that noise.
        "category": lambda _tag, attrs: (
            "shapehub-accordion-header" in (attrs.get("class") or "").split()
        ),
    })
    category_parser.feed(html or "")
    category = rc.clean_blocks(category_parser.block_text("category"))
    if category:
        context["category"] = category
    venue_marker = re.search(r"<strong>\s*Veranstaltungsort\s*</strong>", html or "", re.I)
    if venue_marker:
        venue_section = (html or "")[venue_marker.end():]
        venue_section = re.split(
            r"<strong>\s*Organisator\s*</strong>", venue_section, maxsplit=1, flags=re.I,
        )[0]
        parser = rc.ClassScopedTextParser({
            "venue": lambda _tag, attrs: (
                "shapehub-address-line" in (attrs.get("class") or "").split()
            ),
        })
        parser.feed(venue_section)
        lines = [
            rc.clean(line)
            for line in parser.block_text("venue").splitlines()
            if rc.clean(line)
        ]
        if lines:
            context["venue"] = lines[0]
            if len(lines) > 1:
                context["venue_address"] = ", ".join(lines[1:])

    for key, value in rc.explicit_place_context(text, city).items():
        context.setdefault(key, value)
    return context


def _events_from_shapehub(html: str, source: str, base: str, listing_url: str,
                          default_city: str, category: str, trust: float,
                          detail_fetcher: Callable[[str], str] | None = None) -> list:
    events = []
    card_re = re.compile(r'<a href="(?P<href>[^"]+)" class="shapehub-card-link">(?P<body>.*?)</a>',
                         re.S | re.I)
    for m in card_re.finditer(html):
        body = m.group("body")
        date = re.search(r'shapehub-date-badge">\s*([^<]+)', body, re.S | re.I)
        title = re.search(r'shapehub-card-title">(.*?)</div>', body, re.S | re.I)
        if not (date and title):
            continue
        text = rc.clean(body)
        location = re.search(
            r'shapehub-location-line.*?<span>(.*?)</span>', body, re.S | re.I,
        )
        city = rc.clean(location.group(1)) if location else rc.city_from_text(text, default_city)
        start = rc.parse_dt(date.group(1))
        detail_url = rc.abs_url(base, m.group("href"))
        context = {}
        if detail_fetcher and common.window_contains(start):
            try:
                context = _shapehub_detail_context(detail_fetcher(detail_url), city)
            except Exception as exc:
                common.log_source_error(f"{source} detail", exc)
        place = {
            **rc.explicit_place_context(text, city),
            **{key: value for key, value in context.items() if key != "description"},
        }
        # Shapehub removes detail pages at the start of their event date (HTTP
        # 410) while leaving the cards in the calendar. Keep today's cards
        # useful via the listing; future cards can link straight to details.
        event_url = detail_url if start and start.date() > common.runtime_window().start.date() else listing_url
        ev = common.make_event(
            rc.clean(title.group(1)),
            rc.with_time(start, text),
            None,
            place.get("venue", city),
            city,
            context.get("description") or text[:500],
            event_url,
            source,
            context.get("category") or category,
            trust,
            rc.time_text(text),
        )
        if ev:
            if place.get("venue"):
                ev["identity_venue"] = ""
                ev["identity_venue_locked"] = True
            if place.get("venue_address"):
                ev["venue_address"] = place["venue_address"]
            events.append(ev)
    return events


def _fetch_linz() -> list:
    events = []
    url = _LINZ_URL
    seen_urls = set()
    try:
        for _ in range(6):
            if not url or url in seen_urls:
                break
            seen_urls.add(url)
            html = common.fetch_url(url, timeout=25)
            events.extend(_events_from_linz(
                html,
                detail_fetcher=lambda detail_url: common.fetch_detail_url(
                    detail_url, cache_namespace="linz-am-rhein", timeout=20),
            ))
            dates = [
                common.parse_iso_date(value)
                for value in re.findall(r'/events/(20\d{2}-\d{2}-\d{2})-', html, re.I)
            ]
            if dates and max(date for date in dates if date) >= common.runtime_window().end:
                break
            next_page = re.search(
                r'<li class="next"><a[^>]+href="([^"]+)"', html, re.S | re.I)
            url = rc.abs_url(_LINZ_URL, next_page.group(1)) if next_page else ""
    except Exception as exc:
        common.log_source_error("Linz am Rhein", exc)
    return events


def _linz_detail_context(html: str) -> dict:
    description = re.search(
        r'<h1>.*?</h1>\s*<span class="centered">(.*?)</span>', html or "", re.S | re.I)
    venue = re.search(
        r'<i class="[^"]*\bicon-pin\b[^"]*"></i>\s*([^<]+)', html or "", re.S | re.I)
    event_time = re.search(
        r'class="[^"]*\bevent-time\b[^"]*".*?(\d{1,2}:\d{2})', html or "", re.S | re.I)
    return {
        "description": common.concise_description(
            rc.clean(description.group(1) if description else "")),
        # Let ``make_event`` split name and address at the canonical boundary.
        "venue": rc.clean(venue.group(1) if venue else ""),
        "time": event_time.group(1) if event_time else "",
    }


def _linz_fallback_description(title: str, date: str, time_text: str,
                               venue: str, listing_copy: str) -> str:
    if listing_copy and len(listing_copy) >= 80:
        return common.concise_description(listing_copy)
    schedule = f" am {date}" if date else ""
    if time_text:
        schedule += f" um {time_text} Uhr"
    if venue:
        schedule += f" am Veranstaltungsort „{venue}“"
    extra = f" {listing_copy}." if listing_copy else ""
    return f"„{title}“ ist im Linzer Veranstaltungskalender{schedule} angekündigt.{extra}".strip()


def _events_from_linz(html: str, detail_fetcher: Callable[[str], str] | None = None) -> list:
    events = []
    for block in re.split(r'(?=<div class="standardteaser">)', html or "", flags=re.I):
        if not block.lstrip().startswith('<div class="standardteaser">'):
            continue
        href = re.search(
            r'href="(?P<href>/startseite/tourismus-freizeit/veranstaltungen/events/'
            r'(?P<iso>20\d{2}-\d{2}-\d{2})-[^"]+/event\.html)"', block, re.S | re.I)
        title = re.search(
            r'<div class="h3">\s*<a[^>]*>(.*?)</a>', block, re.S | re.I)
        if not (href and title):
            continue
        link = rc.abs_url("https://www.linz.de", href.group("href"))
        listing_copy_match = re.search(
            r'<div class="teasertext">(.*?)</div>', block, re.S | re.I)
        listing_copy = rc.clean(listing_copy_match.group(1) if listing_copy_match else "")
        start = common.parse_iso_date(href.group("iso"))
        context = {}
        if detail_fetcher and common.window_contains(start):
            try:
                context = _linz_detail_context(detail_fetcher(link))
            except Exception as exc:
                common.log_source_error("Linz am Rhein detail", exc)
        time_text = context.get("time") or rc.time_text(block)
        start = rc.with_time(start, time_text)
        title_text = rc.clean(title.group(1))
        venue = context.get("venue") or "Linz am Rhein"
        description = context.get("description") or _linz_fallback_description(
            title_text, href.group("iso"), time_text, venue, listing_copy)
        ev = common.make_event(
            title_text,
            start,
            None,
            venue,
            "Linz am Rhein",
            description,
            link,
            "Linz am Rhein",
            "linz mittelrhein kultur markt fest führung",
            0.84,
            time_text,
        )
        if ev:
            events.append(ev)
    return events


def _events_from_bad_muenstereifel(html: str) -> list:
    events = []
    for block in re.findall(r'<div class="veranst_singleItem clearfix">(.*?)</div>\s*</div>\s*</div>',
                            html, re.S | re.I):
        date = re.search(r'veranst_singleItem_Headline_Dateline">(.*?)</div>', block, re.S | re.I)
        title = re.search(r'veranst_singleItem_Headline">(.*?)</div>', block, re.S | re.I)
        venue = re.search(r'veranst_singleItem_Ort">\s*(.*?)\s*</div>', block, re.S | re.I)
        href = re.search(r'<a[^>]+href="([^"]+)"', block, re.S | re.I)
        if not (date and title):
            continue
        start, end = rc.range_dates(date.group(1))
        if _is_broad_bad_muenstereifel_listing_range(start, end):
            continue
        ev = common.make_event(
            rc.clean(title.group(1)),
            start,
            end,
            rc.clean(venue.group(1) if venue else ""),
            "Bad Münstereifel",
            rc.clean(block),
            rc.abs_url("https://www.bad-muenstereifel.de", href.group(1) if href else ""),
            "Bad Münstereifel",
            "bad münstereifel kultur markt natur",
            0.78,
        )
        if ev:
            events.append(ev)
    return events


def _is_broad_bad_muenstereifel_listing_range(start: datetime | None, end: datetime | None) -> bool:
    """Suppress Deskline availability ranges that are recurring listings, not events.

    The Bad Münstereifel calendar includes rows such as ``01.01.2026 -
    31.12.2026 Montagswanderung``. Those are recurring series/listing
    availability ranges; treating them as continuous multi-day events makes
    them show up as "ongoing" in every short report window. Keep normal
    multi-day festivals while dropping broad ranges that span weeks or months.
    """
    return bool(start and end and (end - start).days > 14)


def _events_from_euskirchen(html: str) -> list:
    events = []
    for block in re.findall(r'<div class="event-list-wrapper">(.*?)</div>\s*</div>\s*</div>',
                            html, re.S | re.I):
        day = re.search(r'event-list-item-date-day">([^<]+)', block, re.S | re.I)
        month = re.search(r'event-list-item-date-month">([^<]+)', block, re.S | re.I)
        year = re.search(r'event-list-item-date-year">([^<]+)', block, re.S | re.I)
        title = re.search(r'<h3>(.*?)</h3>', block, re.S | re.I)
        venue = re.search(r'event-detail-item-date-location">(.*?)</span>', block, re.S | re.I)
        if not (day and month and year and title):
            continue
        ev = common.make_event(
            _euskirchen_title(block, title),
            rc.parse_dt(f"{rc.clean(day.group(1))} {rc.clean(month.group(1))} {rc.clean(year.group(1))}"),
            None,
            rc.clean(venue.group(1) if venue else "Stadttheater Euskirchen"),
            "Euskirchen",
            rc.clean(block),
            _euskirchen_link(block),
            "Kultur Euskirchen",
            "theater konzert kultur comedy",
            0.82,
        )
        if ev:
            events.append(ev)
    return events


def _euskirchen_title(block: str, title: re.Match[str]) -> str:
    title_text = rc.clean(title.group(1))
    subtitle = re.search(r'<h4>(.*?)</h4>', block, re.S | re.I)
    if subtitle:
        sub = rc.clean(subtitle.group(1))
        if sub and sub.lower() not in title_text.lower():
            title_text = f"{title_text}: {sub}"
    return title_text


def _euskirchen_link(block: str) -> str:
    href = re.search(r'event-list-item-text-link" href="([^"]+)"', block, re.S | re.I)
    return rc.abs_url("https://www.kultur-euskirchen.de", href.group(1) if href else "")
