"""Public leisure events in the Lannesdorf/Mehlem neighbourhood calendar."""

import re
from collections.abc import Callable
from datetime import datetime
from urllib.parse import urljoin, urlsplit

from ..event_builder import make_event
from ..http import fetch_url
from ..models import AdmissionDefault, RawEvent
from ..run_state import log_source_error
from ..text import clean_html
from . import regional_common as rc

URL = "https://www.quartier-lannesdorf-mehlem.de/veranstaltungen"
SOURCE = "Quartiersmanagement Lannesdorf/Mehlem"
SOURCE_ID = "quartier-lannesdorf-mehlem"
VENUE = "Quartiersmanagement Lannesdorf/Mehlem, Ellesdorfer Straße 52, 53179 Bonn"
# The calendar also lists counselling, private support groups and capacity-limited
# courses. Start with reviewed public leisure formats rather than importing all.
FORMATS = {
    "/veranstaltungen/just4fun-singen-beim-quartiersmanagement": ("workshop", "gemeinsames Singen"),
    "/veranstaltungen/karnevals-tauschboerse-1": ("market", "Tauschbörse für Karnevalskostüme"),
    # Repair Café is already imported by repair-cafes-bonn (verified Feb 2027).
    "/veranstaltungen/offener-naehtreff": ("workshop", "Offener Nähtreff"),
}
_CARD = re.compile(r'<li\b[^>]*>\s*<time\b[^>]*class="event-date"[^>]*>(.*?)</time>(.*?)(?=<li\b[^>]*>\s*<time\b|</ul>\s*</div>\s*</body>|\Z)', re.S | re.I)
_START = re.compile(r'class="event-date-noRange"[^>]*>\s*(?:<i[^>]*></i>)?\s*(\d{2}\.\d{2}\.\d{4})\s+(\d{2}:\d{2})\s*Uhr', re.I)
_END = re.compile(r'class="time"[^>]*>\s*(\d{2}:\d{2})\s*<', re.I)
_TITLE = re.compile(r'<h4\b[^>]*class="title"[^>]*>\s*<a\b[^>]*>(.*?)</a>', re.S | re.I)
_DETAIL = re.compile(r'<div\b[^>]*class="desc"[^>]*>.*?<a\b[^>]*href="([^"]+)"', re.S | re.I)
_BODY = re.compile(r'<div\b[^>]*class="ce-bodytext"[^>]*>(.*?)</div>', re.S | re.I)
_UNAVAILABLE = re.compile(r'\b(?:ausgebucht|abgesagt|entfällt|entfaellt|warteliste|nur für mitglieder)\b', re.I)
_FREE = re.compile(r'\b(?:kostenlos|kostenfrei|eintritt frei)\b', re.I)


def parse(document: str, fetch_detail: Callable[..., str] | None = None) -> list[RawEvent]:
    events = []
    fetch_detail = fetch_detail or fetch_url
    # The card header's class=time is the end, NOT the start.
    details: dict[str, str] = {}
    for header, card in _CARD.findall(document):
        match = _START.search(card)
        title = _TITLE.search(card)
        detail = _DETAIL.search(card)
        if not (match and title and detail):
            continue
        link = urljoin(URL, detail.group(1))
        path = urlsplit(link).path
        if urlsplit(link).netloc != urlsplit(URL).netloc or path not in FORMATS:
            continue
        try:
            start = datetime.strptime(" ".join(match.groups()), "%d.%m.%Y %H:%M")
        except ValueError:
            continue
        if link not in details:
            try:
                details[link] = " ".join(clean_html(x) for x in _BODY.findall(fetch_detail(link, timeout=10)))
            except Exception as exc:
                log_source_error(SOURCE, exc)
                details[link] = ""
        facts = details[link]
        if not facts or _UNAVAILABLE.search(facts):
            continue
        name = clean_html(title.group(1))
        category, summary = FORMATS[path]
        # Confirm free only from the specific organizer detail. Do not copy
        # the detail prose or infer an end from a conflicting recurring page.
        free = AdmissionDefault.SOURCE_CONFIRMED_FREE if _FREE.search(facts) else None
        end = None
        end_match = _END.search(header)
        if end_match:
            try:
                candidate = datetime.strptime(end_match.group(1), "%H:%M")
                candidate = start.replace(hour=candidate.hour, minute=candidate.minute)
                # The published general singing schedule says 19:45 while the
                # calendar card says 20:00; leave that end unspecified.
                if candidate > start and "just4fun" not in path:
                    end = candidate
            except ValueError:
                pass
        event = make_event(
            name, start, end, VENUE, "Bonn", summary, link, SOURCE,
            summary, 0.95, source_id=SOURCE_ID, admission=free,
            default_category_key=category, category_locked=True,
            description_source="generated",
        )
        if event:
            events.append(event)
    return rc.dedupe(events)


def fetch() -> list[RawEvent]:
    return rc.fetch_html_events(SOURCE, URL, lambda html: parse(html, fetch_url), source_id=SOURCE_ID)
