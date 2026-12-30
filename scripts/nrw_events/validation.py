"""Canonical event validation at the boundary between sources and the pipeline."""

from __future__ import annotations

import math
import re
import urllib.parse
from copy import deepcopy
from dataclasses import MISSING
from datetime import datetime, time, timedelta
from typing import Any, TypedDict
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import ai_enrichment, category_taxonomy, common, event_details, event_types, page_chrome, performance, richtext
from .admission_amounts import admission_amount
from .location import city_from_address_postcode
from .models import (
    MAX_DISCOVERY_PROVENANCE_SOURCES,
    CanonicalEvent,
    RawEvent,
    normalize_source_id,
)
from .normalization import addresses_conflict, canonical_venue_id, resolve_venue
from .quality import evaluate_event_quality
from .scoring import distance_score
from .title_normalization import normalize_event_title, strip_status_markers
from .venue_quality import sanitize_venue_fields


class EventValidationError(ValueError):
    """A source record could not be safely published."""


_VISITOR_ADMISSION = re.compile(
    r"\b(?:besucher(?:eintritt|preis)|eintritt(?:spreis)?|ticket(?:preis)?)\b",
    re.IGNORECASE,
)
_EXPLICIT_FREE_VISITOR = re.compile(
    r"\b(?:(?:eintritt|teilnahme|besuch)\s+(?:ist\s+)?(?:frei|kostenlos|kostenfrei)|"
    r"(?:freier|kostenloser|kostenfreier)\s+(?:eintritt|besuch))\b",
    re.IGNORECASE,
)
_QUALIFIED_FREE_VISITOR = re.compile(
    r"\b(?:eintritt|teilnahme|besuch)\s+(?:ist\s+)?(?:frei|kostenlos|kostenfrei)\s+(?:nur\s+)?(?:für|mit|am)\b",
    re.IGNORECASE,
)

_EXHIBITOR_COPY = re.compile(
    r"\b(?:ausstell(?:ende|er|ern)|verkäufer(?:innen)?|verkaeufer(?:innen)?|"
    r"händler(?:innen)?|haendler(?:innen)?|stand(?:gebühr|gebuehr|fläche|flaeche|platz)|"
    r"selbst\s+verkaufen|aufbau|abbau|ticket[- ]?link)\b",
    re.IGNORECASE,
)
_RUNNING_METRE = re.compile(
    r"\b(?:pro\s+)?laufend(?:e|er|en|em)?\s+(?:front)?meter\b|\blfd\.?\s*m(?:eter)?\b",
    re.IGNORECASE,
)
_EXHIBITOR_FEE_AFTER = re.compile(
    r"(?:stand(?:gebühr|gebuehr|fläche|flaeche|platz)[^.]{0,70}?|"
    r"ausstell(?:ende|er|ern)[^.]{0,70}?)"
    r"(?P<amount>\d+(?:[,.]\d{1,2})?)\s*(?:€|eur\b|euro\b)",
    re.IGNORECASE,
)
_EXHIBITOR_FEE_BEFORE = re.compile(
    r"(?P<amount>\d+(?:[,.]\d{1,2})?)\s*(?:€|eur\b|euro\b)"
    r"[^.]{0,60}(?:laufend(?:e|er|en|em)?\s+(?:front)?meter|stand(?:fläche|flaeche|platz))",
    re.IGNORECASE,
)
_EXHIBITOR_FREE = re.compile(
    r"(?:stand(?:fläche|flaeche|platz)|ausstell(?:ende|er|ern)|verkäufer(?:innen)?|verkaeufer(?:innen)?)"
    r"[^.]{0,60}\b(?:kostenlos|kostenfrei|frei)\b",
    re.IGNORECASE,
)
_SETUP_TIME = re.compile(
    r"\baufbau(?:\s+beginnt)?\s+(?:ab|um)\s+(?P<hour>\d{1,2})(?::(?P<minute>\d{2}))?\s*uhr\b",
    re.IGNORECASE,
)
_REGISTRATION_NOT_REQUIRED = re.compile(
    r"\b(?:eine\s+)?anmeldung\s+ist\s+nicht\s+erforderlich\b|\bohne\s+anmeldung\b",
    re.IGNORECASE,
)
_REGISTRATION_REQUIRED = re.compile(
    r"\b(?:anmeldung|stand(?:platz|fläche|flaeche))\b[^.]{0,60}\b(?:erforderlich|buchen|reservieren)\b",
    re.IGNORECASE,
)

_CLOCK_RANGE = re.compile(r"^(\d{2}):(\d{2})–(\d{2}):(\d{2})$")
_GERMAN_WEEKDAYS = {
    "montag": 0, "dienstag": 1, "mittwoch": 2, "donnerstag": 3,
    "freitag": 4, "samstag": 5, "sonntag": 6,
}
_WEEKDAY = r"(?:montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonntag)s?"
_DAILY_HOURS = re.compile(
    # "montags, mittwochs und donnerstags", "dienstags bis sonntags", "Montag–Freitag"
    rf"(?P<days>{_WEEKDAY}(?:\s*(?:,|und|&|/|\+|bis|[-–])\s*{_WEEKDAY})*)"
    r"\s*[,:]?\s*(?:von\s*)?(?P<start>\d{1,2}(?:[:.]\d{2})?)\s*(?:uhr\s*)?"
    r"(?:[-–]|–|bis)\s*(?P<end>\d{1,2}(?:[:.]\d{2})?)\s*uhr",
    re.IGNORECASE,
)
_ABBREVIATED_DAY = r"\b(?:Mo|Di|Mi|Do|Fr|Sa|So)\b\.?"
_ABBREVIATED_DAY_NAMES = {
    "Mo": "Montag", "Di": "Dienstag", "Mi": "Mittwoch", "Do": "Donnerstag",
    "Fr": "Freitag", "Sa": "Samstag", "So": "Sonntag",
}
#: "Fr 14-19 Uhr; Sa/So 11-19 Uhr". Case-sensitive and only before hours: "so" is also a word.
_ABBREVIATED_DAYS = re.compile(
    rf"{_ABBREVIATED_DAY}(?:\s*(?:,|und|&|/|\+|bis|[-–])\s*{_ABBREVIATED_DAY})*"
    r"(?=\s*[,:]?\s*(?:von\s*)?\d{1,2}(?:[:.]\d{2})?\s*(?:[Uu]hr\s*)?(?:[-–]|bis)\s*\d{1,2}(?:[:.]\d{2})?\s*[Uu]hr)",
)
#: The shops' hours on a shopping Sunday, not the event's.
_SHOPPING_SUNDAY = re.compile(r"\bverkaufsoffene[mnrs]?\s+sonntags?\b[^.;\n]*", re.IGNORECASE)
#: A weekly day the hours must cover. Closing days ("montags geschlossen") and
#: dated days ("Vernissage am Freitag, 4. September") are no opening rule.
_UNCOVERED_WEEKDAY = re.compile(
    rf"\b{_WEEKDAY}\b(?![^.;\n]{{0,20}}\b(?:geschlossen|ruhetag))"
    r"(?!,?\s*(?:den\s+)?\d{1,2}\.\s*(?:[a-zäöü]|\d{1,2}\.))",
    re.IGNORECASE,
)
#: Weekday hours expand over the whole run but must fit the feed's slot limit.
_MAX_SCHEDULE_SLOTS = 31


def _publication_warning(
    event: dict[str, Any], rule_id: str, field: str, resolution: str, message: str,
) -> None:
    warnings = event.setdefault("quality_warnings", [])
    if not isinstance(warnings, list):
        raise EventValidationError("quality_warnings_type")
    warning = {
        "rule_id": rule_id,
        "field": field,
        "resolution": resolution,
        "message": message,
    }
    if warning not in warnings:
        warnings.append(warning)


def _iso_datetime(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _empty_exhibitor() -> dict[str, Any]:
    return {
        "fee": {
            "isFree": None,
            "amount": None,
            "currency": "EUR",
            "unit": "",
            "basis": "",
            "note": "",
        },
        "setupTime": "",
        "accessHours": "",
        "registration": {
            "required": None,
            "url": "",
            "contact": "",
            "note": "",
        },
    }


def _clean_exhibitor_text(value: object, limit: int = 300) -> str:
    text = common.clean_html(str(value or "")).strip()
    if len(text) > limit:
        raise EventValidationError("exhibitor_text_too_long")
    return text


def _canonical_exhibitor(event: dict[str, Any]) -> None:
    """Keep seller logistics separate from visitor admission and opening time."""
    raw = event.get("exhibitor") or {}
    if not isinstance(raw, dict):
        raise EventValidationError("exhibitor_type")
    raw_fee = raw.get("fee") or {}
    raw_registration = raw.get("registration") or {}
    if not isinstance(raw_fee, dict):
        raise EventValidationError("exhibitor_fee_type")
    if not isinstance(raw_registration, dict):
        raise EventValidationError("exhibitor_registration_type")

    exhibitor = _empty_exhibitor()
    fee = exhibitor["fee"]
    registration = exhibitor["registration"]
    text = common.clean_html(" ".join((event.get("description", ""), event.get("price", ""))))

    amount_value = raw_fee.get("amount")
    amount: float | None = None
    if amount_value is not None:
        try:
            amount = float(amount_value)
        except (TypeError, ValueError) as exc:
            raise EventValidationError("exhibitor_fee_amount_invalid") from exc
        if not math.isfinite(amount) or amount < 0:
            raise EventValidationError("exhibitor_fee_amount_invalid")
    fee_match = _EXHIBITOR_FEE_AFTER.search(text) or _EXHIBITOR_FEE_BEFORE.search(text)
    if amount is None and fee_match:
        amount = float(fee_match.group("amount").replace(",", "."))
    explicit_free = raw_fee.get("isFree")
    if explicit_free not in {None, True, False}:
        raise EventValidationError("exhibitor_fee_free_invalid")
    if explicit_free is None and _EXHIBITOR_FREE.search(text):
        explicit_free = True
        amount = 0.0
    if amount is not None and explicit_free is None:
        explicit_free = amount == 0
    unit = _clean_exhibitor_text(raw_fee.get("unit"), 32)
    if not unit and fee_match and _RUNNING_METRE.search(text):
        unit = "running_metre"
    if unit not in {"", "flat", "running_metre", "table", "day"}:
        raise EventValidationError("exhibitor_fee_unit_invalid")
    basis = _clean_exhibitor_text(raw_fee.get("basis"), 16)
    if not basis and (amount is not None or explicit_free is not None):
        basis = "structured"
    if basis not in {"", "structured", "editorial"}:
        raise EventValidationError("exhibitor_fee_basis_invalid")
    fee.update({
        "isFree": explicit_free,
        "amount": amount,
        "currency": "EUR",
        "unit": unit,
        "basis": basis,
        "note": _clean_exhibitor_text(raw_fee.get("note")) or (common.concise_description(fee_match.group(0), max_chars=160) if fee_match else ""),
    })

    setup_time = _clean_exhibitor_text(raw.get("setupTime"), 100)
    setup_match = _SETUP_TIME.search(text)
    if not setup_time and setup_match:
        setup_time = f"{int(setup_match.group('hour')):02d}:{setup_match.group('minute') or '00'}"
    exhibitor["setupTime"] = setup_time
    exhibitor["accessHours"] = _clean_exhibitor_text(raw.get("accessHours"), 100)

    required = raw_registration.get("required")
    if required not in {None, True, False}:
        raise EventValidationError("exhibitor_registration_required_invalid")
    # General registration language belongs to visitors unless the source also
    # supplies seller logistics. A category/title alone is not seller evidence.
    seller_context = bool(
        amount is not None or explicit_free is not None or setup_time
        or exhibitor["accessHours"]
        or re.search(r"\b(?:standplatz|standfläche|standflaeche|aussteller|ausstellende|verkäufer|verkaeufer)\b", text, re.IGNORECASE)
    )
    if required is None and seller_context and _REGISTRATION_NOT_REQUIRED.search(text):
        required = False
    elif required is None and seller_context and _REGISTRATION_REQUIRED.search(text):
        required = True
    url = str(raw_registration.get("url") or "").strip()
    if url:
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise EventValidationError("exhibitor_registration_url_invalid")
    registration.update({
        "required": required,
        "url": url,
        "contact": _clean_exhibitor_text(raw_registration.get("contact")),
        "note": _clean_exhibitor_text(raw_registration.get("note")),
    })
    event["exhibitor"] = exhibitor


def _visitor_description(value: str) -> str:
    """Remove operational seller sentences after their facts were structured."""
    paragraphs: list[str] = []
    for paragraph in re.split(r"\n\s*\n", value):
        sentences = re.split(r"(?<=[.!?])\s+", paragraph.strip())
        kept = [sentence for sentence in sentences if not _EXHIBITOR_COPY.search(sentence)]
        if kept:
            paragraphs.append(" ".join(kept))
    return "\n\n".join(paragraphs).strip()


def _clock_range_datetimes(
    date_value: str, time_value: str, timezone_name: str,
) -> tuple[datetime, datetime] | None:
    match = _CLOCK_RANGE.fullmatch(time_value)
    if not match:
        return None
    try:
        zone = ZoneInfo(timezone_name)
        day = common.parse_iso_date(date_value)
    except ZoneInfoNotFoundError:
        return None
    if day is None:
        return None
    start_hour, start_minute, end_hour, end_minute = map(int, match.groups())
    if start_hour > 23 or end_hour > 23 or start_minute > 59 or end_minute > 59:
        return None
    start = datetime.combine(day, time(start_hour, start_minute), zone)
    end = datetime.combine(day, time(end_hour, end_minute), zone)
    if end <= start:
        end += timedelta(days=1)
    return start, end


_TICKET_AVAILABILITIES = frozenset({"InStock", "SoldOut", "LimitedAvailability", "PreOrder"})


def _canonical_daily_schedule(event: dict[str, Any]) -> None:
    value = event.get("daily_schedule") or _daily_schedule_from_prose(event)
    if not isinstance(value, list):
        raise EventValidationError("daily_schedule_type")
    slots: list[dict[str, str]] = []
    conflicted_dates: set[str] = set()
    # Dated sessions may meet twice a day or name no clock time; opening hours may not.
    sessions = event.get("dated_sessions") is True
    for index, candidate in enumerate(value[:_MAX_SCHEDULE_SLOTS]):
        if not isinstance(candidate, dict):
            _publication_warning(event, "publication.schedule-invalid", "daily_schedule", "omitted", f"schedule slot {index} is not an object")
            continue
        date_value = str(candidate.get("date") or "").strip()
        start_value = str(candidate.get("start_at") or "").strip()
        end_value = str(candidate.get("end_at") or "").strip()
        start = _iso_datetime(start_value)
        end = _iso_datetime(end_value)
        untimed = sessions and not start_value and not end_value
        if (
            not common.parse_iso_date(date_value)
            # A performance may name its start only; an end must follow it.
            or (not untimed and (not start or (end_value and (not end or end <= start)) or start.date().isoformat() != date_value))
            or not event["start_date"] <= date_value <= event["end_date"]
        ):
            _publication_warning(event, "publication.schedule-invalid", "daily_schedule", "omitted", f"schedule slot {index} violates the event date/time invariant")
            continue
        slot = {"date": date_value, "start_at": start.isoformat() if start else "", "end_at": end.isoformat() if end else ""}
        if sessions:
            existing = next((item for item in slots if item["date"] == date_value
                             and item["start_at"] == slot["start_at"]), None)
            availability = candidate.get("availability")
            if existing:
                if availability != existing.get("availability"):
                    existing.pop("availability", None)
                if candidate.get("time_note") != existing.get("time_note"):
                    existing.pop("time_note", None)
                continue
            note = candidate.get("time_note")
            if isinstance(note, str) and note.strip() and len(note) <= 500:
                slot["time_note"] = note.strip()
            if isinstance(availability, str) and availability in _TICKET_AVAILABILITIES:
                slot["availability"] = availability
            slots.append(slot)
            continue
        if date_value in conflicted_dates:
            continue
        existing = next((item for item in slots if item["date"] == date_value), None)
        if existing and existing != slot:
            slots.remove(existing)
            conflicted_dates.add(date_value)
            _publication_warning(event, "publication.schedule-conflict", "daily_schedule", "unknown", f"conflicting schedule slots for {date_value} were omitted")
            continue
        if not existing:
            slots.append(slot)
    event["daily_schedule"] = sorted(slots, key=lambda slot: (slot["date"], slot["start_at"]))


def _spelled_out_days(days: re.Match[str]) -> str:
    # Bracketed days are an aside such as a hotline's hours: "Anmeldung: 0228 123 (Di, Do 10–13 Uhr)".
    if days.string.rfind("(", 0, days.start()) > days.string.rfind(")", 0, days.start()):
        return days.group(0)
    return re.sub(r"[A-Z][a-z]\b\.?", lambda day: _ABBREVIATED_DAY_NAMES[day.group(0).rstrip(".")], days.group(0))


def _daily_schedule_from_prose(event: dict[str, Any]) -> list[dict[str, str]]:
    start_day = common.parse_iso_date(str(event.get("start_date") or ""))
    end_day = common.parse_iso_date(str(event.get("end_date") or ""))
    if not start_day or not end_day or end_day <= start_day or (end_day - start_day).days > 366:
        return []
    try:
        zone = ZoneInfo(str(event.get("timezone") or "Europe/Berlin"))
    except ZoneInfoNotFoundError:
        return []
    text_value = " ".join(str(event.get(field) or "") for field in ("time_note", "description"))
    text_value = _ABBREVIATED_DAYS.sub(_spelled_out_days, _SHOPPING_SUNDAY.sub("", text_value))
    matches = list(_DAILY_HOURS.finditer(text_value))
    # Hours for only some of the named days ("Freitag: 8…" cut off, "Samstag
    # 13.00 (Eröffnung) bis 02.00 Uhr") would present the others as closed.
    if any(
        not any(match.start() <= mention.start() < match.end() for match in matches)
        for mention in _UNCOVERED_WEEKDAY.finditer(text_value)
    ):
        return []
    slots: dict[tuple[str, str, str], dict[str, str]] = {}
    for match in matches:
        weekdays = _weekdays(match.group("days"))
        start_text, end_text = match.group("start").replace(".", ":"), match.group("end").replace(".", ":")
        start_hour, _, start_minute = start_text.partition(":")
        end_hour, _, end_minute = end_text.partition(":")
        start_parts = int(start_hour), int(start_minute or 0)
        end_parts = int(end_hour), int(end_minute or 0)
        if start_parts[0] > 23 or start_parts[1] > 59 or end_parts[0] > 24 or end_parts[1] > 59 or (end_parts[0] == 24 and end_parts[1]):
            return []
        day = start_day
        while day <= end_day:
            if day.weekday() in weekdays:
                start = datetime.combine(day, time(*start_parts), zone)
                if end_parts[0] == 24:
                    end = datetime.combine(day + timedelta(days=1), time(0, end_parts[1]), zone)
                else:
                    end = datetime.combine(day, time(*end_parts), zone)
                    if end <= start:
                        end += timedelta(days=1)
                slot = {"date": day.strftime("%Y-%m-%d"), "start_at": start.isoformat(), "end_at": end.isoformat()}
                slots[(slot["date"], slot["start_at"], slot["end_at"])] = slot
            day += timedelta(days=1)
    # A truncated list would present the remaining open days as closed.
    return list(slots.values()) if len({slot["date"] for slot in slots.values()}) <= _MAX_SCHEDULE_SLOTS else []


def _weekdays(days: str) -> set[int]:
    """Expand "montags, mittwochs bis freitags" to weekday numbers."""
    names = list(re.finditer("|".join(_GERMAN_WEEKDAYS), days, re.IGNORECASE))
    result: set[int] = set()
    for index, name in enumerate(names):
        day = _GERMAN_WEEKDAYS[name.group(0).casefold()]
        if index and re.search(r"bis|[-–]", days[names[index - 1].end():name.start()], re.IGNORECASE):
            first = _GERMAN_WEEKDAYS[names[index - 1].group(0).casefold()]
            result.update((first + offset) % 7 for offset in range((day - first) % 7 + 1))
        result.add(day)
    return result


def _requires_master_data_only(event: dict[str, Any]) -> bool:
    source_id = str(event.get("source_id") or "").casefold()
    source = str(event.get("source") or "").casefold()
    link_host = (
        urllib.parse.urlsplit(str(event.get("link") or "")).hostname or ""
    ).casefold().removeprefix("www.")
    verified_jmj_description = (
        source_id == "beuel-net"
        and source == "jmj-online.de"
        and link_host == "jmj-online.de"
        and event.get("description_source") == "scraped"
    )
    return (
        (source_id in {"ruhr-guide", "beuel-net", "meetup"} and not verified_jmj_description)
        or source_id.startswith("meetup-")
        or source in {"marktcom", "meetup", "ruhr-guide", "beuel.net"}
    )


def _text(event: dict[str, Any], field: str, limit: int, required: bool = False) -> str:
    value = event.get(field, "")
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise EventValidationError(f"{field}_type")
    value = value.strip()
    if required and not value:
        raise EventValidationError(f"{field}_missing")
    if len(value) > limit:
        raise EventValidationError(f"{field}_too_long")
    return value


def _discovery_provenance(event: dict[str, Any]) -> None:
    source_role = _text(event, "source_role", 32) or "primary"
    if source_role not in {"primary", "discovery"}:
        raise EventValidationError("source_role_invalid")
    discovered_via = event.get("discovered_via", [])
    if not isinstance(discovered_via, list):
        raise EventValidationError("discovered_via_type")
    normalized: list[str] = []
    for value in discovered_via:
        if not isinstance(value, str):
            raise EventValidationError("discovered_via_item_type")
        source_id = normalize_source_id(value)
        if not source_id:
            raise EventValidationError("discovered_via_item_invalid")
        if source_id not in normalized:
            normalized.append(source_id)
    if len(normalized) > MAX_DISCOVERY_PROVENANCE_SOURCES:
        raise EventValidationError("discovered_via_too_many")
    if source_role == "discovery" and not normalized:
        raise EventValidationError("discovered_via_missing")
    event["source_role"] = source_role
    event["discovered_via"] = normalized


class TemporalFields(TypedDict, total=False):
    start_date: str
    end_date: str
    date: str
    ongoing: bool
    all_day: bool
    timezone: str
    daily_schedule: list[dict[str, str]]
    start_at: str
    end_at: str
    time: str
    quality_warnings: list[dict[str, str]]


def canonical_temporal_fields(raw: dict[str, Any]) -> TemporalFields:
    event = deepcopy(raw)
    # Canonical records can be revalidated after source continuity or
    # deduplication. Recompute this invariant from the current fields instead
    # of carrying a warning that an earlier importer version already repaired.
    warnings = event.get("quality_warnings")
    if isinstance(warnings, list):
        event["quality_warnings"] = [
            warning
            for warning in warnings
            if not (
                isinstance(warning, dict)
                and warning.get("rule_id") == "publication.end-not-after-start"
            )
        ]
    start_date = _text(event, "start_date", 10)
    end_date = _text(event, "end_date", 10)
    legacy_date = _text(event, "date", 80)
    legacy_ongoing = legacy_date.casefold().startswith("ongoing until ")
    if not start_date:
        if "–" in legacy_date:
            start_text, end_text = legacy_date.split("–", 1)
            start = common.parse_date(start_text)
            end = common.parse_date(end_text)
        else:
            start = common.parse_date(legacy_date)
            end = start
        if not start:
            raise EventValidationError("start_date_missing_or_invalid")
        start_date = start.strftime("%Y-%m-%d")
        end_date = end_date or (end.strftime("%Y-%m-%d") if end else start_date)
    if not common.parse_iso_date(start_date):
        raise EventValidationError("start_date_invalid")
    if end_date and not common.parse_iso_date(end_date):
        raise EventValidationError("end_date_invalid")
    if end_date and end_date < start_date:
        raise EventValidationError("end_before_start")
    event["start_date"] = start_date
    event["end_date"] = end_date or start_date
    event["date"] = start_date
    event["ongoing"] = bool(event.get("ongoing", legacy_ongoing))
    event["all_day"] = bool(event.get(
        "all_day",
        not event.get("start_at") and not event.get("time") and not event.get("time_note"),
    ))
    event["timezone"] = _text(event, "timezone", 64) or "Europe/Berlin"
    try:
        event_zone = ZoneInfo(event["timezone"])
    except (KeyError, ZoneInfoNotFoundError) as exc:
        raise EventValidationError("timezone_invalid") from exc
    _canonical_daily_schedule(event)

    raw_start_at = str(event.get("start_at") or "").strip()
    raw_end_at = str(event.get("end_at") or "").strip()
    start_at = _iso_datetime(raw_start_at)
    end_at = _iso_datetime(raw_end_at)
    if raw_start_at and start_at is None:
        raise EventValidationError("start_at_invalid")
    if raw_end_at and end_at is None:
        raise EventValidationError("end_at_invalid")
    if start_at and start_at.astimezone(event_zone).date().isoformat() != start_date:
        raise EventValidationError("start_at_date_mismatch")
    # Serialized all-day intervals use an exclusive local-midnight end while
    # end_date remains the inclusive last calendar day (also across DST).
    exclusive_all_day_end = bool(
        event["all_day"] and not event.get("time") and start_at and end_at
        and start_at.astimezone(event_zone).time() == time(0)
        and end_at.astimezone(event_zone).time() == time(0)
        and end_at.astimezone(event_zone).date()
        == datetime.strptime(event["end_date"], "%Y-%m-%d").date() + timedelta(days=1)
    )
    if end_at and not exclusive_all_day_end and not (
        start_date <= end_at.astimezone(event_zone).date().isoformat() <= event["end_date"]
    ):
        raise EventValidationError("end_at_date_mismatch")
    clock_range = _clock_range_datetimes(start_date, str(event.get("time") or ""), event["timezone"])
    if start_at and end_at and end_at <= start_at:
        if clock_range:
            start_at, end_at = clock_range
            _publication_warning(event, "publication.end-not-after-start", "end_at", "repaired_from_time", "structured end was not after start; the explicit clock range was used")
        else:
            end_at = None
            _publication_warning(event, "publication.end-not-after-start", "end_at", "unknown", "structured end was not after start and was omitted")
    elif clock_range and (not start_at or not end_at):
        start_at, end_at = clock_range
    event["start_at"] = raw_start_at if start_at and start_at == _iso_datetime(raw_start_at) else (start_at.isoformat() if start_at else "")
    event["end_at"] = raw_end_at if end_at and end_at == _iso_datetime(raw_end_at) else (end_at.isoformat() if end_at else "")
    if event["daily_schedule"]:
        event["time"] = ""
        event["start_at"] = ""
        event["end_at"] = ""
        event["all_day"] = False
    elif (event["time"] or event["start_at"]) and not exclusive_all_day_end:
        event["all_day"] = False

    result: TemporalFields = {
        "start_date": event["start_date"],
        "end_date": event["end_date"],
        "date": event["date"],
        "ongoing": event["ongoing"],
        "all_day": event["all_day"],
        "timezone": event["timezone"],
        "daily_schedule": event["daily_schedule"],
        "start_at": event["start_at"],
        "end_at": event["end_at"],
        "time": event["time"],
    }
    if "quality_warnings" in event:
        result["quality_warnings"] = event["quality_warnings"]
    return result


class IdentityProvenanceFields(TypedDict):
    link_kind: str
    source_links: list[str]
    merged_event_ids: list[str]
    previous_event_ids: list[str]


def canonical_identity_provenance(raw: dict[str, Any]) -> IdentityProvenanceFields:
    """Validate link/lineage fields without modifying the caller's record."""
    event = dict(raw)
    if event["link"]:
        parsed = urllib.parse.urlsplit(event["link"])
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise EventValidationError("link_invalid")
    link_kind = _text(event, "link_kind", 16)
    if link_kind not in {"", "detail", "overview"}:
        raise EventValidationError("link_kind_invalid")
    event["link_kind"] = link_kind
    source_links = event.get("source_links") or []
    if not isinstance(source_links, list | tuple):
        raise EventValidationError("source_links_invalid")
    validated_source_links: list[str] = []
    for value in source_links:
        link = str(value or "").strip()
        parsed = urllib.parse.urlsplit(link)
        if not link or parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise EventValidationError("source_links_invalid")
        if link not in validated_source_links:
            validated_source_links.append(link)
    if link_kind == "detail" and event["link"] and event["link"] not in validated_source_links:
        validated_source_links.append(event["link"])
    event["source_links"] = validated_source_links[:20]
    merged_ids = event.get("merged_event_ids") or []
    if not isinstance(merged_ids, list) or any(not isinstance(value, str) or not value for value in merged_ids):
        raise EventValidationError("merged_event_ids_invalid")
    event["merged_event_ids"] = list(dict.fromkeys(merged_ids))
    previous_event_ids = event.get("previous_event_ids") or []
    if not isinstance(previous_event_ids, list | tuple):
        raise EventValidationError("previous_event_ids_invalid")
    event["previous_event_ids"] = list(dict.fromkeys(
        str(value or "").strip() for value in previous_event_ids
        if str(value or "").strip()
    ))
    return {
        "link_kind": event["link_kind"],
        "source_links": event["source_links"],
        "merged_event_ids": event["merged_event_ids"],
        "previous_event_ids": event["previous_event_ids"],
    }


class VisitorFields(TypedDict, total=False):
    admission: dict[str, Any]
    admission_basis: str
    price: str
    availability: str
    description_source: str
    quality_warnings: list[dict[str, str]]


def canonical_visitor_fields(raw: dict[str, Any], inferred_description_source: str) -> VisitorFields:
    """Resolve visitor admission and disclosure, preserving all validation reasons."""
    event = deepcopy(raw)
    admission_basis = _text(event, "admission_basis", 16)
    if admission_basis not in {"", "explicit", "inferred", "implicit", "editorial"}:
        raise EventValidationError("admission_basis_invalid")
    # Consumer-reviewed baselines are valid inputs on the next source outage.
    # Preserve structured editorial decisions, including paid/unknown verdicts
    # that contradict old prose; do not reinterpret them as scraped inference.
    editorial_admission = None
    if admission_basis == "editorial":
        admission = event.get("admission")
        expected = {"isFree", "amount", "currency", "basis", "note", "donationSuggested"}
        if (not isinstance(admission, dict) or set(admission) != expected
                or (admission["isFree"] is not None and not isinstance(admission["isFree"], bool))
                or (admission["amount"] is not None and (
                    isinstance(admission["amount"], bool)
                    or not isinstance(admission["amount"], int | float)
                    or not 0 <= admission["amount"] < float("inf")))
                or admission["currency"] != "EUR" or admission["basis"] != "editorial"
                or not isinstance(admission["note"], str)
                or not isinstance(admission["donationSuggested"], bool)):
            raise EventValidationError("editorial_admission_invalid")
        editorial_admission = dict(admission)
    editorial_price = event["price"]
    availability = _text(event, "availability", 32)
    if availability and availability not in _TICKET_AVAILABILITIES:
        raise EventValidationError("availability_invalid")
    event["availability"] = availability
    event["description_source"] = (
        _text(event, "description_source", 16) or inferred_description_source
    )
    if event["description_source"] not in {"scraped", "generated"}:
        raise EventValidationError("description_source_invalid")
    if editorial_admission is not None:
        event["admission"] = editorial_admission
        event["admission_basis"] = "editorial"
        event["price"] = editorial_price
    else:
        inferred_free_price, inferred_admission_basis = common.infer_admission(
            event["title"],
            event["description"],
            event["price"],
            admission_basis=admission_basis,
        )
        explicit_free_visitor = (
            bool(_EXPLICIT_FREE_VISITOR.search(" ".join((event["description"], event["price"]))))
            and not common.has_conditional_free_admission(event["description"])
            and not _QUALIFIED_FREE_VISITOR.search(event["description"])
        )
        if inferred_admission_basis == "inferred" and (
            explicit_free_visitor
            or (
                common.source_preserves_explicit_admission(event["source"], event["source_id"])
                and common.has_explicit_free_admission_wording(event["title"], event["description"])
            )
        ):
            inferred_admission_basis = "explicit"
        elif inferred_admission_basis in {"implicit", "inferred"}:
            _publication_warning(event, "publication.admission-not-explicit", "admission", "unknown", "free admission lacked explicit visitor evidence and was omitted")
            inferred_free_price = ""
            inferred_admission_basis = ""
            event["price"] = ""
        if inferred_free_price:
            event["price"] = inferred_free_price
        elif admission_basis == "implicit":
            event["price"] = ""
        event["admission_basis"] = inferred_admission_basis
        admission_text = " ".join((
            event["title"], event["description"], event["price"],
        )).casefold()
        amount = admission_amount(event["price"])
        normalized_price = event["price"].strip().casefold()
        donation_suggested = bool(re.search(
            r"\b(?:spendenbasis|spende(?:n)?\s+erbeten|hut(?:kasse|spende|spenden))\b",
            admission_text,
        ))
        is_free = (
            True
            if normalized_price in {"frei", "kostenfrei", "kostenlos", "free"}
            or amount == 0 or (donation_suggested and amount is None)
            else False if normalized_price or amount is not None else None
        )
        event["admission"] = {
            "isFree": is_free,
            "amount": amount,
            "currency": "EUR",
            "basis": (
                "structured" if inferred_admission_basis == "explicit"
                else inferred_admission_basis
            ),
            "note": event["price"],
            "donationSuggested": donation_suggested,
        }
        if event["admission"]["isFree"] is True and event["admission"]["basis"] not in {"structured", "editorial"}:
            _publication_warning(event, "publication.admission-not-explicit", "admission", "unknown", "free admission lacked explicit visitor evidence and was omitted")
            event["price"] = ""
            event["admission_basis"] = ""
            event["admission"] = {
                "isFree": None,
                "amount": None,
                "currency": "EUR",
                "basis": "",
                "note": "",
                "donationSuggested": False,
            }
    result: VisitorFields = {
        "admission": event["admission"],
        "admission_basis": event["admission_basis"],
        "price": event["price"],
        "availability": event["availability"],
        "description_source": event["description_source"],
    }
    if "quality_warnings" in event:
        result["quality_warnings"] = event["quality_warnings"]
    return result


class VenueFields(TypedDict):
    venue: str
    venue_id: str
    venue_address: str
    venue_district: str
    venue_type: str
    venue_latitude: Any
    venue_longitude: Any
    identity_venue: str
    identity_venue_locked: bool


def canonical_venue_fields(raw: dict[str, Any]) -> VenueFields:
    """Resolve explicit venue evidence; coordinate validation follows in its original order."""
    event = dict(raw)
    explicit_venue_id = _text(event, "venue_id", 160)
    if explicit_venue_id and not re.fullmatch(
        r"[a-z0-9]+(?:-[a-z0-9]+)*",
        explicit_venue_id,
    ):
        raise EventValidationError("venue_id_invalid")
    explicit_venue_address = _text(event, "venue_address", 500)
    explicit_venue_district = _text(event, "venue_district", 160)
    explicit_venue_type = _text(event, "venue_type", 80)
    explicit_venue_latitude = event.get("venue_latitude")
    explicit_venue_longitude = event.get("venue_longitude")
    # Keep a source-provided address in the resolution input. Otherwise a
    # generic venue label can wrongly acquire another branch's address and
    # coordinates during this second canonicalization pass.
    venue_input = ", ".join(
        part for part in (event["venue"], explicit_venue_address) if part
    )
    if (event["city"].casefold() == "meckenheim"
            and re.match(r"^Herrenhaus Burg Altendorf(?:,|$)", event["venue"], re.I)
            and not event["identity_venue_locked"]):
        event["identity_venue"] = "Herrenhaus Burg Altendorf"
        event["identity_venue_locked"] = True
    venue = resolve_venue(venue_input, event["city"], explicit_id=explicit_venue_id, title=event["title"])
    if explicit_venue_latitude is not None and explicit_venue_address:
        named = resolve_venue(event["venue"], event["city"], explicit_id=explicit_venue_id)
        # A venue-name registry pin of another building than the source address names is no point for it.
        if ((named.venue_latitude, named.venue_longitude) == (explicit_venue_latitude, explicit_venue_longitude)
                and addresses_conflict(explicit_venue_address, named.venue_address)):
            explicit_venue_latitude = explicit_venue_longitude = None
    event["venue"] = venue.venue
    event["venue_id"] = venue.venue_id or explicit_venue_id
    event["venue_address"] = venue.venue_address or explicit_venue_address
    event["venue_district"] = venue.venue_district or explicit_venue_district
    event["venue_type"] = venue.venue_type or explicit_venue_type
    event["venue_latitude"] = (
        venue.venue_latitude
        if venue.venue_latitude is not None else explicit_venue_latitude
    )
    event["venue_longitude"] = (
        venue.venue_longitude
        if venue.venue_longitude is not None else explicit_venue_longitude
    )
    event["venue_id"] = canonical_venue_id(event)
    return {
        "venue": event["venue"],
        "venue_id": event["venue_id"],
        "venue_address": event["venue_address"],
        "venue_district": event["venue_district"],
        "venue_type": event["venue_type"],
        "venue_latitude": event["venue_latitude"],
        "venue_longitude": event["venue_longitude"],
        "identity_venue": event["identity_venue"],
        "identity_venue_locked": event["identity_venue_locked"],
    }


# An unformatted amount above this is far more likely a price whose decimal
# comma was stripped ("2200 EUR" for 22,00 €) than a real visitor ticket.
# Formatted amounts ("1.200,00 EUR") are deliberate and stay.
_MAX_PLAUSIBLE_ADMISSION_EUR = 300
_UNFORMATTED_AMOUNT = re.compile(r"(?<![\d.,])\d{3,}(?![\d.,])\s*(?:€|eur)", re.IGNORECASE)
_LINK_LABEL_TAIL = re.compile(
    r"\s*(?:[›»>]\s*)?\b(?:weiterlesen|mehr\s+(?:erfahren|infos?|lesen)|read\s+more)\b\s*(?:[›»>]|\.{3}|…)?\s*$",
    re.IGNORECASE,
)
_TRUNCATED_TAIL = re.compile(r"(?:\.{3}|…)\s*$")


def _drop_clock_sentinels(event: dict[str, Any]) -> None:
    """Treat calendar placeholders for "all day" as untimed.

    Calendars encode an untimed day as a lone 00:00 start (nightlife excepted)
    or as a business-day span such as 05:00–04:59 that wraps a whole day.
    Publishing either as a start time misleads visitors.
    """
    clock = event["time"]
    match = re.fullmatch(r"(\d{2}):(\d{2})(?:–(\d{2}):(\d{2}))?", clock)
    if not match:
        return
    start = int(match.group(1)) * 60 + int(match.group(2))
    lone_midnight = clock == "00:00" and event.get("category_key") != "nightlife"
    whole_day = match.group(3) is not None and (
        int(match.group(3)) * 60 + int(match.group(4)) - start
    ) % (24 * 60) >= 23 * 60
    if not (lone_midnight or whole_day):
        return
    event["time"] = ""
    event["start_at"] = ""
    event["end_at"] = ""
    event["all_day"] = True
    _publication_warning(event, "publication.clock-sentinel", "time", "all_day", f"placeholder clock {clock} was published as all day")


def _drop_implausible_admission(event: dict[str, Any]) -> None:
    admission = event.get("admission") or {}
    amount = admission.get("amount")
    if (
        admission.get("basis") == "editorial" or amount is None
        or amount <= _MAX_PLAUSIBLE_ADMISSION_EUR
        or not _UNFORMATTED_AMOUNT.search(event.get("price") or "")
    ):
        return
    _publication_warning(event, "publication.admission-implausible", "admission", "unknown", f"admission amount {amount} EUR is implausible and was omitted")
    event["price"] = ""
    event["admission_basis"] = ""
    event["admission"] = {
        "isFree": None, "amount": None, "currency": "EUR", "basis": "", "note": "", "donationSuggested": False,
    }


_PLACEHOLDER_CLOCK_SENTENCE = re.compile(r"\b(?:23[:.]59|0?4[:.]59)\b")


def _drop_placeholder_clock_sentences(event: dict[str, Any]) -> None:
    """Remove summary sentences that publish a calendar end-of-day placeholder.

    Cached and editorially reapplied summaries skip the generation gate, so
    "endet um 23:59 Uhr" is removed here, at the last boundary.
    """
    summary = event.get("ai_summary") or ""
    sentences = re.split(r"(?<=[.!?])\s+", summary.strip())
    kept = [sentence for sentence in sentences if not _PLACEHOLDER_CLOCK_SENTENCE.search(sentence)]
    if len(kept) != len(sentences):
        event["ai_summary"] = " ".join(kept)
        _publication_warning(event, "publication.summary-placeholder-clock", "ai_summary", "sentence_removed", "summary stated a placeholder clock time")


def _visitor_copy_quality(event: dict[str, Any]) -> None:
    """Remove listing-teaser debris and flag copy a source cut off.

    Tourism listings end teasers with "› weiterlesen"; a teaser that only
    repeats title, venue and date says nothing and is dropped.
    """
    page_chrome.strip_page_chrome(event)
    description = _LINK_LABEL_TAIL.sub("", event["description"]).strip()
    if description != event["description"]:
        known = set(category_taxonomy.comparison_text(
            " ".join((event["title"], event["venue"], event["city"]))
        ).split())
        remaining = [
            word for word in category_taxonomy.comparison_text(description).split()
            if word not in known and not word.isdigit()
        ]
        if len(remaining) < 3:
            description = ""
            _publication_warning(event, "publication.description-teaser", "description", "omitted", "listing teaser only repeated title, venue and date")
        event["description"] = description
        event["description_html"] = richtext.from_plain_text(description)
    if _TRUNCATED_TAIL.search(description):
        # Half-copied prose is worse than none. The cut-off text stays private
        # AI material and the summary replaces it (ai_policy.is_target_event).
        event["description"] = ""
        event["description_html"] = ""
        event["description_source"] = "generated"
        _publication_warning(event, "publication.description-truncated", "description", "ai_summary", "source copy ended with an ellipsis and is replaced by an AI summary")


def canonicalize_event(raw_event: RawEvent | object) -> CanonicalEvent:
    """Return one canonical event or raise a reason-coded validation error."""
    if not isinstance(raw_event, dict):
        raise EventValidationError("record_not_object")
    event = dict(raw_event)
    event["title"] = _text(event, "title", 500, required=True)
    event["source"] = _text(event, "source", 160, required=True)
    event["source_id"] = normalize_source_id(
        _text(event, "source_id", 200) or event["source"]
    )
    _discovery_provenance(event)
    inferred_description_source = common.description_source_for(event.get("description", ""))
    for field, limit in (("time", 500), ("time_note", 500), ("venue", 300), ("city", 160), ("organizer", 500), ("description", 8000), ("description_html", 100000), ("ai_summary", 4000),
                         ("title_kind", 80), ("price", 160), ("category", 500), ("link", 2048)):
        event[field] = _text(event, field, limit)
    sanitize_venue_fields(event)
    _canonical_exhibitor(event)
    event["description"] = _visitor_description(event["description"])
    # Source price fields sometimes mix seller logistics with visitor facts.
    # A stall fee is explicit, but it is not an admission price and must never
    # drive the visitor-facing price badge — regardless of which adapter found it.
    if (
        common.has_seller_fee(event["price"])
        and not _VISITOR_ADMISSION.search(event["price"])
    ):
        event["price"] = ""
        event["admission_basis"] = ""
    # Re-built from the allowed vocabulary at the canonical boundary, so a
    # source that sets this field directly cannot smuggle markup past it, and
    # discarded outright when it no longer renders the description it belongs to.
    rich_text = richtext.sanitize_rich_text(event["description_html"])
    if not richtext.describes_same_copy(rich_text, event["description"]):
        rich_text = ""
    event["description_html"] = rich_text or richtext.from_plain_text(event["description"])
    event["identity_venue"] = _text(event, "identity_venue", 300)
    event["identity_venue_locked"] = bool(event.get("identity_venue_locked", False))
    event["identity_time"] = _text(event, "identity_time", 100)
    event["identity_time_locked"] = bool(event.get("identity_time_locked", False))
    try:
        explicit_point: tuple[float, float] | None = (
            float(event["venue_latitude"]), float(event["venue_longitude"]),
        )
    except (KeyError, TypeError, ValueError):
        explicit_point = None
    postal_city = city_from_address_postcode(
        event["city"], f"{event['venue']}, {_text(event, 'venue_address', 500)}",
    )
    city_moved = explicit_point is None and postal_city != event["city"]
    if city_moved:
        # The source's default "Bonn" placed an off-site address at Bonn's centre.
        event.update(city=postal_city, location_confidence="", location_source="", distance_km=None)
    event.update(canonical_venue_fields(event))
    if explicit_point is not None and event["venue_latitude"] is None:
        # The dropped registry pin took its provenance and distance with it.
        event.update(location_confidence="", location_source="", distance_km=None)
    canonical_time, inferred_time_note = common.normalize_time_fields(event["time"])
    event["time"] = canonical_time
    event["time_note"] = common.combine_time_notes(
        event["time_note"], inferred_time_note,
    )
    if len(event["time_note"]) > 500:
        raise EventValidationError("time_note_too_long")
    if event["time"] and not re.fullmatch(r"\d{2}:\d{2}(?:–\d{2}:\d{2})?", event["time"]):
        raise EventValidationError("time_invalid")
    _drop_clock_sentinels(event)
    event.update(canonical_visitor_fields(event, inferred_description_source))
    event["details"] = event_details.canonical_details(event.get("details"))
    if event["description_source"] == "scraped" and not event["description"].strip() and not richtext.to_plain_text(event.get("description_html") or "").strip():
        # No copy is not source copy: an empty "scraped" label hides the
        # event from AI summaries and from every content-gap check.
        event["description_source"] = "generated"
    _drop_implausible_admission(event)
    event.update(canonical_identity_provenance(event))
    event.update(canonical_temporal_fields(event))
    event["title"] = normalize_event_title(
        event["title"],
        start=common.parse_iso_date(event["start_date"]),
        end=common.parse_iso_date(event["end_date"]),
        source=event["source"],
        venue=event["venue"],
        city=event["city"],
    )
    _visitor_copy_quality(event)
    _drop_placeholder_clock_sentences(event)
    if (
        category_taxonomy.comparison_text(event["title"]) == "veranstaltung"
        and not event["city"]
        and not event["link"]
    ):
        raise EventValidationError("generic_event_without_provenance")
    if (event["venue_latitude"] is None) != (event["venue_longitude"] is None):
        raise EventValidationError("venue_coordinates_incomplete")
    if event["venue_latitude"] is not None:
        try:
            latitude = float(event["venue_latitude"])
            longitude = float(event["venue_longitude"])
        except (TypeError, ValueError) as exc:
            raise EventValidationError("venue_coordinates_invalid") from exc
        if not (47 <= latitude <= 56 and 5 <= longitude <= 16):
            raise EventValidationError("venue_coordinates_invalid")
        event["venue_latitude"] = latitude
        event["venue_longitude"] = longitude
        event["distance_km"] = round(
            common.haversine(common.BONN_LAT, common.BONN_LON, latitude, longitude),
            2,
        )
        event["location_confidence"] = "exact"
        # A source's own point or a geocode keeps its provenance unless the
        # venue registry replaced it during canonicalization.
        if not (
            event.get("location_source") in {"source_coordinates", "geocoded_address", "geocoded_venue"}
            and explicit_point == (latitude, longitude)
        ):
            event["location_source"] = "venue_registry"
    for field in ("score", "distance_km"):
        value = event.get(field)
        if value is None and field == "distance_km":
            continue
        try:
            if value is None:
                raise TypeError("numeric value is missing")
            value = float(value)
        except (TypeError, ValueError) as exc:
            raise EventValidationError(f"{field}_invalid") from exc
        if not math.isfinite(value) or (field == "score" and not 0 <= value <= 10) or value < 0:
            raise EventValidationError(f"{field}_invalid")
        event[field] = round(value, 2)
    if not event.get("location_confidence"):
        resolved_coords, confidence, location_source = common.resolve_location(event["city"])
        event["location_confidence"] = confidence
        event["location_source"] = location_source
        if confidence == "unresolved":
            # Older direct-dict sources sometimes used Bonn as an implicit fallback.
            # Do not let that fallback bypass the radius check or dominate ranking.
            event["distance_km"] = None
            event["score"] = min(event["score"], 0.3)
        elif event.get("distance_km") is None and resolved_coords:
            event["distance_km"] = round(common.haversine(common.BONN_LAT, common.BONN_LON, *resolved_coords), 2)
            if city_moved:
                # The source score assumed Bonn itself; rank by the real distance.
                event["score"] = round(event["score"] * distance_score(event["distance_km"]), 2)
    status = _text(event, "status", 32) or "scheduled"
    if status not in {"scheduled", "cancelled", "postponed", "unknown"}:
        raise EventValidationError("status_invalid")
    if status == "scheduled" and common.event_status(event["title"], event["description"]) == "postponed":
        status = "postponed"
    event["status"] = status
    event["title"] = strip_status_markers(event["title"], status)
    event["early_publication"] = bool(event.get("early_publication", False))
    event["dated_sessions"] = event.get("dated_sessions") is True and bool(event["daily_schedule"])
    if event["dated_sessions"]:
        statuses = {slot.get("availability", "") for slot in event["daily_schedule"]}
        event["availability"] = statuses.pop() if len(statuses) == 1 else ""
    # Jev read the source and found no single visitor price; meaningless once admission is known.
    event["admission_checked"] = (
        event.get("admission_checked") is True
        and event["admission"]["isFree"] is None and event["admission"]["amount"] is None
    )
    age_min, age_max = event.get("age_min"), event.get("age_max")
    if age_min is not None and (type(age_min) is not int or not 0 <= age_min <= 17):
        raise EventValidationError("age_min_invalid")
    if age_max is not None and (type(age_max) is not int or age_min is None or not age_min <= age_max <= 17):
        raise EventValidationError("age_max_invalid")
    event["age_min"], event["age_max"] = age_min, age_max
    # URLs contain venue slugs and navigation words such as ``museum`` or
    # ``events``; they are transport metadata, not editorial category evidence.
    try:
        current_confidence = float(event.get("category_confidence") or 0)
    except (TypeError, ValueError):
        current_confidence = 0.0
    current_reason = str(event.get("category_reason") or "")
    category_locked = current_reason.startswith("source:locked-default:")
    category_incomplete = not event.get("category_key") or not event.get("category_label")
    # An "other" decision has no positive category evidence, even if an
    # adapter or AI attached high confidence. Revisit it after detail enrichment.
    category_unknown = event.get("category_key") == "other" and not category_locked
    # Adapter-produced positive canonical records without an evidence decision
    # are already complete and stay on the hot path. Reconsider only incomplete
    # records or records whose earlier classification exposes a confidence and
    # reason that richer detail copy can legitimately improve.
    should_reconsider = category_incomplete or category_unknown or bool(current_reason and not category_locked)
    if should_reconsider:
        canonical = category_taxonomy.categorize_event(
            event["category"],
            event["title"],
            event["description"],
            venue=event["venue"],
            source=event["source"],
            source_id=event["source_id"],
        )
        canonical_confidence = float(canonical.get("confidence") or 0)
        canonical_reason = str(canonical.get("reason") or "")
        canonical_has_content_evidence = any(
            marker in canonical_reason
            for marker in ("title=", "description=", "forced:", "format:")
        )
        current_has_content_evidence = any(
            marker in current_reason
            for marker in ("title=", "description=", "forced:", "format:")
        )
        if (
            category_incomplete
            or (category_unknown and canonical["key"] != "other")
            or canonical_confidence > current_confidence
            or (
                canonical_confidence == current_confidence
                and canonical_has_content_evidence
                and not current_has_content_evidence
            )
        ):
            event["category_key"] = canonical["key"]
            event["category_label"] = canonical["label"]
            event["category_confidence"] = canonical_confidence
            event["category_reason"] = canonical_reason
    if not should_reconsider:
        event.setdefault("category_confidence", current_confidence)
        event.setdefault("category_reason", "")
    if not current_reason and not event.get("category_reason"):
        # Some direct-dict adapters already supply a canonical category but
        # predate the evidence metadata. Preserve that explicit source choice
        # and keep the hot path free of an unnecessary reclassification.
        event["category_reason"] = f"source:canonical:{event['category_key']}"
    if event["category_key"] not in category_taxonomy.CATEGORY_BY_KEY:
        raise EventValidationError("category_key_invalid")
    try:
        event["event_types"] = event_types.classify_event_types(event)
    except ValueError as exc:
        raise EventValidationError(str(exc)) from exc
    decision = evaluate_event_quality(event)
    if decision.should_drop:
        raise EventValidationError(f"quality:{decision.rule_id}")
    # Retention can reintroduce an older snapshot after a live source failure.
    # Enforce the source policy at the final canonical boundary as well as in
    # the adapters so historical prose can never be republished.
    if _requires_master_data_only(event):
        common.keep_only_event_master_data(event)
    # Optional gap-filling sources may still receive real prose during dedup.
    # Only the restricted sources must lose their copy at this boundary.
    if event["source_id"] in ai_enrichment.TARGET_SOURCE_IDS:
        ai_enrichment.strip_restricted_copy(event)
    canonical_fields: dict[str, Any] = {}
    for field, definition in CanonicalEvent.__dataclass_fields__.items():
        if field in event:
            canonical_fields[field] = event[field]
        elif definition.default_factory is not MISSING:
            canonical_fields[field] = definition.default_factory()
        else:
            canonical_fields[field] = definition.default
    return CanonicalEvent(**canonical_fields)


@performance.measured("canonicalization.validate")
def validate_event(raw_event: RawEvent | object) -> CanonicalEvent:
    """Backward-compatible name for the canonical conversion boundary."""
    return canonicalize_event(raw_event)
