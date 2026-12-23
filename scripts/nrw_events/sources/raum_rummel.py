"""Indoor second-hand markets of Raum & Rummel in Köln, from the organizer's own pages.

The organizer's Bonn dates in the Brückenforum already come from the venue itself.
"""

import re
from datetime import datetime

from .. import dates, event_builder
from . import regional_common as rc
from .fixed_markets import FixedMarketSpec, MarketOccurrence, events_from_occurrences

_SOURCE = "Raum & Rummel"
_SOURCE_ID = "raum-rummel"
_GIRLS = "Secondhand-Mode, Schmuck und Accessoires aus privaten Kleiderschränken. Der Markt findet in der Halle statt."
_NIGHT = "Nachtmarkt in der Halle mit Vintage und Fundstücken, Design und Handgemachtem, Essen und Livemusik."


def _spec(title: str, venue: str, url: str, description: str) -> FixedMarketSpec:
    return FixedMarketSpec(
        title=title, venue=venue, city="Köln", source=_SOURCE, source_id=_SOURCE_ID,
        url=url, trust=1.0, description=description, category_hint="flohmarkt second hand markt",
    )


# The page must still name the hall; the address belongs to the hall, not to the date list.
_MARKETS = (
    (_spec("Mädelsflohmarkt Köln-Kalk", "Abenteuerhallen Kalk, Christian-Sünner-Straße 8",
           "https://maedelsflohmarkt.de/standort/koeln-kalk/", _GIRLS), "Abenteuerhallen Kalk"),
    (_spec("Mädelsflohmarkt Köln-Ehrenfeld", "Pattenhalle, Christianstraße 82",
           "https://maedelsflohmarkt.de/standort/koeln-ehrenfeld/", _GIRLS), "Pattenhalle Ehrenfeld"),
    (_spec("Moonlight Market Köln", "Pattenhalle, Christianstraße 82",
           "https://moonlightmarket-koeln.de/", _NIGHT), "Pattenhalle Köln Ehrenfeld"),
)
_DATES = (
    re.compile(r'class="ssec-title">\s*(\d{1,2}\.\s*\w+\s+20\d{2})\s*<'),
    re.compile(r"Nächster Termin\s*</span>.*?>\s*\w+,\s*(\d{1,2}\.\s*\w+\s+20\d{2})\s*<", re.S),
)
_HOURS = re.compile(r"\b(\d{1,2})\s*[-–]\s*(\d{1,2})\s*Uhr")
_FEE = re.compile(r"(?:Eintritt\s*(\d+)\s*€|(\d+)\s*€\s*Eintritt)")


def events_from_page(html: str, spec: FixedMarketSpec, hall: str) -> list:
    text = rc.clean(html)
    hours = _HOURS.search(text)
    if hall not in text or not hours:
        raise rc.ParserEmptyError(f"{spec.title}: hall or opening hours changed")
    opens, closes = map(int, hours.groups())
    days = {day for pattern in _DATES for value in pattern.findall(html) if (day := dates.parse_date(value))}
    if not days and "No events found" not in text:
        raise rc.ParserEmptyError(f"{spec.title}: date list changed")
    events = events_from_occurrences(spec, [
        MarketOccurrence(
            datetime(day.year, day.month, day.day, opens), datetime(day.year, day.month, day.day, closes),
            f"{opens:02d}:00–{closes:02d}:00",
        )
        for day in sorted(days) if event_builder.window_contains(day)
    ])
    if fee := _FEE.search(text):
        for event in events:
            event["price"] = f"{fee[1] or fee[2]} €"
    return events


def fetch() -> list:
    events = []
    for spec, hall in _MARKETS:
        events += rc.fetch_html_events(
            _SOURCE, spec.url, lambda html, spec=spec, hall=hall: events_from_page(html, spec, hall),
            source_id=_SOURCE_ID,
            # The parser raises when the page changes, so no event means no date in the window.
            empty_is_healthy=lambda _html: True,
        )
    return events
