"""University of Bonn — official public event calendar.

Reads the calendar's first-party iCal export for complete scheduling and
classification data, then enriches in-window events from their detail pages.
The Plone iCal feed deliberately omits locations, while the detail pages expose
venue, room, and price fields. Detail responses use the shared persistent TTL
cache and failures degrade to the still-useful iCal record.

The Institut français Bonn runs on the same university Plone, so its calendar
reuses this pipeline under its own source identity.
"""

import re
from collections.abc import Callable
from datetime import datetime, timedelta
from html.parser import HTMLParser
from typing import Any

from .. import category_taxonomy, common
from . import regional_common as rc

_ICAL_URL = "https://www.uni-bonn.de/de/veranstaltungen?ical_download=1"
_SOURCE = "Universität Bonn"
_SOURCE_ID = "uni-bonn"
_CACHE_NAMESPACE = "uni-bonn-detail"
_ALLOWED_HOSTS = ("www.uni-bonn.de",)
_RECOVERABLE_HTTP_STATUSES = (403, 408, 429, 500, 502, 503, 504)
_MAX_DURATION = timedelta(days=366 * 5)
_ORDINARY_EVENT_MAX_DURATION = timedelta(days=31)
_LONG_RUNNING_RE = re.compile(r"\b(?:ausstellung|exhibition|museum|kunstkammer)\b", re.I)
_IFB_ICAL_URL = "https://www.ifb.uni-bonn.de/kultur/veranstaltungen/ics_view"
_IFB_SOURCE = "Institut français Bonn"
_IFB_SOURCE_ID = "institut-francais-bonn"
_IFB_CACHE_NAMESPACE = "institut-francais-bonn-detail"
# Plone's four "Zielgruppen" values; only these two admit the general public.
# Events offered solely to Studierende and/or Wissenschaftler*innen are
# university-internal trainings, counselling and networking dates.
_PUBLIC_TARGET_GROUPS = re.compile(
    r"\b(?:alle interessierten|kinder und jugendliche|all interested|children and young people)\b", re.I,
)
_VOID_TAGS = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
    "meta", "param", "source", "track", "wbr",
})


def _fetch_calendar(url: str, **kwargs: Any) -> str:
    return common.fetch_url_with_brightdata_fallback(
        url,
        allowed_hosts=_ALLOWED_HOSTS,
        fallback_statuses=_RECOVERABLE_HTTP_STATUSES,
        fallback_on_timeout=True,
        required_body_markers=("BEGIN:VCALENDAR",),
        **kwargs,
    )


def _fetch_detail(url: str) -> str:
    return common.fetch_detail_url(
        url,
        cache_namespace=_CACHE_NAMESPACE,
        # A slow optional page must leave time for later occurrences.
        timeout=6,
        retry_attempts=1,
        brightdata_fallback=True,
        allowed_hosts=_ALLOWED_HOSTS,
        fallback_statuses=_RECOVERABLE_HTTP_STATUSES,
        fallback_on_timeout=True,
        required_body_markers=("<html",),
    )


class _ContentItemParser(HTMLParser):
    """Collect label/value pairs from Plone's event ``content-item`` blocks."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.fields: dict[str, str] = {}
        self._item_depth = 0
        self._capture = ""
        self._capture_depth = 0
        self._parts: dict[str, list[str]] = {"label": [], "value": []}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        classes = set((dict(attrs).get("class") or "").split())
        if tag == "div" and "content-item" in classes and not self._item_depth:
            self._item_depth = 1
            self._capture = ""
            self._parts = {"label": [], "value": []}
            return
        if not self._item_depth:
            return
        if tag not in _VOID_TAGS:
            self._item_depth += 1
        if tag == "div" and "item-title" in classes:
            self._capture = "label"
            self._capture_depth = self._item_depth
        elif tag == "div" and "item-value" in classes:
            self._capture = "value"
            self._capture_depth = self._item_depth
        elif tag == "br" and self._capture:
            self._parts[self._capture].append(" ")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "br" and self._capture:
            self._parts[self._capture].append(" ")

    def handle_endtag(self, tag: str) -> None:
        if not self._item_depth or tag in _VOID_TAGS:
            return
        if self._capture and tag == "div" and self._item_depth == self._capture_depth:
            self._capture = ""
            self._capture_depth = 0
        self._item_depth -= 1
        if self._item_depth:
            return
        label = common.clean_html(" ".join(self._parts["label"])).rstrip(":").casefold()
        value = common.clean_html(" ".join(self._parts["value"]))
        if label and value:
            self.fields[label] = value

    def handle_data(self, data: str) -> None:
        if self._capture:
            self._parts[self._capture].append(data)


_STREET_FIRST = re.compile(r"^[^,(]*(?:stra(?:ß|ss)e|str\.?|weg|allee|platz)\s*\d[^,]*,\s*\d{5}\b", re.I)
_PARENTHESISED_ADDRESS = re.compile(r"^(?P<name>[^()]+?)\s*\((?P<address>[^()]*\b\d{5}\b[^()]*)\)$")


def _address_last(value: str) -> str:
    """Put Plone's occasional ``street, city, venue`` value in canonical order."""
    # Since 2026-10-01 Plone also writes ``Universitätsclub Bonn (Konviktstraße 9 | 53113 Bonn)``.
    value = re.sub(r"\s*\|\s*", ", ", value).strip()
    if match := _PARENTHESISED_ADDRESS.match(value):
        value = f"{match['name']}, {match['address']}"
    parts = [part.strip() for part in value.split(",") if part.strip()]
    if (
        len(parts) >= 3
        and re.search(r"\b(?:str(?:aße|asse)?\.?|weg|allee|platz)\s*\d", parts[0], re.I)
        and re.search(r"\b\d{5}\b", parts[1])
        and not re.search(r"\b\d{5}\b", parts[-1])
    ):
        return ", ".join((parts[-1], *parts[:-1]))
    return value


def _parse_detail_context(html: str, _event: dict | None = None) -> dict:
    parser = _ContentItemParser()
    parser.feed(html or "")
    venue_parts: list[str] = []
    place, room = parser.fields.get("ort", ""), parser.fields.get("raum", "")
    if _STREET_FIRST.match(place) and room and not re.search(r"\b\d{5}\b", room):
        # "Ort" holds only the street address and "Raum" names the place
        # (LVR-LandesMuseum for an off-site walk): lead with the name.
        place, room = room, place
    head, _, rest = place.partition(",")
    if rest.strip() and room and head.strip().casefold() == room.strip().casefold():
        # "Auditorium, Kunstmuseum Bonn …" with Raum "Auditorium": the building
        # must lead, the room follows below.
        place = rest.strip()
    for raw_part in (place, room):
        part = _address_last(raw_part)
        key = re.sub(r"\s*\([^)]*\)", "", part).strip(" ,").casefold()
        existing_keys = {
            re.sub(r"\s*\([^)]*\)", "", value).strip(" ,").casefold()
            for value in venue_parts
        }
        if part and key not in existing_keys:
            venue_parts.append(part)
    return {
        "venue": ", ".join(part for part in venue_parts if part),
        "price": parser.fields.get("eintrittspreis", "") or parser.fields.get("preis", ""),
        "target_groups": parser.fields.get("zielgruppen", "") or parser.fields.get("target groups", ""),
        "event_format": parser.fields.get("veranstaltungsformat", ""),
    }


def _valid_duration(props: dict, start: datetime, end: datetime) -> bool:
    """Reject visibly corrupt centuries-long Plone end dates without hiding exhibitions."""
    if not start <= end <= start + _MAX_DURATION:
        return False
    if end <= start + _ORDINARY_EVENT_MAX_DURATION:
        return True
    text = f"{props.get('SUMMARY', '')} {props.get('DESCRIPTION', '')}"
    return bool(_LONG_RUNNING_RE.search(text))


def _merge_context(event: dict, context: dict) -> dict:
    enriched = dict(event)
    if context.get("event_format"):
        enriched["event_format"] = context["event_format"]
    if context.get("target_groups"):
        enriched["target_groups"] = context["target_groups"]
    if context.get("venue") and (not event.get("venue") or not _is_destillier_donnerstag(event)):
        enriched["venue"] = context["venue"]
    if context.get("price"):
        raw_price = context["price"][:160]
        inferred_price = common.infer_free_admission_price(
            enriched.get("title", ""), enriched.get("description", ""), context["price"],
        )
        paid_amounts = [
            float(value.replace(",", "."))
            for value in re.findall(r"(\d+(?:[,.]\d+)?)\s*(?:€|Euro\b)", raw_price, re.I)
        ]
        enriched["price"] = (
            raw_price if inferred_price == "kostenlos" and any(amount > 0 for amount in paid_amounts)
            else inferred_price or raw_price
        )
    return enriched


def _fetch_ifb_detail(url: str) -> str:
    return common.fetch_detail_url(url, cache_namespace=_IFB_CACHE_NAMESPACE, timeout=15)


def _is_destillier_donnerstag(event: dict) -> bool:
    return str(event.get("link") or "").startswith(
        "https://www.uni-bonn.de/de/veranstaltungen/destillier-donnerstag",
    ) and bool(re.match(r"^destillier[\s-]+donnerstag\b", event.get("title", ""), re.I))


def _enrich_details(
    events: list,
    detail_fetcher: Callable[..., str] | None = None,
    *,
    source: str = _SOURCE,
    cache_namespace: str = _CACHE_NAMESPACE,
) -> list:
    return rc.enrich_descriptions(
        events,
        source=f"{source} detail",
        cache_namespace=cache_namespace,
        extract_context=_parse_detail_context,
        fallback=lambda event: event.get("description", ""),
        timeout=15,
        detail_fetcher=detail_fetcher or _fetch_detail,
        needs_enrichment=lambda event: not event.get("venue") or _is_destillier_donnerstag(event),
        merge_context=_merge_context,
    )


def _public_events(events: list) -> list:
    """Drop events whose detail page names only university-internal target groups.

    A missing field (failed detail fetch, Institut français pages) keeps the event.
    """
    public = []
    for event in events:
        target_groups = event.pop("target_groups", "")
        if not target_groups or _PUBLIC_TARGET_GROUPS.search(target_groups):
            public.append(event)
    return public


def _correct_categories(events: list) -> list:
    for event in events:
        event_format = event.pop("event_format", "").strip().casefold()
        explicit_key = {"workshop": "workshop", "ausstellung": "exhibition", "vortrag": "talk"}.get(event_format)
        if explicit_key:
            # The event's format outranks descriptions of its associated programme.
            result = category_taxonomy.categorize_event(
                event_format, event.get("title", ""), default_category_key=explicit_key, category_locked=True,
            )
            event["category_key"] = result["key"]
            event["category_label"] = result["label"]
            event["category_confidence"] = result["confidence"]
            event["category_reason"] = result["reason"]
            continue
        category_text = event.get("category", "").casefold()
        event_text = f"{event.get('title', '')} {event.get('description', '')}"
        title_text = event.get("title", "")
        key = ""
        if "welcome days" in category_text:
            key = "talk"
        elif re.match(r"cin[ée](?:club|f[êe]te)\b", title_text, re.I):
            # Institut français film series; synopses otherwise read as children's events.
            key = "cinema"
        elif _is_destillier_donnerstag(event):
            # The scent lab is a hands-on format, even when its theme mentions a market.
            key = "workshop"
        elif re.search(r"\b(?:ausstellung|exhibition)\b", event_text, re.I):
            key = "exhibition"
        elif re.search(r"\bcake baking evening\b", title_text, re.I):
            # Stable International Club series: participants bake and exchange
            # recipes themselves, rather than attending a food presentation.
            key = "workshop"
        elif re.search(r"\bgame design studio session\b", title_text, re.I):
            # Stable Games Community series built around presenting, testing and
            # refining participants' game prototypes.
            key = "workshop"
        if key:
            category = category_taxonomy.CATEGORY_BY_KEY[key]
            event["category_key"] = category["key"]
            event["category_label"] = category["label"]
            event["category_confidence"] = 1.0
            event["category_reason"] = f"source:{key}"
    return events


def fetch() -> list:
    try:
        events = common.fetch_ical(
            _ICAL_URL,
            _SOURCE,
            "Bonn",
            trust=1.0,
            source_id=_SOURCE_ID,
            event_filter=_valid_duration,
            fetcher=_fetch_calendar,
        )
        return _correct_categories(_public_events(_enrich_details(events)))
    except Exception as exc:
        common.log_source_error(_SOURCE, exc, source_id=_SOURCE_ID)
        return []


def fetch_institut_francais() -> list:
    try:
        events = common.fetch_ical(
            _IFB_ICAL_URL,
            _IFB_SOURCE,
            "Bonn",
            trust=1.0,
            source_id=_IFB_SOURCE_ID,
            # Also drops the quarterly "Kulturkalender zum Download" pseudo-event.
            event_filter=_valid_duration,
        )
        return _correct_categories(_public_events(_enrich_details(
            events,
            _fetch_ifb_detail,
            source=_IFB_SOURCE,
            cache_namespace=_IFB_CACHE_NAMESPACE,
        )))
    except Exception as exc:
        common.log_source_error(_IFB_SOURCE, exc, source_id=_IFB_SOURCE_ID)
        return []
