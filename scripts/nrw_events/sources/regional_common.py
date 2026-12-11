"""Shared helpers for regional Bonn/Rhein-Sieg source scrapers."""

import json
import os
import re
import time
import urllib.parse
from collections.abc import Callable, Iterable, Iterator
from datetime import date, datetime
from html import unescape
from html.parser import HTMLParser
from typing import Any

from .. import common, http
from ..dates import MONTH_ALL, resolve_yearless_date, yearless_start_before
from ..normalization import source_address_wins
from ..source_types import TextParser


class ParserEmptyError(RuntimeError):
    """A source responded, but its parser produced no trustworthy records."""


VOID_TAGS = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
    "meta", "param", "source", "track", "wbr",
})


BLOCK_TAGS = frozenset({
    "p", "div", "section", "article", "header", "footer", "ul", "ol", "dl",
    "table", "blockquote", "figure", "figcaption", "pre", "hr",
    "h1", "h2", "h3", "h4", "h5", "h6",
})
LINE_TAGS = frozenset({"br", "li", "dt", "dd", "tr"})


class ClassScopedTextParser(HTMLParser):
    """Collect text inside elements selected by attribute matcher callables."""

    def __init__(self, targets: dict[str, Callable[[str, dict[str, str | None]], bool]]) -> None:
        super().__init__(convert_charrefs=True)
        self.targets = targets
        self.parts: dict[str, list[str]] = {name: [] for name in targets}
        self._target = ""
        self._depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if not self._target:
            self._target = next((
                name for name, matcher in self.targets.items()
                if matcher(tag, attributes)
            ), "")
            if self._target:
                self._depth = 1
        elif tag not in VOID_TAGS:
            self._depth += 1
        self._mark_break(tag)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._mark_break(tag)

    def handle_endtag(self, tag: str) -> None:
        if not self._target or tag in VOID_TAGS:
            return
        self._depth -= 1
        if self._depth == 0:
            self._target = ""
            return
        # Only a closing block ends a thought. Marking ``</li>`` too would put a
        # blank line between every bullet, turning a list into one-line
        # paragraphs, because the following ``<li>`` breaks as well.
        if tag in BLOCK_TAGS:
            self._mark_break(tag)

    def _mark_break(self, tag: str) -> None:
        """Record where the author ended a thought, before the tags are gone.

        The collected text nodes are joined afterwards; without these markers a
        paragraph boundary is indistinguishable from a space and the whole
        description arrives as one block.
        """
        if not self._target:
            return
        if tag in BLOCK_TAGS:
            self.parts[self._target].append("\n\n")
        elif tag in LINE_TAGS:
            self.parts[self._target].append("\n")

    def handle_data(self, data: str) -> None:
        if self._target:
            self.parts[self._target].append(data)

    def text(self, target: str) -> str:
        """Flattened to a single line — the historical contract for short fields."""
        return common.clean_html(" ".join(self.parts.get(target, [])))

    def block_text(self, target: str) -> str:
        """Prose with the source's paragraph breaks preserved."""
        return common.normalize_block_text("".join(self.parts.get(target, [])))


_MONTH = MONTH_ALL
_EXPLICIT_NUMERIC_DATE = re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(20\d{2})\b")


def has_conflicting_explicit_date(text: str, expected: date | datetime) -> bool:
    """Whether source prose explicitly names a date other than ``expected``."""
    expected_day = expected.date() if isinstance(expected, datetime) else expected
    for day_text, month_text, year_text in _EXPLICIT_NUMERIC_DATE.findall(text or ""):
        try:
            mentioned = date(int(year_text), int(month_text), int(day_text))
        except ValueError:
            continue
        if mentioned != expected_day:
            return True
    return False


def pagination_max(html: str) -> int:
    """Read SiteKit page metadata only from its pagination element."""
    for match in re.finditer(
        r"<(?:nav|div)\b[^>]*\bSP-Pagination\b[^>]*>", html or "", re.I
    ):
        value = re.search(r'["\']max["\']\s*:\s*(\d+)', unescape(match.group(0)))
        if value:
            return max(1, int(value.group(1)))
    return 1

_EXPLICIT_PLACE_PATTERN = re.compile(
    r"\b(?:Treffpunkt|Veranstaltungsort)\s*:\s*(.+?)"
    r"(?=(?:\s+(?:Anmeldung|Beginn|Dauer|Einlass|Hinweis|Leitung|Preis|Termin)\s*:)|\n\n|$)",
    re.I | re.S,
)
_VAGUE_PLACE_PATTERN = re.compile(
    r"^(?:nach\s+(?:Vereinbarung|Absprache)|wird\s+(?:noch\s+)?bekannt\s*gegeben|"
    r"folgt|siehe\s+(?:Website|Webseite)|verschiedene\s+(?:Orte|Treffpunkte))\.?$",
    re.I,
)
_ADDRESS_EVIDENCE_PATTERN = re.compile(
    r"(?:\b\d{5}\b|\d|\b(?:allee|gasse|platz|ring|straße|strasse|str\.|weg)\b)",
    re.I,
)


def abs_url(base: str, href: str) -> str:
    return urllib.parse.urljoin(base, unescape(href or "").strip())


def clean(text: str) -> str:
    return common.clean_html(text or "")


def clean_blocks(text: str) -> str:
    """``clean`` for prose: keeps the paragraph breaks the source authored."""
    return common.clean_html_blocks(text or "")


def explicit_place_context(text: str, city: str) -> dict[str, str]:
    """Recover an explicitly labelled venue without guessing from general prose."""
    match = _EXPLICIT_PLACE_PATTERN.search(text or "")
    if not match:
        match = re.search(
            r"\bTreffpunkt\s+ist\s+(?:um\s+\d{1,2}[:.]\d{2}(?:\s*Uhr)?\s+)?"
            r"(?:auf dem|am|der|die|das)\s+([^.;\n]{4,180})", text or "", re.I,
        )
    if not match:
        return {}
    value = clean(match.group(1)).strip(" .;,")
    value = re.sub(r"^(?:um\s+)?(?:\d{1,2}[:.]\d{2}(?:\s*Uhr)?|\d{1,2}\s*Uhr)\s+", "", value, flags=re.I)
    value = re.split(r"\s+(?:Wanderstrecke|Wanderführerin|Wanderführer|Tourführer|Fahrgemeinschaft)\s*:?", value, maxsplit=1, flags=re.I)[0]
    value = re.sub(r"\s*\(offen für jedermann\).*$", "", value, flags=re.I)
    if (
        not value
        or _VAGUE_PLACE_PATTERN.fullmatch(value)
        or re.search(r"\b(?:Quelle|Themen)\s*:", value, re.I)
    ):
        return {}

    parts = [part.strip(" .;") for part in value.split(",") if part.strip(" .;")]
    if not parts:
        return {}
    venue = parts[0]
    if re.fullmatch(r"\d{5}(?:\s+.+)?", venue) or re.search(r"\bSt\.?$", venue):
        return {}
    normalized_venue = " ".join(venue.casefold().split())
    normalized_city = " ".join(clean(city).casefold().split())
    if normalized_venue == normalized_city:
        return {}

    context = {"venue": venue}
    address = ", ".join(parts[1:])
    if address and _ADDRESS_EVIDENCE_PATTERN.search(address):
        context["venue_address"] = address
    return context


def first_group(pattern: str, text: str, *, flags: int = re.S | re.I) -> str:
    match = re.search(pattern, text or "", flags)
    return match.group(1).strip() if match else ""


def first_group_clean(pattern: str, text: str, *, flags: int = re.S | re.I) -> str:
    return clean(first_group(pattern, text, flags=flags))


def html_attribute(tag: str, name: str) -> str:
    """Return one quoted HTML attribute without depending on its position."""
    match = re.search(rf"(?:^|\s){re.escape(name)}\s*=\s*([\"'])(.*?)\1", tag or "", re.I | re.S)
    return unescape(match.group(2)).strip() if match else ""


def tag_has_class(tag: str, class_name: str) -> bool:
    return class_name in html_attribute(tag, "class").split()


def class_tag_blocks(html: str, tag_name: str, class_name: str) -> list[str]:
    """Find leaf tag blocks, including teasers nested in a page-level article."""
    pattern = re.compile(rf"<(/?){re.escape(tag_name)}\b[^>]*>", re.I)
    blocks = []
    start = None
    for tag in pattern.finditer(html or ""):
        if not tag[1]:
            start = tag.start() if tag_has_class(tag[0], class_name) else None
        elif start is not None:
            blocks.append(html[start:tag.end()])
            start = None
    return blocks


def attribute_from_class_tag(html: str, tag_name: str, class_name: str, attribute: str) -> str:
    """Return an attribute from the first opening tag carrying ``class_name``."""
    for match in re.finditer(rf"<{re.escape(tag_name)}\b[^>]*>", html or "", re.I | re.S):
        tag = match.group(0)
        if tag_has_class(tag, class_name):
            return html_attribute(tag, attribute)
    return ""


def factual_fallback(
    default_city: str = "", calendar_name: str | Callable[[dict], str] = "",
) -> Callable[[dict], str]:
    """Return a shared factual-description builder for sparse calendar rows."""
    def build(event: dict) -> str:
        start = common.parse_iso_date(event.get("start_date") or "")
        resolved_calendar = calendar_name(event) if callable(calendar_name) else calendar_name
        return common.factual_event_description(
            event.get("title", ""), date_value=start or event.get("date", ""),
            time_text=event.get("time", ""), venue=event.get("venue", ""),
            city=event.get("city") or default_city, calendar_name=resolved_calendar,
        )
    return build


def meta_description(html: str, *, fallback_pattern: str = "") -> str:
    """Extract description metadata regardless of HTML attribute order."""
    for pattern in (
        r'<meta[^>]+(?:property|name)=["\'](?:og:description|description)["\'][^>]+content=(["\'])(.*?)\1',
        r'<meta[^>]+content=(["\'])(.*?)\1[^>]+(?:property|name)=["\'](?:og:description|description)["\']',
    ):
        match = re.search(pattern, html or "", re.I)
        if match:
            return common.concise_description(match.group(2))
    fallback = re.search(fallback_pattern, html or "", re.I | re.S) if fallback_pattern else None
    return common.concise_description(fallback.group(1)) if fallback else ""


def meta_detail_description(
    url: str,
    *,
    namespace: str,
    source: str,
    timeout: int = 15,
    fallback_pattern: str = "",
) -> str:
    """Fetch a cached detail page and return its metadata description safely."""
    try:
        html = common.fetch_detail_url(url, cache_namespace=namespace, timeout=timeout)
        return meta_description(html, fallback_pattern=fallback_pattern)
    except Exception as exc:
        common.log_source_error(f"{source} detail", exc)
        return ""


def enrich_descriptions(
    events: list,
    *,
    source: str,
    cache_namespace: str,
    extract_context: Callable[..., Any],
    fallback: Callable[..., Any],
    timeout: int = 15,
    detail_fetcher: Callable[..., Any] | None = None,
    needs_enrichment: Callable[[dict], bool] | None = None,
    merge_context: Callable[..., Any] | None = None,
    batch_timeout: float | None = None,
) -> list:
    """Memoize shared detail fetches and fill missing event descriptions."""
    configured_batch_timeout = os.environ.get("NRW_EVENTS_DETAIL_BATCH_TIMEOUT_SECONDS")
    if batch_timeout is None:
        batch_timeout = float(configured_batch_timeout or "45")
    elif configured_batch_timeout is not None:
        batch_timeout = min(batch_timeout, float(configured_batch_timeout))
    deadline = time.monotonic() + max(batch_timeout, 0.0)
    html_by_link = {}
    failed_links = set()
    needs_enrichment = needs_enrichment or (lambda event: not event.get("description"))
    for index, event in enumerate(events):
        if not common.event_in_window(event):
            continue
        if not needs_enrichment(event):
            continue
        link = (event.get("link") or "").strip()
        remaining = deadline - time.monotonic()
        if link and link not in html_by_link and link not in failed_links and remaining < 3.0:
            result = getattr(common._SOURCE_CONTEXT, "result", None)
            if result is not None:
                result.detail_deadline_skipped_event_count += 1
        if link and link not in html_by_link and link not in failed_links and remaining >= 3.0:
            try:
                request_timeout = (
                    float(timeout) if remaining >= float(timeout) * 2
                    else max(1.0, remaining / 3.0)
                )
                with http._optional_detail_request(link):
                    html_by_link[link] = detail_fetcher(link) if detail_fetcher else common.fetch_detail_url(
                        link,
                        cache_namespace=cache_namespace,
                        timeout=request_timeout,
                    )
            except Exception as exc:
                failed_links.add(link)
                common.log_source_error(
                    f"{source} detail", exc, error_type="OptionalDetailWarning",
                    source_id=event.get("source_id") or "",
                )
        context = extract_context(html_by_link.get(link, ""), event) if link in html_by_link else {}
        if isinstance(context, str):
            context = {"description": context}
        if merge_context and context:
            merged_event = merge_context(event, context)
            events[index] = merged_event
            event = merged_event  # noqa: PLW2901 - subsequent fields apply to the merged record
        replacement = context.get("description") or fallback(event)
        if len(replacement) > len(event.get("description") or ""):
            event["description"] = replacement
            event["description_source"] = common.description_source_for(replacement)
        if context.get("description_html"):
            event["description_html"] = context["description_html"]
        if not event.get("venue") and context.get("venue"):
            event["venue"] = context["venue"]
        if source_address_wins(event, str(context.get("venue_address") or "")):
            event["venue_address"] = context["venue_address"]
    return events


def parse_dt(text: str) -> datetime | None:
    return common.parse_date(clean(text))


def with_time(dt: datetime | None, text: str) -> datetime | None:
    if not dt:
        return None
    normalized = time_text(text)
    m = re.match(r"(\d{1,2}):(\d{2})", normalized)
    return dt.replace(hour=int(m.group(1)), minute=int(m.group(2))) if m else dt


def date_for_window(day: int, month: int) -> datetime | None:
    """Resolve a yearless date through the shared rollover/grace policy."""
    resolution = resolve_yearless_date(day, month, common.runtime_window().start)
    return resolution.value if resolution else None


def time_text(text: str) -> str:
    """Return the first shared-normalizable time or range from source text."""
    text = text or ""
    beginning = re.search(r"\bbeginn\b(.+)", text, re.I)
    search_texts = [beginning.group(1), text] if beginning else [text]
    for search_text in search_texts:
        normalized = _first_normalized_time(search_text)
        if normalized:
            return normalized
    return common.normalize_time_fields(text)[0]


def _first_normalized_time(text: str) -> str:
    """Extract one strict clock value without mistaking a date for a time."""
    candidates = re.finditer(
        r"(?<![\d.])(?:ab\s+)?\d{1,2}(?:[.:]\d{2})?\s*(?:uhr)?"
        r"(?:\s*(?:bis|[-–—])\s*\d{1,2}(?:[.:]\d{2})?\s*(?:uhr)?)?(?![\d.])",
        text,
        re.I,
    )
    for match in candidates:
        candidate = match.group(0).strip()
        if ":" not in candidate and "uhr" not in candidate.casefold():
            continue
        normalized, _note = common.normalize_time_fields(candidate)
        if normalized:
            return normalized
    return ""


def city_from_text(text: str, default_city: str) -> str:
    return common.guess_city_from_text(text) or default_city


def vivenu_seller_events(html: str) -> list[dict]:
    """Event records embedded by vivenu ticket shops in the Next.js page payload."""
    match = re.search(r'<script[^>]+id=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>', html or "", re.S | re.I)
    if not match:
        return []
    try:
        items = json.loads(match.group(1))["props"]["pageProps"]["sellerPage"]["events"]
    except (KeyError, TypeError, ValueError):
        return []
    return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []


def dedupe(events: list) -> list:
    return dedupe_occurrences(events)


def dedupe_occurrences(events: list) -> list:
    """Remove repeated records without collapsing distinct same-day shows."""
    seen, out = set(), []
    for event in events:
        key = (
            event.get("source", ""),
            event.get("title", "").casefold(),
            event.get("start_at") or (event.get("date", ""), event.get("time", "")),
            event.get("venue", "").casefold(),
            event.get("city", "").casefold(),
        )
        if key not in seen:
            seen.add(key)
            out.append(event)
    return out


def title_from_href(href: str) -> str:
    slug = urllib.parse.urlparse(unescape(href or "")).path.rstrip("/").split("/")[-1]
    slug = re.sub(r"\.(?:html|php)$", "", slug)
    slug = re.sub(r"[-_]+", " ", slug)
    return slug.strip().title()


def range_dates(text: str) -> tuple[datetime | None, datetime | None]:
    text = clean(text)
    compact_range = re.search(
        r"(?<![\d.])(\d{1,2})\.\s*[-–—]\s*(\d{1,2})\.(\d{1,2})\.(20\d{2})?",
        text,
    )
    if compact_range:
        start_day, end_day, month, year = compact_range.groups()
        end_text = f"{end_day}.{month}.{year or ''}"
        end = common.parse_date(end_text, reference_date=common.runtime_window().start)
        reference = end or common.runtime_window().start
        start = common.parse_date(
            f"{start_day}.{month}.{year or ''}", reference_date=reference,
        )
        return start, end
    dates = re.findall(r"\d{1,2}\.\d{1,2}\.(?:20\d{2})?", text)
    if not dates:
        return common.parse_date(text), None
    first = dates[0]
    last = dates[-1]
    last_year = re.search(r"(20\d{2})$", last)
    if not re.search(r"20\d{2}$", first) and last_year:
        first = f"{first}{last_year.group(1)}"
    if len(dates) > 1 and not re.search(r"20\d{2}", "".join(dates)):
        end = common.parse_date(last, reference_date=common.runtime_window().start)
        day, month = map(int, re.findall(r"\d+", first)[:2])
        start = yearless_start_before(day, month, end) if end else None
        return (start, end) if start and start < end else (start, None)
    start = common.parse_date(first, reference_date=common.runtime_window().start)
    later_dates = [
        parsed
        for raw in dates[1:]
        if (parsed := common.parse_date(raw, reference_date=start or common.runtime_window().start)) and start and parsed > start
    ]
    end = max(later_dates, default=None)
    return start, end


_META_REFRESH = re.compile(
    r"<meta\b[^>]*http-equiv=[\"']?refresh[\"']?[^>]*content=[\"'][^\"']*?url=([^\"'>\s]+)", re.I,
)


def meta_refresh_target(url: str, html: str) -> str:
    """Return where a publisher's stub page forwards, e.g. after a relaunch."""
    match = _META_REFRESH.search(html or "")
    return urllib.parse.urljoin(url, unescape(match.group(1)).strip()) if match else ""


def fetch_html_events(name: str, url: str, parser: TextParser, timeout: int = 25,
                      *, source_id: str,
                      empty_is_healthy: bool | Callable[[str], bool] = False,
                      fetcher: Callable[..., str] | None = None,
                      page_urls: Iterable[str] | Callable[[str, int], str] | None = None,
                      stop_when: Callable[[str, int], bool] | None = None,
                      max_pages: int = 30) -> list:
    """Fetch one or more HTML pages with uniform metrics and source attribution."""
    if empty_is_healthy is True:
        raise TypeError(
            "empty_is_healthy=True is ambiguous; pass a callable that validates the response"
        )
    endpoints: Iterator[str]
    if callable(page_urls):
        endpoints = (page_urls(url, page) for page in range(1, max_pages + 1))
    elif page_urls is not None:
        endpoints = iter(page_urls)
    else:
        endpoints = iter((url,))

    all_events = []
    for page, endpoint in enumerate(endpoints, 1):
        try:
            html = (fetcher or common.fetch_url)(endpoint, timeout=timeout)
            with common.capture_parser_metrics() as metrics:
                events = parser(html)
            expected_empty = (
                empty_is_healthy(html)
                if callable(empty_is_healthy)
                else empty_is_healthy
            )
            parser_empty = (
                not events
                and metrics["out_of_window_count"] == 0
                and not expected_empty
            )
            moved_to = meta_refresh_target(endpoint, html) if parser_empty else ""
            common._record_endpoint(
                endpoint,
                parser_type="html",
                candidate_count=metrics["candidate_count"],
                out_of_window_count=metrics["out_of_window_count"],
                parsed_event_count=len(events),
                parser_empty=parser_empty,
                # Attributes this empty child inside grouped adapters.
                **({"source_id": source_id} if parser_empty else {}),
                **({"redirected_to": moved_to} if moved_to else {}),
            )
            for event in events:
                if isinstance(event, dict) and not event.get("source_id"):
                    event["source_id"] = source_id
            if parser_empty:
                common.log_source_error(
                    name,
                    ParserEmptyError("parser returned no event records"
                                     + (f"; page redirects to {moved_to}" if moved_to else "")),
                    source_id=source_id,
                )
            all_events.extend(events)
            if stop_when and stop_when(html, page):
                break
        except Exception as exc:
            common.log_source_error(
                name if page == 1 else f"{name} page {page}",
                exc,
                source_id=source_id,
            )
            break
    return all_events
