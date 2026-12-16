"""Kunstmuseum Bonn — official event calendar and event details."""

import re
from collections.abc import Callable
from datetime import datetime, timedelta

from .. import common
from ..identity import event_id
from ..normalization import resolve_venue
from . import regional_common as rc

_URL = "https://www.kunstmuseum-bonn.de/de/besuch/kalender/"
_SOURCE = "Kunstmuseum Bonn"
_SOURCE_ID = "kunstmuseum-bonn"
_VENUE = "Kunstmuseum Bonn"


def _detail_body(html: str) -> str:
    body = re.search(
        r'<div[^>]*class="[^"]*\bpost-body\b[^"]*"[^>]*>(.*?)</div>',
        html or "",
        re.S | re.I,
    )
    return rc.clean(body.group(1) if body else "")


def _detail_fact(html: str, label: str) -> str:
    match = re.search(
        rf'<h[1-6][^>]*>\s*{label}\s*</h[1-6]>\s*<p[^>]*>(.*?)</p>',
        html or "",
        re.S | re.I,
    )
    return rc.clean(match.group(1)) if match else ""


def _session_end(start: datetime, duration: str) -> datetime:
    hours = re.fullmatch(r"([1-9](?:[,.]\d{1,2})?)\s+Stunden?", duration, re.I)
    if hours:
        return start + timedelta(minutes=round(float(hours[1].replace(",", ".")) * 60))
    minutes = re.fullmatch(r"([1-9]\d{0,2})\s+Minuten?", duration, re.I)
    return start + timedelta(minutes=int(minutes[1])) if minutes else start


def _lecture_slots(start: datetime, body: str, end: datetime) -> list[tuple[datetime, datetime]]:
    group_starts = sorted({
        start.replace(hour=int(hour), minute=int(minute))
        for hour, minute in re.findall(r"\bGruppe\s+\d+\s*:\s*([01]?\d|2[0-3]):([0-5]\d)\s*Uhr\b", body, re.I)
    })
    if group_starts:
        # The programme lists group starts but only one duration for the whole entry.
        return [(slot, slot) for slot in group_starts] if start in group_starts else [(start, start)]
    return [(start, end)]


def _fallback_description(title: str, format_text: str, start: datetime | None, online: bool) -> str:
    schedule = f" am {start:%d.%m.%Y}" if start else ""
    if start and start.strftime("%H:%M") != "00:00":
        schedule += f" um {start:%H:%M} Uhr"
    format_label = format_text or "Veranstaltung"
    location = "online" if online else "im Kunstmuseum Bonn"
    return (
        f"„{title}“ ist ein Angebot im Format „{format_label}“ und findet"
        f"{schedule} {location} statt."
    )


def events_from_html(html: str, detail_fetcher: Callable[[str], str] | None = None) -> list:
    events = []
    for href, body in re.findall(
        r'<a href="(?P<href>[^"]+/de/besuch/kalender/[^"]+/)">(.*?)</a>',
        html or "",
        re.S | re.I,
    ):
        date_match = re.search(
            r'class="teaser-date">\s*(.*?)\s*</p>', body, re.S | re.I,
        )
        title_match = re.search(
            r'class="teaser-title">\s*(.*?)\s*</h4>', body, re.S | re.I,
        )
        format_match = re.search(
            r'class="teaser-meta">\s*(.*?)\s*</p>', body, re.S | re.I,
        )
        if not (date_match and title_match):
            continue

        date_text = rc.clean(date_match.group(1))
        start = rc.with_time(common.parse_date(date_text), date_text)
        title = rc.clean(title_match.group(1))
        format_text = rc.clean(format_match.group(1) if format_match else "")
        description = ""
        price = ""
        registration = ""
        detail_body = ""
        slots = [(start, start)]
        if detail_fetcher and common.window_contains(start):
            try:
                detail_html = detail_fetcher(href)
                detail_body = _detail_body(detail_html)
                description = common.concise_description(detail_body, max_chars=360)
                price = _detail_fact(detail_html, "Kosten")[:160]
                format_text = _detail_fact(detail_html, "Format") or format_text
                registration = _detail_fact(detail_html, "Anmeldung erforderlich")
                if start and re.search(r"\b\d{1,2}:\d{2}\b", date_text):
                    end = _session_end(start, _detail_fact(detail_html, "Dauer"))
                    slots = list(_lecture_slots(start, detail_body, end)) if title.casefold() == "philosophie und kunst" else [(start, end)]
            except Exception as exc:
                common.log_source_error(f"{_SOURCE} detail", exc)

        format_key = format_text.casefold()
        workshop = format_key in {"workshop", "online-workshop", "online workshop"}
        online = format_key in {"online-workshop", "online workshop"}
        if online and registration.casefold() == "ja":
            registration_note = (
                "Die Teilnahme läuft über Zoom. Den Zugangslink gibt es nach der Anmeldung."
                if re.search(r"\bzoom\b", detail_body, re.I)
                else "Eine Anmeldung ist erforderlich."
            )
            description = "\n\n".join(filter(None, (description, registration_note)))

        for slot_start, slot_end in slots:
            event = common.make_event(
                title,
                slot_start,
                slot_end,
                "Online" if online else _VENUE,
                "Bonn",
                description or _fallback_description(title, format_text, slot_start, online),
                href,
                _SOURCE,
                "museum kunst ausstellung führung workshop performance lesung konzert",
                0.92,
                source_id=_SOURCE_ID,
                description_source="scraped" if description else "generated",
                default_category_key="workshop" if workshop else "",
                category_locked=workshop,
            )
            if not event:
                continue
            # A tour titled only with its exhibition ("Kraftfelder") reads as the exhibition itself; the URL stays.
            if online:
                # Earlier imports identified these sessions by the museum's venue.
                museum = resolve_venue(_VENUE, event["city"])
                event["preserved_event_id"] = event_id({
                    **event, "venue": museum.venue, "venue_id": museum.venue_id,
                })
            if "führung" in format_key and not re.search(r"führung|rundgang", title, re.I):
                event["preserved_event_id"] = event_id(event)
                event["title"] = f"Führung: {title}"
            if price:
                event["price"] = price
                event["admission_basis"] = "explicit"
            events.append(event)
    return rc.dedupe_occurrences(events)


def fetch() -> list:
    return rc.fetch_html_events(
        _SOURCE,
        _URL,
        lambda html: events_from_html(
            html,
            detail_fetcher=lambda url: common.fetch_detail_url(
                url,
                cache_namespace=_SOURCE_ID,
                timeout=20,
            ),
        ),
        source_id=_SOURCE_ID,
    )
