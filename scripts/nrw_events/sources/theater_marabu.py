"""Official performance calendar for Theater Marabu."""

import re
from collections.abc import Callable
from datetime import datetime

from .. import common
from . import regional_common as rc

_SOURCE = "Theater Marabu"
_CALENDAR = "https://www.theater-marabu.de/kalender/"
_CATEGORY = "theater bühne performance tanz kinder- und jugendtheater"
_TRUST = 1.0
_MONTHS = {
    "JAN": 1, "FEB": 2, "MÄR": 3, "MRZ": 3, "APR": 4, "MAI": 5, "JUN": 6,
    "JUL": 7, "AUG": 8, "SEP": 9, "OKT": 10, "NOV": 11, "DEZ": 12,
}


def _meta_description(html: str) -> str:
    return rc.meta_description(
        html,
        fallback_pattern=r'elementor-widget-text-editor[^>]*>.*?<div[^>]*>(.*?)</div>',
    )


def _detail_description(url: str) -> str:
    return rc.meta_detail_description(
        url, namespace="theater-marabu", source=_SOURCE,
        fallback_pattern=r'elementor-widget-text-editor[^>]*>.*?<div[^>]*>(.*?)</div>',
    )


def _date(block: str) -> datetime | None:
    explicit = re.search(r'data-vorstellung=["\'][^"\']*\|\s*(\d{2}\.\d{2}\.20\d{2})', block, re.I)
    if explicit:
        return common.parse_date(explicit.group(1))
    date = re.search(r'class=["\']spieltermin-datum["\'][^>]*>.*?<span>(\d{1,2})</span>\s*([A-ZÄÖÜ]{3})', block, re.I | re.S)
    if not date:
        return None
    day, month_name = date.groups()
    month = _MONTHS.get(month_name.upper())
    if not month:
        return None
    return rc.date_for_window(int(day), month)


def events_from_html(html: str, detail_fetcher: Callable[[str], str] | None = None) -> list[dict]:
    detail_fetcher = detail_fetcher or _detail_description
    starts = [match.start() for match in re.finditer(r'<li\s+class=["\'][^"\']*spieltermin-item', html, re.I)]
    events = []
    for index, start_pos in enumerate(starts):
        block = html[start_pos:starts[index + 1] if index + 1 < len(starts) else len(html)]
        submeta_match = re.search(r'class=["\']spieltermin-submeta["\'][^>]*>(.*?)</div>', block, re.I | re.S)
        submeta = rc.clean(submeta_match.group(1)) if submeta_match else ""
        if not re.search(r'\bBonn\b|Theater\s+Marabu|Brotfabrik', submeta, re.I):
            continue
        title_match = re.search(
            r'class=["\']spieltermin-title["\'][^>]*>\s*(?:<a[^>]+href=["\']([^"\']+)["\'][^>]*>)?(.*?)(?:</a>)?\s*</div>',
            block, re.I | re.S,
        )
        if not title_match:
            continue
        href, title_html = title_match.groups()
        title = rc.clean(title_html)
        start_dt = _date(block)
        time_match = re.search(r'class=["\']spieltermin-meta["\'][^>]*>.*?(\d{1,2}:\d{2})\s*Uhr', block, re.I | re.S)
        time_text = time_match.group(1) if time_match else ""
        start_dt = rc.with_time(start_dt, time_text)
        if not title or not start_dt:
            continue
        link = rc.abs_url(_CALENDAR, href) if href else _CALENDAR
        description = detail_fetcher(link) if href and common.window_contains(start_dt) else ""
        description_generated = not bool(description)
        venue = "Brotfabrik Bonn" if "brotfabrik" in submeta.casefold() else "Theater Marabu"
        if description:
            description = common.concise_description(
                f"Tanztheater-Performance auf der Bühne. {description}"
            )
        else:
            description = common.factual_event_description(
                title, date_value=start_dt, time_text=time_text, venue=venue, city="Bonn"
            )
        if submeta and submeta.casefold() not in description.casefold():
            description = common.concise_description(f"{description} {submeta}")
        meta = re.search(r'class=["\']spieltermin-meta["\'][^>]*>(.*?)</div>', block, re.I | re.S)
        meta_html = meta.group(1) if meta else ""
        cancellation = re.search(
            r'<span\b[^>]*\bclass=["\']canceled["\'][^>]*>(.*?)</span>',
            meta_html, re.I | re.S,
        )
        if cancellation:
            # make_event also records the cancellation for previously retained occurrences.
            description = f"Veranstaltung: {rc.clean(cancellation.group(1))} {description}"
        event = common.make_event(
            title, start_dt, None, venue, "Bonn", description, link, _SOURCE,
            _CATEGORY, _TRUST, time_text,
            source_id="theater-marabu",
            description_source="generated" if description_generated else "scraped",
            default_category_key="stage",
            category_locked=True,
        )
        if event:
            if re.search(r'<span\b[^>]*class=["\']soldout["\'][^>]*>\s*Ausverkauft[.!]?\s*</span>', meta_html, re.I):
                event["availability"] = "SoldOut"
            age = re.search(r"Altersempfehlung\s+ab\s+(\d{1,2})\s+Jahren?\b", submeta)
            if age:
                event["details"] = {"age": f"ab {age.group(1)} Jahren"}
            events.append(event)
    return rc.dedupe_occurrences(events)


def fetch() -> list[dict]:
    return rc.fetch_html_events(_SOURCE, _CALENDAR, events_from_html, source_id="theater-marabu")
