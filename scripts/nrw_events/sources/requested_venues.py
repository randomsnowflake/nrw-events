"""Requested Bonn/Rhein-Sieg venue and municipal calendars."""

import re
from collections.abc import Callable
from datetime import datetime

from .. import common, components, reviewed_corrections, richtext
from . import regional_common as rc


def fetch() -> list:
    events = components.run(
        [
            components.Job(
                "https://www.sankt-augustin.de",
                _fetch_sankt_augustin,
            ),
            components.Job(
                "https://www.pantheon.de",
                lambda: rc.fetch_html_events(
                    "Pantheon Bonn",
                    "https://www.pantheon.de/programm/",
                    _events_from_pantheon,
                    source_id="pantheon-bonn",
                ),
            ),
            components.Job(
                "https://www.springmaus-theater.de",
                lambda: rc.fetch_html_events(
                    "Haus der Springmaus",
                    "https://www.springmaus-theater.de/events.html?s=all",
                    _events_from_springmaus,
                    source_id="haus-der-springmaus",
                ),
            ),
            components.Job(
                "https://www.brueckenforum.de",
                lambda: rc.fetch_html_events(
                    "Brückenforum Bonn",
                    "https://www.brueckenforum.de/alle-events/",
                    lambda html: _events_from_brueckenforum(
                        html,
                        detail_fetcher=lambda url: common.fetch_detail_url(
                            url, cache_namespace="brueckenforum-bonn", timeout=20
                        ),
                    ),
                    source_id="brueckenforum-bonn",
                ),
            ),
            # Rathausmusik is paused; re-enable only after a new season is confirmed.
        ]
    )
    return rc.dedupe(events)


def _fetch_sankt_augustin() -> list:
    # The archive shows only 12 occurrences before "Weitere anzeigen". The municipality's
    # overview exposes a larger masonry list in the initial HTML. Retain the archive if
    # either view is temporarily incomplete, with independent endpoint health observations.
    archive = rc.fetch_html_events(
        "Sankt Augustin", "https://www.sankt-augustin.de/veranstaltungen/",
        _events_from_sankt_augustin, source_id="sankt-augustin-events",
    )
    overview = rc.fetch_html_events(
        "Sankt Augustin", "https://www.sankt-augustin.de/kultur-freizeit/veranstaltungsuebersicht/",
        _events_from_sankt_augustin, source_id="sankt-augustin-events",
    )
    # Both views can show the same occurrence; prefer the archive's existing record.
    # Links include the date and, for distinct start times, the timestamp.
    known = {event["link"] for event in archive}
    return rc.dedupe(archive + [event for event in overview if event["link"] not in known])


def _events_from_sankt_augustin(html: str) -> list:
    events = []
    for article in re.findall(r'<article class="[^"]*mec-event-article[^"]*".*?</article>',
                              html, re.S | re.I):
        # Skip the calendar's summary cells; the full overview cards include time, venue and address.
        if 'mec-event-grid-modern' not in article and not re.search(r'<h3 class="mec-event-title">', article, re.I):
            continue
        title_m = re.search(r'<h[34] class="mec-event-title">.*?<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>',
                            article, re.S | re.I)
        desc_m = re.search(r'<div class="mec-event-description(?: [^"]*)?">(.*?)</div>', article, re.S | re.I)
        date_m = re.search(r'occurrence=(\d{4}-\d{2}-\d{2})', article, re.S | re.I)
        label_m = re.search(r'class="mec-start-date-label"[^>]*>(.*?)</span>', article, re.S | re.I)
        start_m = re.search(r'class="mec-start-time">\s*(\d{1,2}:\d{2})\s*</span>', article, re.S | re.I)
        end_m = re.search(r'class="mec-end-time">\s*(\d{1,2}:\d{2})\s*</span>', article, re.S | re.I)
        venue_m = re.search(r'class="mec-venue-details">\s*<span>(.*?)</span>', article, re.S | re.I)
        address_m = re.search(r'class="mec-event-address">\s*<span>(.*?)</span>', article, re.S | re.I)
        if not title_m:
            continue
        # The full grid uses one clock range and different semantic venue elements.
        grid_time = re.search(r'class="mec-event-detail">\s*(\d{1,2}:\d{2})(?:\s*[-–]\s*(\d{1,2}:\d{2}))?\s*</div>', article, re.S | re.I)
        if not venue_m:
            venue_m = re.search(r'<h6 class="mec-location">(.*?)</h6>', article, re.S | re.I)
        if not address_m:
            address_m = re.search(r'<span class="mec-address">(.*?)</span>', article, re.S | re.I)
        start = _date_from_occurrence_or_label(date_m.group(1) if date_m else "", label_m.group(1) if label_m else "")
        start = _with_hhmm(start, start_m.group(1) if start_m else grid_time.group(1) if grid_time else "")
        end = _with_hhmm(_date_from_occurrence_or_label(date_m.group(1) if date_m else "", label_m.group(1) if label_m else ""),
                         end_m.group(1) if end_m else (grid_time.group(2) or "") if grid_time else "")
        venue = rc.clean(" ".join(x for x in [
            venue_m.group(1) if venue_m else "",
            address_m.group(1) if address_m else "",
        ] if x))
        ev = common.make_event(
            rc.clean(title_m.group(2)),
            start,
            end or start,
            venue,
            "Sankt Augustin",
            rc.clean(desc_m.group(1) if desc_m else ""),
            title_m.group(1),
            "Sankt Augustin",
            "sankt augustin lokal kultur markt fest sport natur",
            0.84,
        )
        if ev:
            events.append(ev)
    return events


def _events_from_pantheon(html: str) -> list:
    events = []
    items = re.findall(r'<li id="t(?P<id>\d+)">(.*?)</li>', html, re.S | re.I)
    first_month_match = next((
        re.search(r'class="event-date-3">\s*([A-Za-zäöüÄÖÜ]+)\s*</div>', body, re.S | re.I)
        for _event_id, body in items
        if "event-reschedule" not in body or not re.search(r"neuer\s+termin|verschoben", body, re.I)
    ), None)
    first_month = common.MONTH_DE.get(first_month_match.group(1).lower()) if first_month_match else None
    current_year = _program_year_for_month(html, first_month, common.runtime_window().start.year)
    last_month = 0
    for item in items:
        event_id, body = item
        if "event-reschedule" in body and re.search(r"neuer\s+termin|verschoben", body, re.I):
            continue
        day_m = re.search(r'class="event-date-1">\s*(\d{1,2})\.', body, re.S | re.I)
        month_m = re.search(r'class="event-date-3">\s*([A-Za-zäöüÄÖÜ]+)\s*</div>', body, re.S | re.I)
        time_m = re.search(r'class="event-time">\s*(\d{1,2}:\d{2})\s*</div>', body, re.S | re.I)
        title_m = re.search(r'class="event-title">\s*(.*?)\s*</h2>', body, re.S | re.I)
        venue_m = re.search(r'class="event-location[^"]*"[^>]*>\s*<a[^>]*>\s*(.*?)\s*</a>', body, re.S | re.I)
        types = " ".join(rc.clean(x) for x in re.findall(r'class="event-type">\s*(.*?)\s*</h3>', body, re.S | re.I))
        if not (day_m and month_m and title_m):
            continue
        month = common.MONTH_DE.get(month_m.group(1).lower())
        if not month:
            continue
        if last_month and month < last_month:
            current_year += 1
        last_month = month
        start: datetime | None = datetime(current_year, month, int(day_m.group(1)))
        start = _with_hhmm(start, time_m.group(1) if time_m else "")
        link = f"https://www.pantheon.de/programm/#t{event_id}"
        ev = common.make_event(
            rc.clean(title_m.group(1)).strip(" -"),
            start,
            start,
            rc.clean(venue_m.group(1) if venue_m else "Pantheon"),
            "Bonn",
            types,
            link,
            "Pantheon Bonn",
            "kabarett kleinkunst",
            0.92,
        )
        if ev:
            events.append(ev)
    return events


def _events_from_rathausmusik(html: str) -> list:
    """Read the visually positioned band schedule without mixing neighbours."""
    schedules = reviewed_corrections.active_entries(
        "rathausmusik_schedule", common.runtime_window().start,
    )
    if not schedules:
        return []
    schedule = schedules[0]
    months = "|".join(re.escape(str(value)) for value in schedule["match"])
    schedule_value = schedule["value"]
    start_hour, start_minute = map(int, schedule_value["start_time"].split(":"))
    end_hour, end_minute = map(int, schedule_value["end_time"].split(":"))
    blocks: list[tuple[int, str]] = []
    for match in re.finditer(
        r'<div\b[^>]*class=["\'][^"\']*\bxr_txt\b[^"\']*["\'][^>]*style=["\']'
        r'[^"\']*\btop:\s*(-?\d+)px[^"\']*["\'][^>]*>(.*?)</div>',
        html or "", re.I | re.S,
    ):
        text = rc.clean(match.group(2))
        if text:
            blocks.append((int(match.group(1)), text))

    events = []
    seen: set[tuple[str, str]] = set()
    for top, text in blocks:
        heading = re.fullmatch(
            rf"(\d{{1,2}})\.\s*({months})\s+(.+)", text, re.I,
        )
        if not heading:
            continue
        day, month_name, band = heading.groups()
        month = common.MONTH_DE[month_name.casefold()]
        start = rc.date_for_window(int(day), month)
        if not start:
            continue
        identity = (start.strftime("%Y-%m-%d"), rc.clean(band).casefold())
        if identity in seen:
            continue
        seen.add(identity)
        start = start.replace(hour=start_hour, minute=start_minute)
        end = start.replace(hour=end_hour, minute=end_minute)
        descriptions = [
            (candidate_top, candidate)
            for candidate_top, candidate in blocks
            if top < candidate_top <= top + 500 and len(candidate) >= 55
        ]
        description = min(descriptions, key=lambda item: item[0])[1] if descriptions else ""
        event = common.make_event(
            f"Musik auf der Rathaustreppe: {band.strip()}",
            start,
            end,
            "Beueler Rathausplatz",
            "Bonn-Beuel",
            description,
            schedule_value["url"],
            "Musik auf der Rathaustreppe",
            "konzert live musik stadtteil",
            1.0,
            f"{schedule_value['start_time']}–{schedule_value['end_time']}",
            source_id="rathausmusik",
        )
        if event:
            if description:
                event["description_html"] = richtext.from_plain_text(description)
                event["description_source"] = "scraped"
            events.append(event)
    return events


def _events_from_springmaus(html: str) -> list:
    events = []
    for block in re.findall(r'<div class="[^"]*bg-\[#aba199\][\s\S]*?(?=<div class="[^"]*bg-\[#aba199\]|</main>|$)',
                            html, re.I):
        date_link = re.search(r'<a class="flex[^"]*" href="([^"]+)">(.*?)</a>', block, re.S | re.I)
        title_m = re.search(r'<h3[^>]*>\s*<a href="([^"]+)">(.*?)</a>\s*</h3>', block, re.S | re.I)
        price_m = re.search(r'<div class="leading-tight">\s*(.*?)\s*</div>', block, re.S | re.I)
        if not (date_link and title_m):
            continue
        date_text = rc.clean(date_link.group(2))
        start = rc.with_time(_parse_springmaus_dt(date_text), date_text)
        if not start:
            continue
        link = rc.abs_url("https://www.springmaus-theater.de/", title_m.group(1) or date_link.group(1))
        ev = common.make_event(
            rc.clean(title_m.group(2)),
            start,
            start,
            "Haus der Springmaus",
            "Bonn",
            rc.clean(price_m.group(1) if price_m else ""),
            link,
            "Haus der Springmaus",
            "comedy kabarett impro",
            0.92,
        )
        if ev:
            events.append(ev)
    return events


def _brueckenforum_detail_context(html: str) -> dict:
    event_section = re.search(
        r'<section[^>]+id="single-event-header"[^>]*>(.*?)</section>',
        html or "",
        re.S | re.I,
    )
    body = event_section.group(1) if event_section else (html or "")
    text = rc.clean(body)
    time_match = re.search(
        r"(?:Einlass|Zeitraum)[^0-9]{0,30}(?:Immer\s+)?von\s*"
        r"(\d{1,2})(?::(\d{2}))?\s*[-–]\s*(\d{1,2})(?::(\d{2}))?\s*Uhr",
        text,
        re.I,
    )
    if not time_match:
        time_match = re.search(
            r"Einlass:\s*(\d{1,2}):(\d{2})(?::\d{2})?",
            text,
            re.I,
        )
    time_text = ""
    if time_match and len(time_match.groups()) == 4:
        start_hour, start_minute, end_hour, end_minute = time_match.groups()
        time_text = (
            f"{int(start_hour):02d}:{start_minute or '00'}–"
            f"{int(end_hour):02d}:{end_minute or '00'}"
        )
    elif time_match:
        start_hour, start_minute = time_match.groups()
        time_text = f"{int(start_hour):02d}:{start_minute}"

    visitor_free = bool(re.search(
        r"Eintritt\s+für\s+Besucher\s*:\s*Kostenlos", text, re.I))
    price_match = re.search(r"\bEintritt\s+(\d+(?:[,.]\d+)?)\s*€", text, re.I)
    price = "kostenlos" if visitor_free else (
        f"{price_match.group(1).replace(',', '.')} €" if price_match else ""
    )
    exhibitor_fee_match = re.search(
        r"Ausstell(?:ende|er)[^.]{0,120}?(\d+(?:[,.]\d+)?)\s*€"
        r"[^.]{0,80}?laufend(?:e|er|en|em)?\s+(?:Front)?meter",
        text,
        re.I,
    )
    registration_link = re.search(
        r"Ausstell(?:ende|er).*?</p>\s*<p[^>]*>\s*<a[^>]+href=[\"']([^\"']+)[\"']",
        body,
        re.S | re.I,
    )
    exhibitor = {
        "fee": {
            "isFree": False if exhibitor_fee_match else None,
            "amount": float(exhibitor_fee_match.group(1).replace(",", ".")) if exhibitor_fee_match else None,
            "currency": "EUR",
            "unit": "running_metre" if exhibitor_fee_match else "",
            "basis": "structured" if exhibitor_fee_match else "",
            "note": f"{exhibitor_fee_match.group(1)} € pro laufendem Meter" if exhibitor_fee_match else "",
        },
        "setupTime": "",
        "accessHours": "",
        "registration": {
            "required": True if registration_link else None,
            "url": registration_link.group(1) if registration_link else "",
            "contact": "",
            "note": "Standplatz über den Ticket-Link buchen" if registration_link else "",
        },
    }
    is_rathaus_market = bool(re.search(
        r"(?:Floh|Trödelmarkt).*Rathausplatz|Beueler\s+Rathausplatz",
        text,
        re.I,
    ))
    description_candidates = []
    for value in re.findall(r"<div\b[^>]*>(.*?)</div>", body, re.S | re.I):
        cleaned = rc.clean(value)
        if (
            len(cleaned) >= 20
            and not re.search(r"\b(?:Eintritt|Tickets|Einlass|Zeitraum)\b", cleaned, re.I)
            and not re.fullmatch(r"\d{1,2}/\d{1,2}/20\d{2}.*", cleaned)
        ):
            description_candidates.append(cleaned)
    visitor_copy = re.search(
        r"<h4\b[^>]*>(.*?)</h4>\s*<p\b[^>]*>(.*?)</p>",
        body,
        re.S | re.I,
    )
    if visitor_copy:
        bounded_copy = rc.clean(" ".join(visitor_copy.groups()))
        if bounded_copy:
            description_candidates.append(bounded_copy)
    description = common.concise_description(
        max(description_candidates, key=len) if description_candidates else "",
        max_chars=360,
    )
    return {
        "time": time_text,
        "price": price,
        "admission_basis": "explicit" if visitor_free or price_match else "",
        "description": description,
        "is_rathaus_market": is_rathaus_market,
        "exhibitor": exhibitor,
    }


def _brueckenforum_show_start(html: str, date: str) -> str:
    # Only the matching date header identifies the show. Doors and pre-show
    # activities can have their own clocks elsewhere on the same page.
    for header in re.findall(r'<span class="date">(.*?)</span>', html, re.I | re.S):
        text = rc.clean(header)
        if not re.match(re.escape(date) + r"\b", text):
            continue
        match = re.search(r"\bBeginn\s*:?\s*([01]?\d|2[0-3]):([0-5]\d)\b", text, re.I)
        if match:
            return f"{int(match[1]):02d}:{match[2]}"
    return ""


def _events_from_brueckenforum(html: str, detail_fetcher: Callable[[str], str] | None = None) -> list:
    events = []
    reviews = {
        tuple(entry["match"]): entry["value"]
        for entry in reviewed_corrections.active_entries("brueckenforum_market_occurrences", common.runtime_window().start)
    }
    for block in re.findall(r'<div class="event-single">(.*?)</div>\s*</div>\s*</div>',
                            html, re.S | re.I):
        category_m = re.search(r'class="event-headline[^"]*"[^>]*>(.*?)</h3>', block, re.S | re.I)
        title_m = re.search(r'<h4>\s*(.*?)\s*</h4>', block, re.S | re.I)
        date_m = re.search(r'<span class="date">\s*(\d{1,2}/\d{1,2}/20\d{2})\s*</span>', block, re.S | re.I)
        href_m = re.search(r'<a href="([^"]+/events/[^"]+/)"', block, re.S | re.I)
        if not (category_m and title_m and date_m):
            continue
        category = rc.clean(category_m.group(1))
        if re.search(r"\babi|abiball|abschlussball", category, re.I):
            continue
        start = _parse_slash_date(date_m.group(1))
        link = href_m.group(1) if href_m else "https://www.brueckenforum.de/alle-events/"
        detail = {}
        is_market = bool(re.search(
            r"floh|trödel|troedel",
            rc.clean(title_m.group(1)),
            re.I,
        ))
        is_show = re.search(r"\b(?:theater|konzert|comedy|show|musical)\b", category, re.I)
        show_start = ""
        if detail_fetcher and href_m and (is_market or is_show) and common.window_contains(start):
            try:
                page = detail_fetcher(link)
                if is_market:
                    detail = _brueckenforum_detail_context(page)
                else:
                    show_start = _brueckenforum_show_start(page, date_m.group(1))
            except Exception as exc:
                common.log_source_error("Brückenforum Bonn detail", exc)
        title = rc.clean(title_m.group(1))
        venue = "Brückenforum Bonn"
        if detail.get("is_rathaus_market"):
            title = "Floh- und Trödelmarkt Beueler Rathausplatz"
            venue = "Beueler Rathausplatz (Möhneplatz)"
        review = reviews.get((link, start.date().isoformat(), title)) if start else None
        time = detail.get("time", "") or show_start
        time_note = ""
        if review and time in ("", "15:00", review["venue_admission_hours"]):
            time = review["market_hours"]
            time_note = review["time_note"]
        start_with_time = _with_hhmm(start, time)
        end_with_time = _with_hhmm(start, time.split("–", 1)[1]) if "–" in time else start_with_time
        ev = common.make_event(
            title,
            start_with_time,
            end_with_time,
            venue,
            "Bonn",
            detail.get("description") or category,
            link,
            "Brückenforum Bonn",
            f"brückenforum {category} konzert comedy theater show markt party",
            0.98 if detail else 0.9,
            time,
            source_id="brueckenforum-bonn",
            time_note=time_note,
        )
        if ev:
            if show_start:
                # The date-only listing owns the URL even when the detail is unavailable.
                ev["identity_time"] = ""
                ev["identity_time_locked"] = True
            if detail.get("price"):
                ev["price"] = detail["price"]
                ev["admission_basis"] = detail.get("admission_basis", "")
            if review and detail.get("price", "") in ("", review["venue_price"]):
                note = review["admission_note"]
                ev["price"] = note
                ev["admission_basis"] = "editorial"
                ev["admission"] = {
                    "isFree": False, "amount": None, "currency": "EUR", "basis": "editorial",
                    "note": note, "donationSuggested": False,
                }
            if detail.get("exhibitor"):
                ev["exhibitor"] = detail["exhibitor"]
            events.append(ev)
    return events


def _with_hhmm(dt: datetime | None, time_text: str) -> datetime | None:
    if not dt or not time_text:
        return dt
    m = re.search(r"(\d{1,2}):(\d{2})", time_text)
    return dt.replace(hour=int(m.group(1)), minute=int(m.group(2))) if m else dt


def _date_from_occurrence_or_label(occurrence: str, label: str) -> datetime | None:
    if occurrence:
        return common.parse_iso_date(occurrence)
    parts = rc.clean(label).split()
    if len(parts) >= 2:
        month = common.MONTH_DE.get(parts[1].lower().rstrip("."))
        if month:
            return rc.date_for_window(int(parts[0]), month)
    return None


def _parse_slash_date(text: str) -> datetime | None:
    return common.parse_date((text or "").replace("/", "."))


def _parse_springmaus_dt(text: str) -> datetime | None:
    normalized = re.sub(r"\b([A-Za-zäöüÄÖÜ]{3,})\.", r"\1", text or "")
    return rc.parse_dt(normalized)


def _program_year_for_month(html: str, month: int | None, fallback: int) -> int:
    candidates = [
        (int(year), int(link_month))
        for year, link_month in re.findall(r'/programm/\?date=(20\d{2})-(\d{2})', html)
    ]
    matching_years = [year for year, link_month in candidates if link_month == month]
    if not matching_years:
        return fallback
    return min(matching_years, key=lambda year: (abs(year - fallback), year < fallback))
