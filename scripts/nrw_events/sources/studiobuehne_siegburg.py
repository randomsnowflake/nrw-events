"""Official programme of the Studiobühne Siegburg, including its guest performances."""

import re

from .. import dates, detail_cache, event_builder, run_state, text
from ..models import RawEvent
from . import regional_common as rc

_SOURCE = "Studiobühne Siegburg"
_SOURCE_ID = "studiobuehne-siegburg"
_SITE = "https://www.theaterseite.de/"
_PROGRAMME = f"{_SITE}spielplan/"
_HOUSE = ("Studiobühne Siegburg", "Grimmelsgasse 4, 53721 Siegburg")
# The play page's own format label; every other label is a stage format.
_CATEGORIES = {"konzert": "concert", "kino/film": "cinema", "party": "nightlife", "kulturelle bildung": "workshop"}
_SCHEDULE_CHANGE = re.compile(r"abgesagt|entfällt|verschoben", re.I)
_GUEST_VENUE = re.compile(r"(?:Im|In der|In)\s+([^,]+),\s*([^,]*\d[^,]*,\s*\d{5}\s+Siegburg)")


def _section(page: str, heading: str) -> str:
    # The editor wraps some headings in a <span>.
    return rc.first_group(rf"<h2[^>]*>(?:\s|<[^>]+>)*{heading}(?:\s|<[^>]+>)*?</h2>(.*?)(?=<h[23]|<div class=\"facebook\")", page)


def _place(page: str) -> tuple[str, str]:
    """Return the house or the named guest venue; an unreadable page names none."""
    place = rc.clean(_section(page, "Veranstaltungsort"))
    if place.startswith("Unsere Spielstätte") and "Grimmelsgasse 4" in place:
        return _HOUSE
    guest = _GUEST_VENUE.match(place)
    return (guest.group(1), guest.group(2)) if guest else ("", "")


def _detail_page(url: str) -> str:
    try:
        return detail_cache.fetch_detail_url(url, cache_namespace=_SOURCE_ID)
    except Exception as exc:
        run_state.log_source_error(f"{_SOURCE} detail", exc, error_type="OptionalDetailWarning", source_id=_SOURCE_ID)
        return ""


def _regular_price(page: str) -> str:
    """Return the "Normalpreis" row, not the voluntary surplus or reduced tiers listed around it."""
    return rc.clean(rc.first_group(r"<td>\s*Normalpreis\s*</td>\s*<td>.*?</td>\s*<td>\s*(\d+,\d{2}\s*€)", page))


def events_from_html(html: str) -> list[dict]:
    events = []
    pages: dict[str, str] = {}
    bookings: list[tuple[RawEvent, str]] = []
    for row in html.split('<div class="table-row">')[1:]:
        start = dates.parse_date(rc.first_group(r'<time datetime="([^"]+)"', row))
        play = re.search(r'<h3><a href="([^"]+)">(.*?)</a></h3>', row, re.S)
        if not start or not play:
            continue
        title = rc.clean(play.group(2))
        link = rc.abs_url(_SITE, play.group(1))
        if link not in pages and event_builder.window_contains(start):
            pages[link] = _detail_page(link)
        page = pages.get(link, "")
        venue, address = _place(page)
        time_text = start.strftime("%H:%M")
        description = text.concise_description(
            rc.clean_blocks(_section(page, "Beschreibung"))
            or rc.clean(rc.first_group(r'<div class="[^"]*\bdescription">(.*?)</div>', row))
        )
        generated = not description
        if generated:
            description = text.factual_event_description(
                title, date_value=start, time_text=time_text, venue=venue, city="Siegburg",
            )
        status = " ".join(
            rc.clean(rc.first_group(rf'<div class="[^"]*\b{name}\b[^"]*">(.*?)</div>', row))
            for name in ("dates-special", "buttons")
        )
        if change := _SCHEDULE_CHANGE.search(status):
            description = f"Veranstaltung: {change.group(0)} {description}"
        label = rc.clean(rc.first_group(r'<div class="category">(.*?)</div>', page))
        event = event_builder.make_event(
            title, start, None, venue, "Siegburg", description, link, _SOURCE,
            f"theater bühne {label}", 1.0, time_text,
            source_id=_SOURCE_ID,
            description_source="generated" if generated else "scraped",
            default_category_key=_CATEGORIES.get(label.casefold(), "stage"),
            category_locked=True,
        )
        if not event:
            continue
        # "Kinder" in a play's copy must not push the theatre's own programme below the publication floor.
        event["score"] = max(float(event.get("score") or 0), 0.45)
        if address:
            event["venue_address"] = address
        if "Ausverkauft" in status:
            event["availability"] = "SoldOut"
        booking = rc.first_group(r'href="(spielplan/karten/[^"]+)"', row)
        if booking and event_builder.window_contains(start):
            bookings.append((event, rc.abs_url(_SITE, booking)))
        events.append(event)
    # After every play page: an exhausted source budget may cost a price, never a venue.
    for booked, url in bookings:
        if price := _regular_price(_detail_page(url)):
            booked["price"] = price
    return rc.dedupe_occurrences(events)


def fetch() -> list[dict]:
    return rc.fetch_html_events(
        _SOURCE, _PROGRAMME, events_from_html, source_id=_SOURCE_ID,
        # Between seasons the listing stays without dates; dates without rows mean new markup.
        empty_is_healthy=lambda html: 'class="theater listing"' in html and "<time" not in html,
    )
