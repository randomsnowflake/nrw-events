"""
Bonn.de — the city's official event channels.

Fetchers, all reading bonn.de:
  fetch_events()           — citykey JSON (capped at 5001 occurrences) plus the
                             paginated RSS search over the import window for the
                             records the JSON drops; their dates come from each
                             detail page's schema.org eventSchedule.
  fetch_events_json()      — legacy JSON-only fallback for tests/manual probes.
  fetch_press_festivals()  — retired annual-planning parser for offline replay.
  fetch_sports()           — the public Sportveranstaltungen teaser page. This
                             exposes sport/active events that the primary JSON
                             source intentionally filters out.
"""

import contextlib
import json
import os
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from html import unescape

from .. import (
    category_taxonomy,
    common,
    http,
    richtext,
    run_state,
)
from ..location import municipality_for_locality
from ..normalization import source_address_wins
from . import regional_common as rc
from .bonn_policy import _SCHEMA_WEEKDAYS, _active_reviewed_map, _clean_event_href, _clock
from .bonn_policy import _schedule_occurrences as _schedule_occurrences
from .bonn_press_parser import (
    _press_date_ranges as _press_date_ranges,
)
from .bonn_press_parser import (
    _press_event_title as _press_event_title,
)
from .bonn_press_parser import (
    _press_event_venue as _press_event_venue,
)
from .bonn_sports import (
    _apply_reviewed_sport_occurrence_corrections as _apply_reviewed_sport_occurrence_corrections,
)
from .bonn_sports import (
    _enrich_sport_details as _enrich_sport_details,
)
from .bonn_sports import (
    _parse_sport_time as _parse_sport_time,
)
from .bonn_sports import (
    events_from_sport_teasers as events_from_sport_teasers,
)
from .bonn_sports import (
    fetch_sports as fetch_sports,
)

# Full official event calendar as structured JSON. This endpoint has repeatedly
# emitted malformed/truncated payloads and can miss entries visible in the public
# calendar, so it is kept only as a last-resort fallback/manual probe.
_EVENTS_JSON_URL = "https://www.bonn.de/citykey/events-json.php"

# Two open-data GeoJSON layers of cultural venues (point + name). Used to pin an
# event to its exact stage instead of the city centroid when the locationName
# matches. Source: Offene Daten Bonn (stadtplan.bonn.de).
_VENUE_GEOJSON_URLS = (
    "https://stadtplan.bonn.de/geojson?OD=4490",  # Schauspiel / Theater / Oper
    "https://stadtplan.bonn.de/geojson?OD=4489",  # Kleinkunst / Kabarett / Varieté
)

# Curated Bonn topic taxonomy → canonical public category. Unlike keyword
# hints, these finite source-owned topics are authoritative when unambiguous.
# Format-only values stay allowlisted but must remain classifier input.
_SOURCE_CATEGORY_MAP = {
    "Fest/Festival": "festival",
    "Musik/Konzert": "concert",
    "Kabarett": "stage",
    "Kabarett/Comedy": "stage",
    "Tanz": "stage",
    "Theater": "stage",
    "Theater/Oper": "stage",
    "Ausstellungen": "exhibition",
    "Ausstellung": "exhibition",
    "Tour": "outdoor",
    "Führung/Rundgang": "outdoor",
    "Lesung": "talk",
    "Vorträge/Lesungen/Diskussionen": "talk",
    "Vortrag/Diskussion": "talk",
    "Märkte/Messen": "market",
    "Markt/Messe": "market",
    "Film/Medien": "cinema",
    "Aktion/Workshop": "workshop",
    "Kurs": "workshop",
    "Treffen/Austausch": "activities",
    "Karneval": "festival",
    "Martinszug": "festival",
    "Gedenkveranstaltung": "other",
    "Tag des offenen Denkmals": "festival",
    "Beethovenfest": "concert",
    "Weihnachtsmarkt": "market",
    "Wissenschaftsnacht-Vorträge": "talk",
}
_ALLOW = set(_SOURCE_CATEGORY_MAP) | {"Führungen/Rundgänge/Touren"}
_FREE_ACTIVITY_ALLOW = {
    "Aktion/Workshop", "Bonn-Information", "Familien/Kinder", "Ferienaktion",
    "Kinder (0 bis 5 Jahre)", "Kinder (5 bis 12 Jahre)", "Kultur", "Sport",
    "Tourismus",
}
_FREE_EVENT_SCORE_FLOOR = 0.45
_BLOCK = {
    "Sprechstunde", "Sitzung", "Sitzungstermine Ausschüsse", "Sitzungstermine Bezirksvertretung",
    "Informations-Veranstaltung", "Tagungen/Kongresse", "Tagung/Kongress", "Stadtverwaltung",
    # Bonn singularised its labels; keep both spellings blocked so the rename
    # cannot quietly turn professional training into importable events.
    "Fortbildungen", "Fortbildung",
    "Beratung", "Spendenaktion", "Hilfsaktion", "Online-Veranstaltung", "Bürger*innenbeteiligung",
    "Next Stop Job", "Bürger*innensprechstunde OB Déus",
}
_KNOWN_SOURCE_CATEGORIES = (
    _ALLOW | _FREE_ACTIVITY_ALLOW | _BLOCK | {
        "Bonn", "Kostenlos", "! Stadtbezirk", "Beethovenjahr 2027",
        "Integration/Migration/Interkultur (intern)", "Förderschule", "Polylino - Alle lesen",
        # Section/navigation labels can appear in teaser markup, but are not
        # event topics and must not make those cards importable.
        "Ausgehen. Erleben.", "Veranstaltungen. Kalender.", "Barrierefreie Stadt.",
        # Bonn's feed also mixes campaigns, audiences, districts, institutions,
        # accessibility facets and navigation labels into the category array.
        # They are known metadata dimensions, not canonical event formats; keep
        # them neutral instead of reporting the same false taxonomy drift on
        # every refresh.
        "100 Jahre Bad Godesberg", "30 Jahre UN-Stadt Bonn", "Bonn hilft Cherson",
        "Aktiv gegen Einsamkeit", "Bad Godesberg", "Beethoven",
        "Beethoven-Orchester", "Beethovenhalle", "Beuel",
        "Bürgerschaftliches Engagement", "Demokratie", "Digitales/Bildung",
        "Erwachsene", "Europa", "Familien", "Ferienprogramm", "Frankreich",
        "Grundschule",  # Audience/institution facet, not an event format.
        "Für Einzelgäste an festen Terminen",
        "Für Einzelgäste und Gruppen mit eigener Gästeführung",
        "Für Gruppen mit eigener Gästeführung", "Gesundheit", "Gleichstellung", "Hardtberg",
        "Haus der Natur", "Inklusionsthemen", "Inklusiv konzipiert",
        "Integration/Migration/Interkultur", "Integration/Migration", "Internationales", "Jugendliche",
        "Junge Erwachsene", "Klima", "Kunstmuseum", "Nachhaltigkeit", "Ukraine", "Weltkindertag/Kinderrechtewochen",
        "Kinder (10 bis 14 Jahre)", "Nachhaltigkeits-Hub Region Bonn",
        "Portal",  # Navigation label alongside actual event topics.
        # Facets only the per-record iCal export carries (taxonomy root, school
        # types, institutions, renamed topics); RSS-window records read them.
        "!Themengebiete (Veranstaltungskalender)", "Berufskolleg",
        "Ernst-Moritz-Arndt-Haus", "Gedenkstätte", "Gesamtschule",
        "Gesundheit/Pflege", "Gymnasium", "Hauptschule", "Kulturrucksack",
        "Ludwig-van-Beethoven-Musikschule Bonn", "Medienzentrum",
        "Nachhaltigkeit/Umwelt", "Quatsch keine Oper!", "Realschule",
        "Schule/Bildung", "Schulpsychologie", "Stadtmuseum", "Theater Bonn. Oper.",
        "Theater Bonn. Schauspiel.", "Theater Bonn. Tanz.", "Waldorfschule", "Weiterbildungskolleg", "Wirtschaft",
        # Reading-festival umbrella, not an occurrence's format or admission.
        # Its events also carry topics such as Aktion/Workshop or Lesung.
        "Käpt´n Book",
        "Beratungsstelle für Eltern, Kinder und Jugendliche", "SDG-Tage",
        "Seniorinnen und Senioren", "Sitzungstermine Rat",
        "Stadtbibliothek", "Startseite", "Volkshochschule", "Weihnachten",
        "Weitere Veranstaltungen", "Wissenschaft", "Wissenschaft / Wirtschaft",
        "barrierefreier Zugang", "inklusiv",
    }
)

_venue_points_cache = None
def _env_number(name: str, default: float) -> float:
    try:
        return max(float(os.environ.get(name, str(default))), 0)
    except (TypeError, ValueError):
        return default

def _reset_detail_context_cache() -> None:
    """Compatibility hook for isolated tests using the shared raw-page cache."""
    common._reset_detail_page_cache("bonn-detail")


def _loads_event_items(raw: str) -> object:
    """Parse Bonn's event payload, tolerating server log lines appended after JSON.

    The city endpoint has occasionally emitted a valid JSON array prefix followed
    by PHP/SiteKit log text when its server is unhealthy. Keep the source useful
    by trimming only that clearly marked trailing log tail.
    """
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        match = re.search(r"(?<=\})(?:\r?\n)?\[\d{4}-\d{2}-\d{2}T", raw)
        if not (raw.lstrip().startswith("[") and match):
            raise
        return json.loads(raw[:match.start()] + "]")


def _venue_points() -> dict:
    """Lazy {venue_name_lower: (lat, lon)} from the two Bonn GeoJSON layers."""
    global _venue_points_cache
    if _venue_points_cache is not None:
        return _venue_points_cache
    pts: dict = {}
    for url in _VENUE_GEOJSON_URLS:
        try:
            with http._optional_detail_request(url):
                data = json.loads(common.fetch_url(
                    url,
                    timeout=15,
                    accept="application/geo+json,application/json,*/*;q=0.8",
                    sec_fetch_mode="cors",
                    sec_fetch_dest="empty",
                ))
        except Exception as e:
            common.log_source_error(
                "Bonn venue GeoJSON", e, source_id="bonn-venue-geojson",
                error_type="OptionalDetailWarning",
            )
            continue
        finally:
            # Retry-budget errors differ from socket errors; attribute by identity.
            http._record_endpoint(url, source_id="bonn-venue-geojson")
        for feat in data.get("features", []):
            name = ((feat.get("properties") or {}).get("name") or "").strip().lower()
            coords = (feat.get("geometry") or {}).get("coordinates") or []
            if name and len(coords) == 2:
                lon, lat = coords[0], coords[1]
                pts[name] = (lat, lon)
    _venue_points_cache = pts
    return pts


def _parse_dt(value: str) -> datetime | None:
    """Parse the feed's 'YYYY-MM-DD HH:MM:SS' (or bare date) into a datetime."""
    return common.parse_iso_date((value or "").strip())


def _concise_detail_description(value: str) -> str:
    """Clean detail enrichment, applying only an explicitly configured limit."""
    cleaned = re.sub(r"\s+", " ", value or "").strip()
    max_chars = int(_env_number("NRW_EVENTS_BONN_DETAIL_DESCRIPTION_MAX_CHARS", 0))
    if not max_chars or len(cleaned) <= max_chars:
        return cleaned
    if max_chars == 1:
        return "…"

    room = max(max_chars - 1, 1)
    candidate = cleaned[:room].rstrip()
    sentence_ends = [
        match.end() for match in re.finditer(r'[.!?](?:["”’)]*)', candidate)
        if match.end() >= max_chars * 0.45
    ]
    if sentence_ends:
        shortened = candidate[:sentence_ends[-1]].rstrip()
    else:
        shortened = candidate.rsplit(" ", 1)[0].rstrip(" ,;:") or candidate
    return f"{shortened}…"


_DETAIL_LOGISTICS_PREFIX = re.compile(
    r"^(?:datum|uhrzeit|zeit|beginn|ende|lokation|veranstaltungsort|ort|künstler|"
    r"kuenstler|tickets?|preis|eintritt|anmeldung|kontakt)\s*:",
    re.I,
)


def _is_detail_logistics(text: str) -> bool:
    stripped = text.strip()
    return bool(
        _DETAIL_LOGISTICS_PREFIX.match(stripped)
        or re.match(r"^\d{1,2}:\d{2}\s+Uhr\b", stripped, re.I)
        or re.match(r"^\d{1,2}\.\d{1,2}\.20\d{2}$", stripped)
        or (len(stripped) <= 45 and re.match(r"^\d{1,2}\.\s+.*20\d{2}$", stripped))
    )


def _detail_rich_text(html: str) -> str:
    """The same body copy as the allowed HTML subset, headings and lists intact.

    ``_detail_paragraphs`` reduces each block to a line of text because the rest
    of the pipeline reasons over plain strings. The detail page can show more
    than that, so the raw fragments are sanitized a second time here — the
    logistics blocks that ``_join_detail_paragraphs`` drops are skipped so both
    forms describe the same event.
    """
    fragments = []
    intro = re.search(r'<div class="SP-ArticleHeader__intro[^"]*"[^>]*>(.*?)</div>', html, flags=re.S)
    if intro:
        fragments.append(intro.group(1))
    fragments.extend(re.findall(r'<div data-sp-table class="SP-Paragraph">(.*?)</div>', html, flags=re.S))

    kept = []
    for fragment in fragments:
        rendered = richtext.sanitize_rich_text(fragment)
        plain = richtext.to_plain_text(rendered)
        if plain and not _is_detail_logistics(plain):
            kept.append(rendered)
    return richtext.sanitize_rich_text(
        "".join(kept),
        int(_env_number("NRW_EVENTS_BONN_DETAIL_DESCRIPTION_MAX_CHARS", 0)) or None,
    )


def _detail_paragraphs(html: str) -> list[str]:
    parts = []
    intro = re.search(r'<div class="SP-ArticleHeader__intro[^"]*"[^>]*>(.*?)</div>', html, flags=re.S)
    if intro:
        text = common.clean_html(intro.group(1))
        if text:
            parts.append(text)

    for block in re.findall(r'<div data-sp-table class="SP-Paragraph">(.*?)</div>', html, flags=re.S):
        paragraphs = []
        for tag, raw in re.findall(r"<(p|li)\b[^>]*>(.*?)</\1>", block, re.S | re.I):
            text = common.clean_html(raw)
            if text:
                paragraphs.append(f"• {text}" if tag.casefold() == "li" else text)
        if paragraphs:
            parts.extend(paragraphs)
        else:
            text = common.clean_html(block)
            if text:
                parts.append(text)
    return parts


def _join_detail_paragraphs(parts: list[str]) -> list[str]:
    filtered = []
    index = 0
    while index < len(parts):
        text = re.sub(r"\s+", " ", parts[index]).strip()
        if not text or _is_detail_logistics(text):
            index += 1
            continue
        is_heading = (
            not text.startswith("• ")
            and len(text) <= 60
            and not re.search(r'\.["”’)]*$', text)
        )
        if is_heading and index + 1 < len(parts):
            following = re.sub(r"\s+", " ", parts[index + 1]).strip()
            if following and not _is_detail_logistics(following):
                separator = " " if re.search(r"[?:!]$", text) else ": "
                text = f"{text}{separator}{following}"
                index += 1
        filtered.append(text)
        index += 1
    return filtered


def _render_detail_paragraphs(paragraphs: list[str]) -> str:
    """Join the extracted paragraphs the way the detail page laid them out.

    These parts were already separated by the source's own ``<p>`` and ``<li>``
    tags; joining them with a space was what turned a structured page into one
    block of running text. Consecutive bullets stay a list rather than becoming
    a stack of one-line paragraphs.
    """
    rendered = ""
    for paragraph in paragraphs:
        if not rendered:
            rendered = paragraph
            continue
        both_bullets = paragraph.startswith("• ") and rendered.rsplit("\n", 1)[-1].startswith("• ")
        rendered += ("\n" if both_bullets else "\n\n") + paragraph
    return rendered


def _paragraph_aware_detail_description(parts: list[str]) -> str:
    paragraphs = _join_detail_paragraphs(parts)
    if not paragraphs:
        return ""
    max_chars = int(_env_number("NRW_EVENTS_BONN_DETAIL_DESCRIPTION_MAX_CHARS", 0))
    if not max_chars:
        return _render_detail_paragraphs(paragraphs)

    selected: list[str] = []
    omitted = False
    for paragraph in paragraphs:
        candidate = _render_detail_paragraphs([*selected, paragraph])
        if len(candidate) <= max_chars:
            selected.append(paragraph)
            continue
        omitted = True
        if not selected:
            return _concise_detail_description(paragraph)
        break

    description = _render_detail_paragraphs(selected)
    if omitted and len(description) < max_chars:
        description = f"{description}…"
    return description


_ALWAYS_TICKETED_VENUE_PATTERN = re.compile(
    r"\bgop[-\s]*variet[ée](?:[-\s]*theater)?[-\s]*bonn\b",
    re.IGNORECASE,
)


def _detail_admission(html: str) -> str:
    """Read explicit visitor admission from Bonn's detail page."""
    for raw_label, raw_value in re.findall(
        r"<tr\b[^>]*>\s*<th\b[^>]*>(.*?)</th>\s*<td\b[^>]*>(.*?)</td>\s*</tr>",
        html or "",
        re.I | re.S,
    ):
        label = common.clean_html(raw_label)
        if label.casefold() not in {"einlass", "eintritt", "kosten", "preis"}:
            continue
        value = common.clean_html(raw_value)
        if price := common.infer_free_admission_price(label, value):
            return price

    admission_section = next((
        section for section in re.findall(
            r"<section\b[^>]*>.*?</section>",
            html or "",
            re.IGNORECASE | re.DOTALL,
        )
        if re.search(r"\bid=[\"']eintritt[\"']", section, re.IGNORECASE)
    ), "")
    if admission_section:
        for raw_paragraph in re.findall(
            r"<p\b[^>]*>(.*?)</p>",
            admission_section,
            re.IGNORECASE | re.DOTALL,
        ):
            paragraph = common.clean_html(raw_paragraph)
            if price := common.infer_free_admission_price("Eintritt", paragraph):
                return price
        section_text = common.clean_html(admission_section)
        if price := common.infer_free_admission_price("Eintritt", section_text):
            return price
        amounts = re.findall(
            r"(?<!\d)(\d+(?:[.,]\d{1,2})?)\s*(?:€|eur\b|euro\b)",
            section_text,
            re.IGNORECASE,
        )
        if amounts:
            values = [float(amount.replace(",", ".")) for amount in amounts]
            return "kostenpflichtig" if any(value > 0 for value in values) else "kostenlos"
    return ""


def _event_admission(price: str, venue: str, detail_context: dict) -> tuple[str, str]:
    """Resolve stale Bonn category tags against stronger event/venue evidence."""
    if _ALWAYS_TICKETED_VENUE_PATTERN.search(common.clean_html(venue or "")):
        return "kostenpflichtig", "explicit"
    detail_price = detail_context.get("price", "")
    if detail_price:
        return detail_price, detail_context.get("admission_basis", "")
    return price, ""


def _address_locality(address: str) -> tuple[str, str]:
    """Return ``(town, address)`` with a non-municipal locality repaired.

    Bonn.de emits the Stadthaus as ``Berliner Platz 2, 53111, Stadthaus``:
    its CMS puts the place name where the town belongs. The postcode decides
    the municipality, and the published address carries the same town.
    """
    parts = [part.strip() for part in (address or "").split(",") if part.strip()]
    if not parts:
        return "", address
    town = re.sub(r"^\d{4,5}\s*", "", parts[-1]).strip()
    municipality = municipality_for_locality(town, address)
    if not town or municipality == town:
        return town, address
    parts[-1] = parts[-1][: -len(town)] + municipality
    return municipality, ", ".join(parts)


def _parse_detail_context(html: str) -> dict:
    """Extract description and structured location facts from a Bonn detail page."""
    context: dict = {
        "description": "",
        "description_html": "",
        "venue": "",
        "venue_address": "",
        "venue_latitude": None,
        "venue_longitude": None,
        "city": "",
        "start_time": "",
        "end_time": "",
    }

    schedule_match = re.search(
        r'''<section[^>]+class=["'][^"']*(?:EventInformation__date|SP-EventInformation__scheduling)[^"']*["'][^>]*>(.*?)</section>''',
        html or "",
        re.I | re.S,
    )
    if schedule_match:
        clocks = re.findall(
            r'<span[^>]+class="[^"]*SP-Scheduling__time[^"]*"[^>]*>\s*([^<]+?)\s*</span>',
            schedule_match.group(1),
            re.I | re.S,
        )
        normalized_clocks = [
            match.group(0)
            for value in clocks
            if (match := re.search(r"\b\d{1,2}:\d{2}\b", common.clean_html(value)))
        ]
        if normalized_clocks:
            context["start_time"] = normalized_clocks[0]
        if len(normalized_clocks) > 1:
            context["end_time"] = normalized_clocks[1]

    # Some municipal records are syndicated copies and name the organizer's
    # first-party detail page explicitly.  Prefer that visitor-facing source
    # while retaining Bonn.de in source_links as discovery provenance.  Keep
    # this deliberately narrow to the Kunstmuseum exhibition route: generic
    # external links on event pages also include maps, ticket shops and sponsors.
    primary_match = re.search(
        r'href="(https://www\.kunstmuseum-bonn\.de/de/ausstellungen/[^"?#]+/)"',
        html or "",
        re.I,
    )
    if primary_match:
        context["primary_url"] = primary_match.group(1)

    seen = set()
    description_parts = []
    for text in _detail_paragraphs(html):
        key = text.lower()
        if key and key not in seen:
            seen.add(key)
            description_parts.append(text)
    # "Weitere Termine" lists the next dates, elides the rest and names the
    # last one: "letztmalig 20.12.2026".
    final = re.search(
        r'SP-Scheduling__last[^>]*>\s*letztmalig\b.*?'
        r'SP-Scheduling__day[^>]*>(\d{1,2})<.*?SP-Scheduling__month[^>]*>(\d{1,2})<.*?SP-Scheduling__year[^>]*>(\d{4})<',
        html or "", re.I | re.S,
    )
    if final:
        day, month, year = final.groups()
        context["final_date"] = f"{year}-{int(month):02d}-{int(day):02d}"
    # A bold "Öffnungszeiten:" label (NAHT, 10/2026) or a paragraph opening with
    # it (Akademisches Kunstmuseum, 10/2026) names the event's weekly hours; an
    # inline "Ticketshop Öffnungszeiten" is the box office.
    hours = re.search(r"<strong>\s*Öffnungszeiten\s*</strong>\s*:?(.*?)(?=<strong>|<h\d|</div>)", html or "", re.I | re.S) or re.search(
        r"<p>\s*Öffnungszeiten\s*:(.*?)</p>", html or "", re.I | re.S)
    hours_text = "; ".join(filter(None, (rc.clean(part) for part in re.split(r"</p>", hours.group(1))))) if hours else ""
    if 0 < len(hours_text) <= 200:
        context["opening_hours"] = hours_text
    if exceptions := _schedule_exceptions("\n".join(description_parts)):
        context["schedule_exceptions"] = exceptions
    context["description"] = _paragraph_aware_detail_description(description_parts)
    context["description_html"] = _detail_rich_text(html)
    if price := _detail_admission(html):
        context["price"] = price
        context["admission_basis"] = "explicit"

    for raw_json in re.findall(r'<script[^>]+type="application/ld\+json"[^>]*>(.*?)</script>', html, flags=re.S):
        try:
            data = json.loads(unescape(raw_json).strip())
        except Exception:
            continue
        graph = data.get("@graph") if isinstance(data, dict) else None
        nodes = list(graph) if isinstance(graph, list) else []
        if isinstance(data, dict):
            nodes.append(data)
        for node in nodes:
            if not isinstance(node, dict) or node.get("@type") != "Event":
                continue
            schedules = node.get("eventSchedule") or []
            if isinstance(schedules, dict):
                schedules = [schedules]
            for schedule in schedules:
                if not isinstance(schedule, dict):
                    continue
                if not context["start_time"]:
                    context["start_time"] = str(schedule.get("startTime") or "").strip()
                if not context["end_time"]:
                    context["end_time"] = str(schedule.get("endTime") or "").strip()
                if context["start_time"] and context["end_time"]:
                    break
            if weekdays := _schedule_weekdays(schedules):
                context["open_weekdays"] = weekdays
            context["schedules"] = [schedule for schedule in schedules if isinstance(schedule, dict)]
            locations = node.get("location") or []
            if isinstance(locations, dict):
                locations = [locations]
            if not locations:
                continue
            location = locations[0] or {}
            if not isinstance(location, dict):
                continue
            context["venue"] = (location.get("name") or "").strip()
            address = location.get("address") or {}
            if isinstance(address, dict):
                street = str(address.get("streetAddress") or "").strip()
                postal_code = str(address.get("postalCode") or "").strip()
                source_locality = str(address.get("addressLocality") or "").strip()
                context["city"] = (
                    municipality_for_locality(source_locality, postal_code)
                    if source_locality else ""
                )
                locality = " ".join(part for part in (postal_code, context["city"]) if part)
                context["venue_address"] = ", ".join(part for part in (street, locality) if part)
            elif isinstance(address, str):
                context["venue_address"] = common.clean_html(address)
            geo = location.get("geo") or {}
            if isinstance(geo, dict):
                try:
                    latitude = float(geo.get("latitude", ""))
                    longitude = float(geo.get("longitude", ""))
                except (TypeError, ValueError):
                    pass
                else:
                    if -90 <= latitude <= 90 and -180 <= longitude <= 180:
                        return {**context, "venue_latitude": latitude,
                                "venue_longitude": longitude}
            return context

    return context


def _schedule_weekdays(schedules: list) -> list[int]:
    """Return the weekly opening days (0 = Monday) of schema.org schedules.

    One-off schedules (a vernissage) are their own listing row and are skipped.
    Anything else, such as a daily ``P1D`` repeat, leaves the days unknown, and so
    do weekly schedules that disagree: they are date-scoped seasons, not one week.
    """
    days: set[int] = set()
    weeks: set[frozenset[int]] = set()
    for schedule in schedules:
        if not isinstance(schedule, dict):
            return []
        by_day = schedule.get("byDay")
        by_day = [by_day] if isinstance(by_day, str) else by_day
        if schedule.get("repeatFrequency") == "P1W" and isinstance(by_day, list) and by_day:
            names = [str(day).rsplit("/", 1)[-1] for day in by_day]
            if any(name not in _SCHEMA_WEEKDAYS for name in names):
                return []
            week = frozenset(_SCHEMA_WEEKDAYS[name] for name in names)
            weeks.add(week)
            days.update(week)
        elif not (schedule.get("startDate") and schedule.get("startDate") == schedule.get("endDate")):
            return []
    return sorted(days) if len(weeks) == 1 and len(days) < 7 else []


def _apply_detail_time(event: dict, context: dict) -> dict:
    """Fill a listing occurrence's missing end time from its detail page."""
    if hours := str(context.get("opening_hours") or ""):
        # Survives the restricted-copy boundary; exhibition runs prefer it over
        # the one clock bonn.de copies onto every repeat date.
        event["time_note"] = event.get("time_note") or f"Öffnungszeiten: {hours}"
    start_time = str(context.get("start_time") or "").strip()
    end_time = str(context.get("end_time") or "").strip()
    if not (re.fullmatch(r"\d{1,2}:\d{2}", start_time) and re.fullmatch(r"\d{1,2}:\d{2}", end_time)):
        return event
    start_time = ":".join((start_time.split(":", 1)[0].zfill(2), start_time.split(":", 1)[1]))
    end_time = ":".join((end_time.split(":", 1)[0].zfill(2), end_time.split(":", 1)[1]))
    listed_start = str(event.get("time") or "").split("–", 1)[0]
    if listed_start not in ("", start_time):
        return event
    occurrence = common.parse_iso_date(str(event.get("start_date") or event.get("date") or ""))
    if not occurrence:
        return event
    start_hour, start_minute = map(int, start_time.split(":"))
    end_hour, end_minute = map(int, end_time.split(":"))
    start = occurrence.replace(hour=start_hour, minute=start_minute, tzinfo=common.LOCAL_TIMEZONE)
    end = occurrence.replace(hour=end_hour, minute=end_minute, tzinfo=common.LOCAL_TIMEZONE)
    if end <= start:
        end += timedelta(days=1)
    event["time"] = f"{start_time}–{end_time}"
    event["start_at"] = start.isoformat(timespec="minutes")
    event["end_at"] = end.isoformat(timespec="minutes")
    event["end_date"] = end.strftime("%Y-%m-%d")
    event["all_day"] = False
    event["ongoing"] = False
    return event


def _fetch_detail_context(link: str, timeout: float = 15, *, optional: bool = False) -> dict:
    """``optional``: a missing page is expected (seasonal), not a source outage."""
    if not link or "bonn.de/veranstaltungskalender/" not in link:
        return {}
    try:
        with http._optional_detail_request(link) if optional else contextlib.nullcontext():
            html = common.fetch_detail_url(
                link,
                cache_namespace="bonn-detail",
                cache_failures=True,
                timeout=timeout,
                retry_attempts=1,
                accept="text/html,*/*;q=0.8",
                sec_fetch_mode="navigate",
                sec_fetch_dest="document",
            )
        return _parse_detail_context(html)
    except Exception as e:
        common.log_source_error("Bonn.de detail", e, error_type="OptionalDetailWarning" if optional else "")
        return {}


def _apply_detail_location(event: dict, context: dict) -> dict:
    """Fill missing canonical location fields from Bonn.de's Event JSON-LD."""
    if source_address_wins(event, str(context.get("venue_address") or "")):
        event["venue_address"] = context["venue_address"]
    for field in (
        "venue_address",
        "venue_latitude",
        "venue_longitude",
    ):
        if event.get(field) in (None, "") and context.get(field) not in (None, ""):
            event[field] = context[field]
    return event


def _apply_detail_final_date(event: dict, context: dict) -> dict:
    """Keep the labelled last date and weekly opening days of a repeated listing."""
    final_date = str(context.get("final_date") or "")
    if final_date > str(event.get("start_date") or event.get("date") or "9999"):
        event["details"] = {**(event.get("details") or {}), "final_date": final_date}
    if context.get("open_weekdays"):
        # Lets a merged exhibition run drop the days it is closed (Kulturbunker: Sa/So only).
        event["details"] = {**(event.get("details") or {}), "open_weekdays": context["open_weekdays"]}
    return event


def _apply_detail_source_link(event: dict, context: dict) -> dict:
    """Promote a verified first-party exhibition URL without losing provenance."""
    primary_url = str(context.get("primary_url") or "").strip()
    municipal_url = str(event.get("link") or "").strip()
    if not primary_url:
        return event
    event["link"] = primary_url
    event["link_kind"] = "detail"
    event["source_links"] = list(dict.fromkeys(filter(None, (
        *(event.get("source_links") or []), municipal_url, primary_url,
    ))))
    return event


def _clean_free_title_prefix(title: str) -> str:
    """Remove Bonn.de editorial free-entry prefixes from display titles."""
    return re.sub(r"^\s*(?:kostenloser\s+eintritt|eintritt\s+frei)\s*:\s*", "", title or "", flags=re.I).strip()


def _unknown_source_categories(tags: set[str]) -> set[str]:
    return tags - _KNOWN_SOURCE_CATEGORIES


def _warn_unknown_source_categories(source: str, categories: set[str]) -> None:
    if categories:
        common.log_source_error(
            f"{source} category taxonomy",
            ValueError("unknown Bonn source categories: " + ", ".join(sorted(categories))),
            error_type="CategoryTaxonomyWarning",
        )


def _apply_source_category_mapping(ev: dict, tags: set[str]) -> dict:
    mapped_tags = sorted(tag for tag in tags if tag in _SOURCE_CATEGORY_MAP)
    mapped_keys = {_SOURCE_CATEGORY_MAP[tag] for tag in mapped_tags}
    tour_tags = tags & {"Führung/Rundgang", "Führungen/Rundgänge/Touren"}
    # The Christmas market can be the tour's subject without being its format.
    if (
        tour_tags
        and "Weihnachtsmarkt" in tags
        and not (tags & {"Markt/Messe", "Märkte/Messen"})
        and mapped_keys <= {"market", "outdoor"}
    ):
        mapped_keys = {"outdoor"}
        mapped_tags = sorted(tour_tags)
    if len(mapped_keys) != 1:
        # Conflicting or absent source categories remain keyword-classifier input.
        return ev
    key = mapped_keys.pop()
    # "Märkte/Messen" also files trade fairs: a "JugendBildungsmesse" is no market.
    title = str(ev.get("title") or "")
    if key == "market" and re.search(r"messe\b", title, re.I) and not re.search(r"markt|börse|boerse", title, re.I):
        return ev
    category = category_taxonomy.CATEGORY_BY_KEY[key]
    return {
        **ev,
        "category_key": key,
        "category_label": category["label"],
        "category_confidence": 1.0,
        "category_reason": "bonn-source-category:" + ", ".join(mapped_tags),
    }


def _apply_free_category_override(ev: dict, tags: set) -> dict:
    """Respect strong Bonn tags for free records admitted through free_allow."""
    if "Sport" in tags:
        return {
            **ev,
            "category_key": "sports",
            "category_label": "Sport & Bewegung",
            "category_confidence": max(ev.get("category_confidence", 0), 0.86),
            "category_reason": f"bonn-free-tag:Sport; {ev.get('category_reason', '')}".strip(),
        }
    if tags & {"Familien/Kinder", "Ferienaktion", "Kinder (0 bis 5 Jahre)", "Kinder (5 bis 12 Jahre)"}:
        return {
            **ev,
            "category_key": "kids",
            "category_label": "Familie & Kinder",
            "category_confidence": max(ev.get("category_confidence", 0), 0.86),
            "category_reason": f"bonn-free-tag:Familien/Kinder; {ev.get('category_reason', '')}".strip(),
        }
    return ev


def _calendar_listings_enabled() -> bool:
    return os.environ.get("NRW_EVENTS_BONN_CALENDAR_LISTINGS", "0").strip().lower() in {"1", "true", "yes"}


def fetch_events() -> list:
    """Official Bonn calendar → RSS feed and paginated RSS search window, detail pages once.

    bonn.de sits behind the kdvz bot gate, so requests are kept minimal. The
    citykey JSON feed is gone (404 since 2026-12-02); the RSS search window
    carries every record. The ~50 paginated server-rendered listing pages are
    off by default and can be re-enabled with
    ``NRW_EVENTS_BONN_CALENDAR_LISTINGS=1``. Detail pages use the fetch-once
    detail cache.
    """
    source = "Bonn.de Events"
    market = _fetch_beuel_nikolausmarkt(source)
    events: list = []
    if _calendar_listings_enabled():
        free_events = _fetch_free_calendar_events(source, enrich_details=False)
        calendar_events = _fetch_calendar_listing_events(source, enrich_details=False)
        events = _merge_fallback_events(free_events, calendar_events)
    events = _merge_fallback_events(
        events, _fetch_rss_events(source, enrich_details=False),
    )
    # The citykey JSON (events-json.php) returns 404 since 2026-12-02. The
    # paginated RSS search window carries every record and reports truncation.
    # The city removed the .php suffix, but an RSS item can still use the old URL.
    market_links = {BEUEL_NIKOLAUSMARKT_URL, f"{BEUEL_NIKOLAUSMARKT_URL}.php"} if market else set()
    events = _merge_fallback_events(events, _fetch_rss_window_events(source, market_links))
    if market:
        events = [event for event in events if _canonical_link(event.get("link") or "") not in market_links]
        events.append(market)
    events = _enrich_listing_details([event for event in events if not _replaced_calendar_occurrence(event)])
    if not any(
        _is_zugemuellt_edition(event) and event.get("status") in {"cancelled", "postponed"}
        for event in events
    ):
        exhibition = _zugemuellt_exhibition(source)
        if exhibition is not None:
            events.append(exhibition)
    return _drop_redundant_dated_title_variants(_correct_circus_2026_occurrences(events))


def _fetch_json_items() -> list:
    items = _loads_event_items(common.fetch_url(
        _EVENTS_JSON_URL,
        timeout=25,
        accept="application/json,*/*;q=0.8",
        sec_fetch_mode="cors",
        sec_fetch_dest="empty",
    ))
    if not isinstance(items, list):
        items = items.get("events", []) if isinstance(items, dict) else []
    return items


def fetch_events_json(
    source: str = "Bonn.de Events",
    *,
    include_fallbacks: bool = True,
    enrich_details: bool = True,
    items: list | None = None,
) -> list:
    """Legacy JSON fallback → dated, activity-only, venue-pinned events."""
    if items is None:
        try:
            items = _fetch_json_items()
        except Exception as e:
            if include_fallbacks:
                fallback = _fetch_rss_events(source)
                if fallback:
                    return fallback
            common.log_source_error(source, e)
            return []

    points = _venue_points()
    events = []
    unknown_categories = set()
    for item in items:
        title = (item.get("title") or "").strip()
        if not title:
            continue

        tags = set(item.get("category") or [])
        unknown = _unknown_source_categories(tags)
        unknown_categories.update(unknown)
        price = common.infer_free_admission_price(
            item.get("title", ""), item.get("description", ""),
            "kostenlos" if "Kostenlos" in tags else "",
        )
        policy = _importable_tags(tags, price)
        if not policy:
            continue
        allow, free_allow = policy

        start_dt = _parse_dt(item.get("startDate", ""))
        end_dt = _parse_dt(item.get("endDate", "")) or start_dt
        if not start_dt:
            continue  # no date → not a short-term plannable activity

        link = (item.get("link") or "").strip()
        description = (item.get("description") or "").strip()
        # Detail copy is display enrichment.  Keep the source record's original
        # classifier input so wording on a recurring meeting page cannot make a
        # valid structured occurrence disappear before it enriches the listing.
        classification_description = description
        venue = (item.get("locationName") or "").strip()
        identity_venue = venue
        detail_context = {}
        location_address = (item.get("locationAddress") or "").strip()
        if (
            enrich_details
            and link
            and common.window_contains(start_dt, end_dt)
            and (not description or not venue or not location_address)
        ):
            detail_context = _fetch_detail_context(link)
            description = description or detail_context.get("description", "")
            venue = venue or detail_context.get("venue", "")
            location_address = location_address or detail_context.get("venue_address", "")
            price = detail_context.get("price") or price
        if any(part.strip() for part in location_address.split(",")):
            town, location_address = _address_locality(location_address)
        else:
            town = detail_context.get("city", "")
        city = common.refine_city_from_text(
            town or "Bonn", " ".join((title, venue, description))
        )
        price, resolved_admission_basis = _event_admission(price, venue, detail_context)

        # Only the time string and the venue-coordinate pin are Bonn-specific;
        # make_event owns the window/radius/date/dict/junk machinery.
        time_text = ""
        if item.get("hasStartTime") and (start_dt.hour or start_dt.minute):
            time_text = f"{start_dt:%H:%M}"
            if item.get("hasEndTime") and end_dt and (end_dt.hour or end_dt.minute):
                time_text += f"–{end_dt:%H:%M}"

        category_tags = allow or free_allow
        ev = common.make_event(
            title, start_dt, end_dt, venue, city, classification_description, link,
            source, ", ".join(sorted(category_tags)), time_text=time_text,
            coords=points.get(venue.lower()))
        if ev:
            events.append(_finish_structured_event(
                ev, identity_venue=identity_venue, location_address=location_address,
                detail_context=detail_context, description=description, tags=tags,
                allow=allow, free_allow=free_allow, price=price,
                admission_basis=resolved_admission_basis,
            ))
    _warn_unknown_source_categories(source, unknown_categories)
    if include_fallbacks and len(events) < 20:
        events = _merge_fallback_events(events, _fetch_rss_events(source))
        events = _merge_fallback_events(events, _fetch_free_calendar_events(source))
        events = _merge_fallback_events(events, _fetch_calendar_listing_events(source))
    return events


def _importable_tags(tags: set, price: str) -> tuple[set, set] | None:
    """Bonn topic policy: (allowed topics, free-activity topics) or None to skip."""
    allow = tags & _ALLOW
    free_allow = (tags & _FREE_ACTIVITY_ALLOW) if price else set()
    if (not allow and not free_allow) or (tags & _BLOCK):
        return None
    return allow, free_allow


def _finish_structured_event(
    ev: dict, *, identity_venue: str, location_address: str, detail_context: dict,
    description: str, tags: set, allow: set, free_allow: set, price: str,
    admission_basis: str,
) -> dict:
    # Detail-page location data is enrichment, not a new occurrence.
    # Lock even an originally empty listing venue so a newly discovered
    # Place does not move an already published event URL.
    ev["identity_venue"] = identity_venue
    ev["identity_venue_locked"] = True
    if source_address_wins(ev, location_address):
        ev["venue_address"] = location_address
    ev = _apply_detail_location(ev, detail_context)
    ev = _apply_detail_final_date(ev, detail_context)
    ev = _apply_detail_source_link(ev, detail_context)
    # Match shared detail enrichment: bounded search copy, complete detail document.
    ev["description"] = common.concise_description(description, max_chars=8000)
    ev["description_html"] = detail_context.get("description_html") or richtext.from_plain_text(description)
    ev = _apply_source_category_mapping(ev, tags)
    if free_allow and not allow:
        ev = _apply_free_category_override(ev, tags)
    if price:
        ev["price"] = price
        if admission_basis:
            ev["admission_basis"] = admission_basis
        if free_allow:
            ev["score"] = max(ev.get("score", 0), _FREE_EVENT_SCORE_FLOOR)
    return ev


_HTML_URL = "https://www.bonn.de/bonn-erleben/ausgehen-und-erleben/veranstaltungskalender.php"
_SPORTS_URL = "https://www.bonn.de/bonn-erleben/aktiv-und-unterwegs/sportveranstaltungen.php"
_RSS_URL = (_HTML_URL + "?sp%3Aout=rss&sp%3Acmp=search-1-0-searchResult&action=submit")
BEUEL_NIKOLAUSMARKT_URL = (
    "https://www.bonn.de/veranstaltungskalender/veranstaltungen/"
    "hauptkalender/maerkte/nikolausmarkt-in-beuel"
)
_BAD_GODESBERG_NIKOLAUSMARKT_URL = (
    "https://www.bonn.de/veranstaltungskalender/veranstaltungen/"
    "hauptkalender/extern/Nikolausmarkt-Bad-Godesberg"
)
_BALLONFESTIVAL_2027_URL = (
    "https://www.bonn.de/veranstaltungskalender/veranstaltungen/"
    "hauptkalender/extern/18.Ballonfestival-Bonn-2027-"
)
# Annual press release. The slug embeds the year; we build it dynamically so the
# source keeps working in future years with no code change (no dates hardcoded).
_PRESS_MONTH_PATHS = (
    "dezember", "november", "januar", "oktober", "september", "august",
    "juli", "juni", "mai", "april", "maerz", "februar",
)



def _press_urls(year: int) -> tuple[str, ...]:
    slug = f"abwechslungsreiches-veranstaltungsjahr-{year}-in-bonn.php"
    return tuple(
        f"https://www.bonn.de/pressemitteilungen/{month}/{slug}"
        for month in _PRESS_MONTH_PATHS
    )


def _calendar_search_url(page: int = 1, *, free_only: bool = True) -> str:
    params = [
        ("sp:dateFrom[]", common.runtime_window().start.strftime("%Y-%m-%d")),
        ("sp:dateTo[]", common.runtime_window().end.strftime("%Y-%m-%d")),
        ("action", "submit"),
    ]
    if free_only:
        params[0:0] = [
            ("sp:categories[1530][]", "326135"),  # Zielgruppe → Kostenlos
            ("sp:categories[1530][]", "__last__"),
        ]
    if page > 1:
        params.append(("sp:page[search-1.form][0]", str(page)))
    return _HTML_URL + "?" + common.urllib.parse.urlencode(params)




def _pagination_max(html: str) -> int:
    return rc.pagination_max(html)


def _split_tags(value: str) -> set:
    return {part.strip() for part in re.split(r"\s*(?:,|\|)\s*", value or "") if part.strip()}


def _is_sparse_listing_description(description: str, title: str) -> bool:
    normalized = re.sub(r"[^\wäöüß]+", " ", description or "", flags=re.I).strip().lower()
    normalized_title = re.sub(r"[^\wäöüß]+", " ", title or "", flags=re.I).strip().lower()
    normalized_display_title = re.sub(
        r"[^\wäöüß]+", " ", _clean_free_title_prefix(title), flags=re.I
    ).strip().lower()
    if not normalized or normalized in {normalized_title, normalized_display_title}:
        return True
    return bool(re.fullmatch(
        r"(?:zur )?anmeldung(?: erforderlich| erbeten)?|weitere informationen|mehr erfahren",
        normalized,
    ))


def _schedule_exceptions(description: str) -> dict[str, list[str]]:
    """Only dated show notices under the source's explicit exception label."""
    label = re.search(r"\bAbweichende Termine\s*:\s*(.*)", description, re.I | re.S)
    if not label:
        return {}
    result: dict[str, list[str]] = {}
    for match in re.finditer(
        r"\b(\d{2}\.\d{2}\.\d{4})[^:\n]*:\s*(.*?)(?=\b\d{2}\.\d{2}\.\d{4}\b|$)",
        label.group(1), re.S,
    ):
        try:
            day = datetime.strptime(match.group(1), "%d.%m.%Y").date().isoformat()
        except ValueError:
            continue
        note = re.sub(r"\s+", " ", match.group(2)).strip(" :;•")
        if re.fullmatch(r"Keine Shows?", note, re.I):
            result[day] = []
        elif clocks := re.fullmatch(
            r"(?:Nur eine Show um|Showbeginn)\s+((?:[01]?\d|2[0-3]):[0-5]\d"
            r"(?:\s+und\s+(?:[01]?\d|2[0-3]):[0-5]\d)*)\s+Uhr", note, re.I,
        ):
            result[day] = [datetime.strptime(value, "%H:%M").strftime("%H:%M")
                           for value in re.split(r"\s+und\s+", clocks.group(1), flags=re.I)]
    return result


def _apply_schedule_exceptions(events: list[dict], contexts: dict[str, dict]) -> list[dict]:
    adjusted = []
    rewritten: set[tuple] = set()
    for event in events:
        context = contexts.get(str(event.get("link") or ""), {})
        exceptions = context.get("schedule_exceptions") or _schedule_exceptions(str(event.get("description") or ""))
        day = str(event.get("start_date") or event.get("date") or "")
        if day not in exceptions or event.get("status", "scheduled") != "scheduled":
            adjusted.append(event)
        elif not exceptions[day]:
            adjusted.append({**event, "status": "cancelled"})
        else:
            # The notice supplies starts, not the old performance's duration.
            for clock in exceptions[day]:
                key = (event.get("link"), event.get("title"), day, clock)
                if key in rewritten:
                    continue
                rewritten.add(key)
                start = datetime.fromisoformat(f"{day}T{clock}").replace(tzinfo=common.LOCAL_TIMEZONE)
                adjusted.append({
                    **event, "time": clock, "start_at": start.isoformat(timespec="minutes"),
                    "end_at": "", "end_date": day, "all_day": False, "ongoing": False,
                })
    return adjusted


def _enrich_listing_details(events: list[dict]) -> list[dict]:
    """Read each needed detail URL, bounded by request and source deadlines."""
    # Venue facts live on detail pages. A fixed 45s batch cap made coverage
    # depend on calendar size and response speed. The HTTP layer still enforces
    # the source deadline; retain an optional explicit operator budget.
    configured_budget = os.environ.get("NRW_EVENTS_DETAIL_BATCH_TIMEOUT_SECONDS")
    deadline = (
        time.monotonic() + max(float(configured_budget), 0.0)
        if configured_budget is not None else float("inf")
    )
    enriched = [dict(event) for event in events]
    ordered = sorted(
        range(len(enriched)),
        key=lambda index: not (
            enriched[index].get("description_source") == "generated"
            or _is_sparse_listing_description(
                str(enriched[index].get("description") or ""),
                str(enriched[index].get("title") or ""),
            )
        ),
    )
    contexts: dict[str, dict] = {}
    failed_links: set[str] = set()
    for index in ordered:
        event = enriched[index]
        weak_description = (
            event.get("description_source") == "generated"
            or _is_sparse_listing_description(
                str(event.get("description") or ""), str(event.get("title") or ""),
            )
        )
        needs_detail = (
            weak_description
            or not event.get("venue")
            or not event.get("venue_address")
            or event.get("category_key") == "other"
            # Complete listing rows can still contradict dated show exceptions.
            or event.get("category_key") == "stage"
        )
        link = str(event.get("link") or "").strip()
        if not needs_detail or not link or not common.event_in_window(event):
            continue
        remaining = deadline - time.monotonic()
        if link not in contexts and link not in failed_links:
            if remaining < 3.0:
                continue
            request_timeout = 15.0 if remaining >= 30.0 else max(1.0, remaining / 3.0)
            context = _fetch_detail_context(link, timeout=request_timeout)
            if context:
                contexts[link] = context
            else:
                failed_links.add(link)
        context = contexts.get(link, {})
        if not context:
            continue
        # Only a completed read suppresses the shared enrichment pass.
        # Skipped or failed requests must remain eligible for recovery.
        event["_detail_page_enriched"] = True
        if weak_description and context.get("description"):
            event["description"] = common.concise_description(context["description"], max_chars=8000)
            event["description_html"] = context.get("description_html") or richtext.from_plain_text(context["description"])
            event["description_source"] = "scraped"
        if weak_description and context.get("description_html"):
            event["description_html"] = context["description_html"]
        if not event.get("venue") and context.get("venue"):
            event["venue"] = context["venue"]
        event["city"] = common.refine_city_from_text(
            str(context.get("city") or event.get("city") or "Bonn"),
            " ".join(str(event.get(field) or "") for field in ("title", "venue", "description")),
        )
        event = _apply_detail_time(event, context)
        event = _apply_detail_location(event, context)
        event = _apply_detail_final_date(event, context)
        event = _apply_detail_source_link(event, context)
        price, admission_basis = _event_admission(
            str(event.get("price") or ""), str(event.get("venue") or ""), context,
        )
        if price:
            event["price"] = price
            if admission_basis:
                event["admission_basis"] = admission_basis
        enriched[index] = event
    return _apply_schedule_exceptions(enriched, contexts)


def _listing_events_from_html(
    html: str, source: str, *, free_only: bool = False, fetch_details: bool = True,
) -> list:
    events, seen = [], set()
    unknown_categories = set()
    for body in rc.class_tag_blocks(html, "article", "SP-Teaser"):
        href = rc.attribute_from_class_tag(body, "a", "SP-Teaser__inner", "href")
        title_m = re.search(r'<h1[^>]+class="[^"]*SP-Teaser__headline[^"]*"[^>]*>(.*?)</h1>', body, re.S | re.I)
        cat_m = re.search(r'<span[^>]+class="[^"]*SP-Kicker__text[^"]*"[^>]*>(.*?)</span>', body, re.S | re.I)
        if not (href and title_m):
            continue
        href = _clean_event_href(href)
        if "/veranstaltungskalender/veranstaltungen/" not in href:
            continue

        raw_title = common.clean_html(title_m.group(1))
        title = _clean_free_title_prefix(raw_title)
        category = common.clean_html(cat_m.group(1) if cat_m else "")
        tags = _split_tags(category)
        allow = tags & _ALLOW
        free_allow = tags & _FREE_ACTIVITY_ALLOW
        unknown = _unknown_source_categories(tags)
        unknown_categories.update(unknown)
        if (not allow and not free_allow) or (tags & _BLOCK):
            continue

        link = common.urllib.parse.urljoin("https://www.bonn.de", href)
        abstract_m = re.search(r'<div[^>]+class="[^"]*SP-Teaser__abstract[^"]*"[^>]*>(.*?)</div>', body, re.S | re.I)
        listing_description = common.clean_html(abstract_m.group(1) if abstract_m else "")
        date_matches = re.findall(
            r'<span>\s*<span[^>]+class="[^"]*SP-Scheduling__date[^"]*"[^>]*>\s*(\d{2}\.\d{2}\.\d{4})\s*</span>'
            r'(?:\s*<span[^>]+class="[^"]*SP-Scheduling__time[^"]*"[^>]*>\s*([^<]*?)\s*</span>)?\s*</span>',
            body,
            re.S | re.I,
        )
        has_in_window_occurrence = any(
            common.window_contains(common.parse_date(date_text))
            for date_text, _ in date_matches
        )
        description = listing_description
        classification_description = listing_description
        venue, city = "", "Bonn"
        detail_context = {}
        if has_in_window_occurrence and fetch_details:
            detail_context = _fetch_detail_context(link)
            venue = detail_context.get("venue", "")
            city = detail_context.get("city", "") or city
            if _is_sparse_listing_description(listing_description, raw_title):
                description = detail_context.get("description", "") or raw_title
                # Rich article copy is display enrichment. Keep the official teaser
                # title/categories as the ranking input so words in a long detail
                # page cannot make a valid listed event disappear below the score
                # floor (for example Nachtwache or Das Stadtspiel).
                classification_description = raw_title
        city = common.refine_city_from_text(
            city, " ".join((title, venue, listing_description, description))
        )
        for date_text, time_raw in date_matches:
            start = common.parse_date(date_text)
            if not start:
                continue
            time_text = common.clean_html(time_raw)
            time_match = re.search(r"(\d{1,2}):(\d{2})", time_text)
            if time_match and (int(time_match.group(1)), int(time_match.group(2))) != (0, 0):
                start = start.replace(hour=int(time_match.group(1)), minute=int(time_match.group(2)))
                time_text = f"{int(time_match.group(1)):02d}:{time_match.group(2)}"
            else:
                time_text = ""

            key = (title.lower(), start.strftime("%Y-%m-%d"), link, time_text)
            if key in seen:
                continue
            seen.add(key)
            ev = common.make_event(
                title, start, start, venue, city, classification_description, link,
                source, ", ".join(sorted(tags | ({"Kostenlos"} if free_only else set()))), trust=0.86, time_text=time_text,
            )
            if ev:
                ev["identity_venue"] = ""
                ev["identity_venue_locked"] = True
                ev = _apply_detail_time(ev, detail_context)
                ev = _apply_detail_location(ev, detail_context)
                ev = _apply_detail_final_date(ev, detail_context)
                ev = _apply_detail_source_link(ev, detail_context)
                ev = _apply_source_category_mapping(ev, tags)
                if description != classification_description:
                    ev["description"] = common.concise_description(description, max_chars=8000)
                    ev["description_source"] = "scraped"
                ev["description_html"] = detail_context.get("description_html") or richtext.from_plain_text(description)
                fallback_price = common.infer_free_admission_price(
                    raw_title, description,
                    "kostenlos" if free_only or "Kostenlos" in tags else "",
                )
                price, resolved_admission_basis = _event_admission(
                    fallback_price, venue, detail_context,
                )
                if price:
                    ev["price"] = price
                    if resolved_admission_basis:
                        ev["admission_basis"] = resolved_admission_basis
                if free_allow and not allow:
                    ev = _apply_free_category_override(ev, tags)
                    if price:
                        ev["score"] = max(ev.get("score", 0), _FREE_EVENT_SCORE_FLOOR)
                events.append(ev)
    _warn_unknown_source_categories(source, unknown_categories)
    return events


def _free_listing_events_from_html(html: str, source: str) -> list:
    return _listing_events_from_html(html, source, free_only=True)


def _calendar_listing_events_from_html(html: str, source: str) -> list:
    return _listing_events_from_html(html, source, free_only=False)


def _fetch_calendar_listing_events(
    source: str = "Bonn.de Events", *, enrich_details: bool = True,
) -> list:
    """Crawl Bonn's server-rendered calendar result pages.

    Bonn's structured JSON and RSS feeds sometimes omit valid municipal events
    even while the normal calendar search lists them. Crawling the dated listing
    recovers those non-``extern`` entries (for example Musikschule concerts)
    without hard-coding individual event URLs.
    """
    try:
        first = common.fetch_url(_calendar_search_url(free_only=False), timeout=25)
    except Exception as e:
        common.log_source_error(f"{source} calendar listing fallback", e)
        return []

    events = _listing_events_from_html(first, source, fetch_details=False)
    max_page = min(_pagination_max(first), int(os.environ.get("NRW_EVENTS_BONN_CALENDAR_MAX_PAGES", "30")))
    for page in range(2, max_page + 1):
        try:
            events = _merge_fallback_events(
                events,
                _listing_events_from_html(
                    common.fetch_url(_calendar_search_url(page, free_only=False), timeout=25),
                    source,
                    fetch_details=False,
                ),
            )
        except Exception as e:  # noqa: PERF203 - pagination failures are isolated per page
            common.log_source_error(f"{source} calendar listing fallback page {page}", e)
            continue
    return _enrich_listing_details(events) if enrich_details else events


def _fetch_free_calendar_events(
    source: str = "Bonn.de Events", *, enrich_details: bool = True,
) -> list:
    """Fallback: crawl Bonn's free-category listing when the JSON feed is broken.

    The public JSON endpoint occasionally truncates before current-day entries.
    The server-rendered calendar still exposes the "Kostenlos" category via
    paginated SP-Teaser cards, which is enough to recover free-entry events.
    """
    try:
        first = common.fetch_url(_calendar_search_url(free_only=True), timeout=25)
    except Exception as e:
        common.log_source_error(f"{source} free calendar fallback", e)
        return []

    events = _listing_events_from_html(first, source, free_only=True, fetch_details=False)
    max_page = min(_pagination_max(first), 20)
    for page in range(2, max_page + 1):
        try:
            events = _merge_fallback_events(
                events,
                _listing_events_from_html(
                    common.fetch_url(_calendar_search_url(page, free_only=True), timeout=25),
                    source,
                    free_only=True,
                    fetch_details=False,
                ),
            )
        except Exception as e:  # noqa: PERF203 - pagination failures are isolated per page
            common.log_source_error(f"{source} free calendar fallback page {page}", e)
            continue
    return _enrich_listing_details(events) if enrich_details else events












def _fetch_rss_events(
    source: str = "Bonn.de RSS", *, enrich_details: bool = True,
) -> list:
    try:
        root = ET.fromstring(common.fetch_url(
            _RSS_URL,
            accept="application/rss+xml,application/xml;q=0.9,*/*;q=0.8",
            sec_fetch_mode="no-cors",
            sec_fetch_dest="empty",
        ))
        events = []
        for item in root.findall(".//item"):
            title = (item.findtext("title") or "").strip()
            if not title:
                continue
            pub_date = (item.findtext("pubDate") or "").strip()
            desc = (item.findtext("description") or "").strip()
            link = (item.findtext("link") or "").strip()
            desc_text = unescape(re.sub(r"<[^>]+>", "", desc)) if desc else ""
            event_date = common.parse_date(pub_date)
            ev = common.make_event(
                unescape(title),
                event_date,
                event_date,
                "",
                "Bonn",
                desc_text,
                link,
                source,
                "official calendar rss bonn",
                trust=0.76,
            )
            if (
                enrich_details
                and ev
                and common.window_contains(event_date)
                and ev.get("category_key") == "other"
            ):
                detail_context = _fetch_detail_context(link)
                detail_description = detail_context.get("description") or ""
                if detail_description:
                    enriched = common.make_event(
                        unescape(title),
                        event_date,
                        event_date,
                        detail_context.get("venue", ""),
                        detail_context.get("city") or "Bonn",
                        detail_description,
                        link,
                        source,
                        "official calendar rss bonn",
                        trust=0.76,
                    )
                    if enriched:
                        enriched["description"] = common.concise_description(
                            detail_description, max_chars=8000
                        )
                        enriched["description_html"] = detail_context.get("description_html") or richtext.from_plain_text(detail_description)
                        ev = enriched
            if ev:
                price = common.infer_free_admission_price(title, desc)
                if price:
                    ev["price"] = price
                events.append(ev)
        return events
    except Exception as e:
        common.log_source_error(source, e)
        return []


def _canonical_link(link: str) -> str:
    return link.split("#", 1)[0].split("?", 1)[0].strip().replace("http://", "https://", 1)


_CIRCUS_URL = (
    "https://www.bonn.de/veranstaltungskalender/veranstaltungen/hauptkalender/"
    "extern/Bonner-Wehnachtscircus"
)
_CIRCUS_SCHEDULE_SOURCE = "https://www.bonner-weihnachtscircus.de/spielplan"
# Exact 19th edition; the city feeds repeat 14:00 and 18:00 with the same
# 21:20 end even on dates with a different number of official performances.
_CIRCUS_2026_STARTS = {
    "2026-12-17": "19",
    "2026-12-18": "15 19",
    "2026-12-19": "11 15 19",
    "2026-12-20": "13 17",
    "2026-12-21": "15 19",
    "2026-12-22": "15 19",
    "2026-12-23": "14 18",
    "2026-12-24": "13",
    "2026-12-25": "14 18",
    "2026-12-26": "14 18",
    "2026-12-27": "11 15 19",
    "2026-12-28": "11 15 19",
    "2026-12-29": "14 18",
    "2026-12-30": "14 18",
    "2026-12-31": "15 20",
    "2027-01-01": "15 19",
    "2027-01-02": "15 19",
    "2027-01-03": "11 15",
}


def _correct_circus_2026_occurrences(events: list[dict]) -> list[dict]:
    """Use the reviewed organizer schedule for this city record and edition only."""
    def city_circus(event: dict) -> bool:
        return any(
            _canonical_link(url).rstrip("/").removesuffix(".php") == _CIRCUS_URL
            for url in [event.get("link") or "", *(event.get("source_links") or [])]
        )

    window = common.runtime_window()
    start, end = window.start.date().isoformat(), window.end.date().isoformat()
    dates = [day for day in _CIRCUS_2026_STARTS if start <= day <= end]
    if not dates:
        return events
    edition = [
        (i, event) for i, event in enumerate(events)
        if (event.get("start_date") or event.get("date") or "") in _CIRCUS_2026_STARTS
        and city_circus(event)
    ]
    # No resurrection when the city record is absent or has a status change.
    if not edition or any(event.get("status") in {"cancelled", "postponed"} for _, event in edition):
        return events
    templates = {}
    for _, event in edition:
        day = event.get("start_date") or event["date"]
        if day not in templates or (event.get("venue_address") and not templates[day].get("venue_address")):
            templates[day] = event
    fallback = max(templates.values(), key=lambda event: bool(event.get("venue_address")))
    replaced = {i for i, _ in edition}
    result = [event for i, event in enumerate(events) if i not in replaced]
    for day in dates:
        for hour in _CIRCUS_2026_STARTS[day].split():
            # The venue's FAQ puts the gala's show end around 22:50. The
            # fireworks and foyer programme are separate from the show.
            end_clock = "22:50" if (day, hour) == ("2026-12-31", "20") else f"{int(hour) + 2:02d}:20"
            clock = f"{hour}:00"
            event = templates.get(day, fallback)
            corrected = {
                **event, "date": day, "start_date": day, "end_date": day,
                "start_at": f"{day}T{clock}:00+01:00", "end_at": f"{day}T{end_clock}:00+01:00",
                "time": f"{clock}–{end_clock}", "all_day": False, "ongoing": False,
                "source_links": list(dict.fromkeys([
                    *(event.get("source_links") or []), event["link"], _CIRCUS_SCHEDULE_SOURCE,
                ])),
            }
            for key in ("event_id", "preserved_event_id", "previous_event_ids", "daily_schedule",
                        "identity_time", "identity_time_locked"):
                corrected.pop(key, None)
            result.append(corrected)
    return result


_ZUGEMUELLT_URL = (
    "https://www.bonn.de/veranstaltungskalender/veranstaltungen/hauptkalender/"
    "haus-der-natur/zugemuellt-oder-geht-s-auch-anders"
)
_ZUGEMUELLT_START = "2026-11-04"
_ZUGEMUELLT_LAST_BEFORE_CLOSURE = "2026-12-13"
_ZUGEMUELLT_REOPENS = "2027-01-06"
_ZUGEMUELLT_END = "2027-03-14"


def _is_zugemuellt_edition(event: dict) -> bool:
    link = _canonical_link(event.get("link") or "").rstrip("/").removesuffix(".php")
    day = event.get("start_date") or event.get("date") or ""
    return link == _ZUGEMUELLT_URL and _ZUGEMUELLT_START <= day <= _ZUGEMUELLT_END


def _replaced_calendar_occurrence(event: dict) -> bool:
    # bonn.de dropped ".php" from its routes on 2026-12-02; old links still redirect.
    link = _canonical_link(event.get("link") or "").removesuffix(".php")
    day = event.get("start_date") or event.get("date") or ""
    # City's 2026 market listing repeats through December 30. The organizer
    # supplies distinct Nikolausmarkt and Nachlese dates.
    if link == _BAD_GODESBERG_NIKOLAUSMARKT_URL:
        return day.startswith("2026-")
    if link == "https://www.bonn.de/veranstaltungskalender/veranstaltungen/hauptkalender/maerkte/dreikoenigsmarkt":
        # The market adapter owns the reviewed daily schedule for this edition.
        return "2026-12-27" <= day <= "2027-01-06" and event.get("status") not in {"cancelled", "postponed"}
    if _is_zugemuellt_edition(event):
        return event.get("status") not in {"cancelled", "postponed"}
    # The balloon organizer publishes one edition; Citykey emits three days.
    return link == _BALLONFESTIVAL_2027_URL and day.startswith("2027-")


def _rss_window_url(page: int) -> str:
    window = common.runtime_window()
    params = [
        ("sp:out", "rss"),
        ("sp:cmp", "search-1-0-searchResult"),
        ("sp:dateFrom[]", window.start.strftime("%Y-%m-%d")),
        ("sp:dateTo[]", window.end.strftime("%Y-%m-%d")),
        ("action", "submit"),
    ]
    if page > 1:
        params.append(("sp:page[search-1.form][0]", str(page)))
    return _HTML_URL + "?" + common.urllib.parse.urlencode(params)


def _rss_window_records(source: str) -> list[dict]:
    """Every calendar record with an occurrence in the window, once, at its next date."""
    records: dict[str, dict] = {}
    max_pages = int(os.environ.get("NRW_EVENTS_BONN_RSS_MAX_PAGES", "100"))
    for page in range(1, max_pages + 1):
        try:
            root = ET.fromstring(common.fetch_url(
                _rss_window_url(page),
                accept="application/rss+xml,application/xml;q=0.9,*/*;q=0.8",
                sec_fetch_mode="no-cors",
                sec_fetch_dest="empty",
            ))
        except Exception as e:  # keep the pages read so far
            common.log_source_error(f"{source} RSS window page {page}", e)
            break
        items = root.findall(".//item")
        if not items:
            break
        for item in items:
            link = (item.findtext("link") or "").strip()
            title = unescape((item.findtext("title") or "").strip())
            try:
                next_at = parsedate_to_datetime((item.findtext("pubDate") or "").strip())
            except (TypeError, ValueError):
                continue
            if next_at.tzinfo is not None:
                next_at = next_at.astimezone(common.LOCAL_TIMEZONE).replace(tzinfo=None)
            if link and title:
                records.setdefault(_canonical_link(link), {
                    "title": title,
                    "link": _canonical_link(link),
                    "description": common.clean_html(item.findtext("description") or ""),
                    "next_at": next_at,
                })
    else:
        common.log_source_error(source, RuntimeError(
            f"RSS window stopped at the {max_pages}-page cap; later records are missing",
        ), error_type="CoverageTruncated")
    return list(records.values())


def _ical_categories(link: str) -> set[str]:
    """Topic labels of one record; the RSS search omits them, its iCal export has them."""
    text = common.fetch_detail_url(
        link + "?sp%3Aout=iCal",
        cache_namespace="bonn-ical",
        cache_failures=True,
        timeout=15,
        retry_attempts=1,
        accept="text/calendar,*/*;q=0.8",
    )
    unfolded = re.sub(r"\r?\n[ \t]", "", text or "")
    return {
        part.replace("\\,", ",").strip()
        for line in re.findall(r"^CATEGORIES[^:\n]*:(.*)$", unfolded, re.M)
        for part in re.split(r"(?<!\\),", line.strip())
        if part.strip()
    }


def _fetch_beuel_nikolausmarkt(source: str) -> dict | None:
    window = common.runtime_window()
    if not window.includes_any_month(11, 12):
        return None
    # The city removes the page between editions (404 since 2026-12-02).
    context = _fetch_detail_context(BEUEL_NIKOLAUSMARKT_URL, optional=True)
    schedules = context.get("schedules") or []
    if not schedules:
        return None
    # Parse the whole edition even when the snapshot starts partway through it.
    occurrences = _schedule_occurrences(
        schedules, window.start.date() - timedelta(days=7), window.end.date() + timedelta(days=7),
    )
    if not occurrences or not common.window_contains(
        datetime.combine(occurrences[0][0], datetime.min.time()),
        datetime.combine(occurrences[-1][0], datetime.min.time()),
    ):
        return None
    if len({day for day, _, _ in occurrences}) != len(occurrences) or any(
        not start or not end or start >= end for _, start, end in occurrences
    ):
        return None
    slots = [
        {
            "date": day.isoformat(),
            "start_at": datetime.fromisoformat(f"{day}T{start}").replace(tzinfo=common.LOCAL_TIMEZONE).isoformat(),
            "end_at": datetime.fromisoformat(f"{day}T{end}").replace(tzinfo=common.LOCAL_TIMEZONE).isoformat(),
        }
        for day, start, end in occurrences
    ]
    first = common.parse_iso_date(slots[0]["start_at"])
    last = common.parse_iso_date(slots[-1]["end_at"])
    event = common.make_event(
        "Nikolausmarkt Beuel", first, last, "Josefplatz", "Bonn-Beuel",
        context.get("description") or "", BEUEL_NIKOLAUSMARKT_URL, source,
        "Weihnachtsmarkt", source_id="bonn-de-events", link_kind="detail",
        default_category_key="market", category_locked=True,
    )
    if event:
        event.update(
            daily_schedule=slots,
            venue_address=context.get("venue_address") or "",
            organizer="Bezirksverwaltungsstelle Beuel",
        )
        if slots[0]["date"] == "2026-11-27":
            event["preserved_event_id"] = "nikolausmarkt-beuel-cd57aa7bea"
            event["previous_event_ids"] = [
                "nikolausmarkt-in-beuel-799c60fc7c",
                "beueler-nikolausmarkt-2026-5cacb3af0b",
            ]
    return event


def _zugemuellt_exhibition(source: str) -> dict | None:
    # The city's press release states a full closure from 14 December through
    # 5 January. The venue confirms winter opening hours Wednesday to Sunday.
    press = "https://www.bonn.de/pressemitteilungen/oktober-2026/zugemuellt-ausstellung-im-haus-der-natur.php"
    hours = "https://haus-der-natur.bonn.de/service/oeffnungszeiten-und-preise"
    window = common.runtime_window()
    schedules = [{
        "startDate": first, "endDate": last, "repeatFrequency": "P1W",
        "byDay": ["Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
        "startTime": "10:00", "endTime": "17:00",
    } for first, last in [
        (_ZUGEMUELLT_START, _ZUGEMUELLT_LAST_BEFORE_CLOSURE),
        (_ZUGEMUELLT_REOPENS, _ZUGEMUELLT_END),
    ]]
    occurrences = _schedule_occurrences(schedules, window.start.date(), window.end.date())
    if not occurrences:
        return None
    # Between the range boundary and the first or last clock slot, the website
    # treats the weekly hours as authoritative. Keep the closure outside that
    # range when slots are available on only one side of the break.
    first = _ZUGEMUELLT_START if occurrences[0][0].isoformat() < _ZUGEMUELLT_REOPENS else _ZUGEMUELLT_REOPENS
    last = _ZUGEMUELLT_END if occurrences[-1][0].isoformat() >= _ZUGEMUELLT_REOPENS else _ZUGEMUELLT_LAST_BEFORE_CLOSURE
    event = common.make_event(
        "Zugemüllt – Oder geht´s auch anders?",
        datetime.fromisoformat(first), datetime.fromisoformat(last),
        "Haus der Natur", "Bonn",
        "Mitmachstationen zeigen, wie Müll den Waldbewohnern schadet und wie sich beim nächsten "
        "Waldausflug Abfall vermeiden lässt. Die Ausstellung läuft bis zum 14. März 2027. Der Eintritt ist frei.",
        _ZUGEMUELLT_URL, source, "Ausstellung", source_id="bonn-de-events",
        link_kind="detail", default_category_key="exhibition", category_locked=True,
        all_day=False,
        time_note="Vom 14. Dezember 2026 bis einschließlich 5. Januar 2027 geschlossen. "
        "Im Winter mittwochs bis sonntags und an Feiertagen von 10 bis 17 Uhr geöffnet.",
    )
    if event is None:
        return None
    event.update(
        daily_schedule=[{
            "date": day.isoformat(),
            "start_at": datetime.fromisoformat(f"{day}T{start}").replace(tzinfo=common.LOCAL_TIMEZONE).isoformat(),
            "end_at": datetime.fromisoformat(f"{day}T{end}").replace(tzinfo=common.LOCAL_TIMEZONE).isoformat(),
        } for day, start, end in occurrences],
        time="", start_at="", end_at="",
        details={"open_weekdays": [2, 3, 4, 5, 6]},
        venue_address="An der Waldau 48, 53127 Bonn",
        organizer="Haus der Natur", price="kostenlos", admission_basis="explicit",
        source_links=[_ZUGEMUELLT_URL, press, hours],
        preserved_event_id="zugemuellt-oder-geht-s-auch-anders-95d1f55b95",
    )
    return event


# Source time kept for listing enrichment once the RSS window stops reading.
_RSS_SOURCE_RESERVE_SECONDS = 90.0


def _rss_detail_deadline() -> float:
    """``time.perf_counter()`` deadline for RSS-window record reads.

    Since the citykey JSON disappeared (2026-12-02) this window carries every
    record; a fixed 240s budget silently dropped later dates. Read until the
    source deadline minus a reserve; an operator budget may still cap it.
    """
    configured = os.environ.get("NRW_EVENTS_BONN_RSS_DETAIL_BUDGET_SECONDS")
    deadline = time.perf_counter() + float(configured) if configured else float("inf")
    source_deadline = getattr(run_state._SOURCE_CONTEXT, "deadline", None)
    if source_deadline is not None:
        deadline = min(deadline, source_deadline - _RSS_SOURCE_RESERVE_SECONDS)
    return deadline


def _fetch_rss_window_events(source: str, known_links: set[str]) -> list:
    """Records missing from the citykey JSON, with occurrences from their detail page.

    Each record costs one iCal (topics) and one detail request (schedule,
    venue, copy), both in the persistent detail cache. A cold cache that does
    not fit the source deadline is reported and continues on later runs.
    """
    window = common.runtime_window()
    first_day, last_day = window.start.date(), window.end.date()
    deadline = _rss_detail_deadline()
    records = sorted(
        (record for record in _rss_window_records(source) if record["link"] not in known_links),
        key=lambda record: (record["next_at"], record["link"]),
    )
    points = _venue_points()
    events: list = []
    unknown_categories: set[str] = set()
    for read, record in enumerate(records):
        if time.perf_counter() > deadline:
            common.log_source_error(source, TimeoutError(
                f"RSS window read {read} of {len(records)} records before the source deadline; "
                "the detail cache continues on the next run",
            ), error_type="CoverageTruncated")
            break
        title, link, teaser = record["title"], record["link"], record["description"]
        try:
            tags = _ical_categories(link)
        except Exception as e:  # one record must not stop the rest
            common.log_source_error(f"{source} iCal", e)
            continue
        unknown_categories.update(_unknown_source_categories(tags))
        price = common.infer_free_admission_price(title, teaser, "kostenlos" if "Kostenlos" in tags else "")
        policy = _importable_tags(tags, price)
        if not policy:
            continue
        allow, free_allow = policy
        context = _fetch_detail_context(link)
        if not context.get("venue"):
            continue  # without the Place an occurrence would change identity once it appears
        next_at = record["next_at"]
        occurrences = _schedule_occurrences(context.get("schedules") or [], first_day, last_day)
        if next_at.date() not in {day for day, _, _ in occurrences}:
            # Unsupported or stale (cached) schedule: keep only the listed date.
            listed = _clock(f"{next_at:%H:%M}")
            same_start = listed in ("", _clock(str(context.get("start_time") or "")))
            occurrences = [(
                next_at.date(),
                listed or _clock(str(context.get("start_time") or "")),
                _clock(str(context.get("end_time") or "")) if same_start else "",
            )] if first_day <= next_at.date() <= last_day else []
        venue = str(context.get("venue") or "")
        description = str(context.get("description") or "") or teaser
        city = common.refine_city_from_text(
            str(context.get("city") or "Bonn"), " ".join((title, venue, description)),
        )
        resolved_price, admission_basis = _event_admission(
            price or common.infer_free_admission_price(title, description), venue, context,
        )
        for day, start_clock, end_clock in occurrences:
            if day < next_at.date():
                continue  # the calendar no longer lists it
            start_dt = datetime.combine(day, datetime.strptime(start_clock or "00:00", "%H:%M").time())
            end_dt = datetime.combine(day, datetime.strptime(end_clock, "%H:%M").time()) if start_clock and end_clock else start_dt
            if end_dt < start_dt:
                end_dt += timedelta(days=1)
            ev = common.make_event(
                title, start_dt, end_dt, venue, city, teaser or title, link, source,
                ", ".join(sorted(allow or free_allow)),
                time_text=f"{start_clock}–{end_clock}" if start_clock and end_clock else start_clock,
                coords=points.get(venue.lower()),
            )
            if ev:
                events.append(_finish_structured_event(
                    ev, identity_venue=venue, location_address="", detail_context=context,
                    description=description, tags=tags, allow=allow, free_allow=free_allow,
                    price=resolved_price, admission_basis=admission_basis,
                ))
    _warn_unknown_source_categories(source, unknown_categories)
    return events


_MERGE_IDENTITY_FIELDS = {
    "event_id", "identity_venue", "identity_venue_locked", "title", "link",
    "date", "start_date", "source", "source_id", "source_role", "score",
    "distance_km", "category", "category_key", "category_label",
    "category_confidence", "category_reason",
}


def _has_fact(value: object) -> bool:
    return value not in (None, "", [], {})


def _merge_event_facts(primary: dict, fallback: dict) -> dict:
    """Fill listing gaps without letting a secondary record change identity."""
    merged = dict(primary)
    for field, value in fallback.items():
        if field in _MERGE_IDENTITY_FIELDS or not _has_fact(value):
            continue
        if not _has_fact(merged.get(field)):
            merged[field] = value

    for field in ("source_links", "previous_event_ids", "discovered_via"):
        merged[field] = list(dict.fromkeys(filter(None, (
            *(primary.get(field) or []),
            *(fallback.get(field) or []),
        ))))

    primary_time = str(primary.get("time") or "")
    fallback_time = str(fallback.get("time") or "")
    fallback_range = re.fullmatch(r"(\d{2}:\d{2})–(\d{2}:\d{2})", fallback_time)
    if fallback_range and primary_time in ("", fallback_range.group(1)):
        merged["time"] = fallback_time
        for field in ("end_date", "start_at", "end_at", "all_day", "ongoing"):
            if field in fallback:
                merged[field] = fallback[field]

    return merged


def _merge_fallback_events(primary: list, fallback: list) -> list:
    def clock(event: dict) -> str:
        return _clock(str(event.get("time") or "").split("–", 1)[0]) or _clock(
            str(event.get("start_at") or "").partition("T")[2][:5],
        )

    positions: dict[tuple, list[int]] = {}
    merged = list(primary)
    for index, event in enumerate(primary):
        key = (event.get("link") or "", event.get("title") or "", event.get("date") or "")
        positions.setdefault(key, []).append(index)
    for event in fallback:
        key = (event.get("link") or "", event.get("title") or "", event.get("date") or "")
        candidates = positions.get(key, [])
        start = clock(event)
        matches = [index for index in candidates if clock(merged[index]) == start]
        if not matches:
            # A missing clock may enrich one occurrence, never choose between two.
            matches = [index for index in candidates if not clock(merged[index])] if start else candidates
        if len(matches) == 1:
            index = matches[0]
            merged[index] = _merge_event_facts(merged[index], event)
        else:
            positions.setdefault(key, []).append(len(merged))
            merged.append(event)
    return merged


_DATED_RANGE_TITLE = re.compile(
    r"^\s*\d{1,2}\.\d{1,2}\.20\d{2}\s*[-–]\s*"
    r"\d{1,2}\.\d{1,2}\.20\d{2}\s+(.+?)"
    r"(?:\s*[-–]\s*täglich\s+ab\s+Mittagszeit)?\s*$",
    re.I,
)


def _drop_redundant_dated_title_variants(events: list) -> list:
    """Prefer Bonn's clean event record over its duplicate date-prefixed card."""
    clean_identities = {
        (
            event.get("title", "").strip().casefold(),
            event.get("city", "").strip().casefold(),
            event.get("start_date") or event.get("date", ""),
        )
        for event in events
        if not _DATED_RANGE_TITLE.match(event.get("title", ""))
    }
    kept = []
    for event in events:
        match = _DATED_RANGE_TITLE.match(event.get("title", ""))
        if match and (
            match.group(1).strip().casefold(),
            event.get("city", "").strip().casefold(),
            event.get("start_date") or event.get("date", ""),
        ) in clean_identities:
            continue
        kept.append(event)
    return kept


def fetch_press_festivals() -> list:
    """Parse the annual Bonn 'Veranstaltungsjahr' press release for district festivals.

    Each <li> looks like: "<name>, <venue...>, <date>, <date>, … <year>".
    We extract the name + every in-window date and emit one event per date. This
    surfaces Stadtteilfeste / Kirmes / markets that never reach the clean APIs —
    fully live, no event names or dates hardcoded in the script.
    """
    source = "Bonn district festivals"
    # Try this year; from October onward also try next year's edition (published early).
    years = [common.runtime_window().start.year]
    if common.runtime_window().start.month >= 10:
        years.append(common.runtime_window().start.year + 1)

    events = []
    occurrence_corrections = _active_reviewed_map(
        "bonn_press_occurrence_corrections"
    )
    primary_detail_urls = _active_reviewed_map("bonn_press_primary_urls")
    primary_event_overrides = _active_reviewed_map("bonn_press_overrides")
    withheld_occurrences = _active_reviewed_map("bonn_press_withheld_occurrences")
    blocked_titles = {
        title.casefold()
        for (title,), blocked in _active_reviewed_map("bonn_press_blocked_titles").items()
        if blocked
    }
    for year in years:
        # Next year's release is a look-ahead; until the city publishes it,
        # its 404s are expected and must not count as a source outage.
        look_ahead = year > common.runtime_window().start.year
        html = ""
        url = ""
        last_error = None
        for candidate_url in _press_urls(year):
            try:
                if look_ahead:
                    with http._optional_detail_request(candidate_url):
                        html = common.fetch_url(candidate_url, timeout=20)
                else:
                    html = common.fetch_url(candidate_url, timeout=20)
                url = candidate_url
                break
            except Exception as exc:
                last_error = exc
        if not html:
            common.log_source_error(
                source,
                RuntimeError(f"annual press release for {year} was not found: {last_error}"),
                source_id="bonn-district-festivals",
                **({"error_type": "OptionalDetailWarning"} if look_ahead else {}),
            )
            continue
        for li in re.findall(r"<li>(.*?)</li>", html, re.S):
            text = common.clean_html(li)
            if len(text) < 6:
                continue
            title = _press_event_title(text)
            if title.casefold() in blocked_titles:
                continue
            if title.casefold() == "bonn-fest":
                title = f"BonnFest {year}"
            if len(title) < 3:
                continue
            reviewed_ranges = []
            for original_start, original_end in _press_date_ranges(text, year):
                if withheld_occurrences.get((
                    title, original_start.strftime("%Y-%m-%d"),
                    original_end.strftime("%Y-%m-%d"),
                )):
                    continue
                correction_value = occurrence_corrections.get((
                    title,
                    original_start.strftime("%Y-%m-%d"),
                    original_end.strftime("%Y-%m-%d"),
                ))
                correction = None
                if correction_value:
                    if not isinstance(correction_value, dict):
                        raise ValueError("Bonn press occurrence correction must be an object")
                    correction = correction_value
                start = (
                    datetime.fromisoformat(correction["start_date"])
                    if correction else original_start
                )
                end = (
                    datetime.fromisoformat(correction["end_date"])
                    if correction else original_end
                )
                if common.window_contains(start, end):
                    reviewed_ranges.append((start, end, correction))
            if not reviewed_ranges:
                continue
            venue = _press_event_venue(text, title)
            city = common.guess_city_from_text(text) or "Bonn"
            for start, end, correction in reviewed_ranges:
                occurrence_key = (
                    title,
                    start.strftime("%Y-%m-%d"),
                    end.strftime("%Y-%m-%d"),
                )
                override = primary_event_overrides.get(occurrence_key) or {}
                if not isinstance(override, dict):
                    raise ValueError("Bonn press override must be an object")
                ev = common.make_event(
                    correction.get("title", title) if correction else title,
                    start, end,
                    correction.get("venue", venue) if correction else venue,
                    # A reviewed city must reach make_event so distance and location fields follow it.
                    correction["city"] if correction else override.get("city", city),
                    correction["description"] if correction else text[:240],
                    correction["link"] if correction else url,
                    correction.get("source", "Beuel.net") if correction else source,
                    "stadtteilfest market kirmes outdoor local", 1.0,
                    default_category_key="festival",
                )
                if ev:
                    if correction:
                        ev.update({
                            "city": correction["city"],
                            "link_kind": "detail",
                            "source_id": correction.get("source_id", "beuel-net"),
                            "discovered_via": ["bonn-district-festivals"],
                            "previous_event_ids": correction["previous_event_ids"],
                        })
                    primary_url = primary_detail_urls.get(occurrence_key)
                    if primary_url:
                        ev.update({
                            "link": primary_url,
                            "link_kind": "detail",
                            "source": "Bonn.de Events",
                            "source_id": "bonn-de-events",
                            "discovered_via": ["bonn-district-festivals"],
                        })
                    # Reviewed programme facts need not change source ownership.
                    # In particular an official PDF can enrich a press occurrence
                    # without pretending that it is a Bonn.de event detail.
                    ev.update(override)
                    events.append(ev)
    deduped = []
    seen = set()
    for event in events:
        key = (event.get("title"), event.get("start_date"), event.get("end_date"))
        if key not in seen:
            deduped.append(event)
            seen.add(key)
    return deduped
