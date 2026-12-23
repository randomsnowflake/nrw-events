"""High-value Bonn venue calendars requested by users."""

import json
import re
from collections.abc import Callable
from datetime import datetime, timedelta

from .. import common, components, http, ical, richtext, run_state
from ..category_taxonomy import CATEGORY_BY_KEY
from ..dates import MONTH_ALL
from ..models import AdmissionDefault
from ..venue_quality import retain_omitted_source_place
from . import regional_common as rc

_KULT41_URL = "https://www.kult41.de/veranstaltungen/programm"
_REPAIR_CAFES_URL = "https://www.repaircafesbonn.de/termine/"
_BROTFABRIK_URL = "https://brotfabrik-bonn.de/"
_BROTFABRIK_EVENTS_API = "https://brotfabrik-bonn.de/wp-content/themes/totochildelementor/alleVer.php"
# The workshop page renders course details client-side from this JSON.
_BILDUNGSWERK_COURSES_API = "https://bildungswerk-brotfabrik.de/wp-content/themes/themify-ultra-child/kursdatenAPI.php"
_VOLKSSTERNWARTE_ICAL = "https://www.volkssternwarte-bonn.de/wordpress/kalender/liste/?ical=1"
_BOTGART_URL = "https://www.botgart.uni-bonn.de/de/ihr-besuch/veranstaltungen"
_VOX_BONA_ICAL = "https://vox-bona.de/kalender/?ical=1"
_BONNER_MUENSTER_URL = "https://www.bonner-muenster.de/musik/"
_RHEIN_IN_FLAMMEN_URL = "https://www.rhein-in-flammen.com/"


def fetch() -> list:
    jobs = []
    for month, year in _months_in_window():
        jobs.append(
            components.Job(
                _KULT41_URL,
                lambda month=month, year=year: rc.fetch_html_events(
                    "KULT41", f"{_KULT41_URL}?mo={month}&yr={year}", events_from_kult41, source_id="kult41"
                ),
            )
        )
        jobs.append(
            components.Job(
                _REPAIR_CAFES_URL,
                lambda month=month, year=year: rc.fetch_html_events(
                    "Repair Cafés Bonn",
                    f"{_REPAIR_CAFES_URL}?time=month&yr={year}&month={month}",
                    events_from_repair_cafes,
                    source_id="repair-cafes-bonn",
                ),
            )
        )
    jobs.extend(
        [
            components.Job(_BROTFABRIK_URL, _fetch_brotfabrik),
            components.Job(_VOLKSSTERNWARTE_ICAL, _fetch_volkssternwarte),
            components.Job(
                _BOTGART_URL,
                lambda: rc.fetch_html_events(
                    "Botanische Gärten Bonn",
                    _BOTGART_URL,
                    lambda html: events_from_botgart(
                        html,
                        detail_fetcher=lambda url: common.fetch_detail_url(
                            url, cache_namespace="botanische-gaerten-bonn", timeout=20
                        ),
                    ),
                    source_id="botanische-gaerten-bonn",
                ),
            ),
            components.Job(_VOX_BONA_ICAL, _fetch_vox_bona),
            components.Job(_BONNER_MUENSTER_URL, _fetch_bonner_muenster),
            components.Job(
                _RHEIN_IN_FLAMMEN_URL,
                lambda: rc.fetch_html_events(
                    "Rhein in Flammen Bonn",
                    _RHEIN_IN_FLAMMEN_URL,
                    events_from_rhein_in_flammen,
                    source_id="rhein-in-flammen-bonn",
                    empty_is_healthy=lambda html: (
                        common.runtime_window().end.year < 2028
                        and '<a href="/bonn/bonn.html">Bonn<small> - 2028</small></a>' in html
                        and "2027 in Bonn:" in html
                        and "Rhein in Flammen in der Bundesstadt eine einjährige Pause ein. Ab 2028" in html
                        and html.rstrip().endswith("</html>")
                    ),
                ),
            ),
        ]
    )
    return rc.dedupe(components.run(jobs))


def events_from_kult41(html: str) -> list:
    events = []
    # mo/yr selects the sidebar calendar; the main lists can skip that month.
    block_start = r'<div class="(?:em-event em-item\b|em-cal-event-content em em-event em-item\b)[^"]*"'
    for segment in re.findall(rf'{block_start}.*?(?={block_start}|\Z)', html, re.S | re.I):
        block = segment
        grid_card = '<div class="k41-grid-kopf">' in block
        if grid_card:
            # Grid cards lack the description delimiter and the last block includes the sidebar.
            depth = 0
            for tag in re.finditer(r'</?div\b[^>]*>', block, re.I):
                depth += -1 if tag.group().startswith("</") else 1
                if depth == 0:
                    block = block[:tag.end()]
                    break
        metadata = block.split('<div class="em-item-desc">', 1)[0]
        title = re.search(
            r'<(?:h3|div) class="em-item-title(?: em-event-title)?">\s*<a href="([^"]+)">(.*?)</a>\s*</(?:h3|div)>',
            block, re.S | re.I,
        )
        date = re.search(r'class="[^"]*em-event-date[^"]*".*?</span>\s*([^<]+)</div>', block, re.S | re.I)
        time = re.search(r'class="[^"]*em-event-time[^"]*".*?em-icon-clock.*?</span>\s*([^<]+)</div>', block, re.S | re.I)
        # The programme grid puts the date, start time and tags above the title.
        if grid_card:
            date = re.search(r'<span class="k41-grid-datum">\s*([^<]+)</span>', metadata, re.I)
            time = re.search(r'<span class="k41-grid-zeit">\s*([^<]+)</span>', metadata, re.I)
        desc = re.search(r'<div class="em-item-desc">\s*(.*?)\s*</div>', block, re.S | re.I)
        taxonomy = r"(?:categories|tags)" if grid_card else "categories"
        cats = " ".join(rc.clean(cat) for cat in re.findall(
            rf'events/{taxonomy}/[^"]+">(.*?)</a>', metadata, re.S | re.I,
        ))
        price = _match_clean(r'em-icon-ticket.*?</span>\s*([^<]+)</div>', block)
        if not (title and date):
            continue
        title_text = rc.clean(title.group(2)).strip(' "“”')
        if re.search(r"offenes büro|veranstalter\*?in werden", title_text, re.I):
            continue
        start = rc.with_time(_parse_short_date(date.group(1)), time.group(1) if time else "")
        end = _with_end_time(start, time.group(1) if time else "")
        ev = common.make_event(
            title_text,
            start,
            end or start,
            "KULT41",
            "Bonn",
            rc.clean(desc.group(1) if desc else ""),
            title.group(1),
            "KULT41",
            f"kult41 {cats} konzert theater kunst kultur community spiele",
            0.92,
            # KULT41's own "Konzert" tag outranks "zum Tanzen" in band blurbs.
            default_category_key="concert" if re.search(r"\bkonzert\b", cats, re.I) else "",
            category_locked=bool(re.search(r"\bkonzert\b", cats, re.I)),
        )
        if ev:
            ev["price"] = _clean_price(price)
            events.append(ev)
    return events


def events_from_repair_cafes(html: str) -> list:
    events = []
    for article in re.findall(r"<article[^>]+calendar-event\b.*?</article>", html, re.S | re.I):
        classes = _match_text(r"\sclass=['\"]([^'\"]*)['\"]", article.split(">", 1)[0])
        if "mc_primary_intern" in classes.split():
            continue
        title = re.search(r"<h3[^>]*class=['\"]event-title summary['\"][^>]*>.*?<button[^>]*>(.*?)</button>", article, re.S | re.I)
        if not title:
            title = re.search(r"<h3[^>]*class=['\"]event-title summary['\"][^>]*>(.*?)</h3>", article, re.S | re.I)
        if not title:
            continue
        title_text = rc.clean(
            _match_text(r"data-modal-title=['\"]([^'\"]+)['\"]", article)
            or _match_text(r"aria-label=['\"]Weiterlesen:\s*([^'\"]+)['\"]", article)
            or title.group(1)
        )
        if re.search(r"\bfirmen\b|monats-?treffen|arbeitsgemeinschaft", title_text, re.I):
            continue
        start_raw = _match_text(r"class=['\"]value-title['\"][^>]+datetime=['\"]([^'\"]+)['\"]", article)
        end_raw = _match_text(r"class=['\"]end-time dtend['\"][\s\S]*?datetime=['\"]([^'\"]+)['\"]", article)
        # My Calendar emits local wall clocks with malformed (+7200:00) or
        # stale summer offsets. Resolve Berlin's offset from the occurrence day.
        start = common.parse_iso_date(start_raw[:19])
        if not start:
            continue
        venue = _match_clean(r"class=['\"]location-label['\"][\s\S]*?<span[^>]*></span>\s*(.*?)</a>", article)
        if not venue:
            venue = _match_clean(r"Karte<span[^>]*>\s*(.*?)</span>", article)
        # The Repair-Café cards write "Hier kannst Du:" followed by a real list.
        # Keep the raw fragment so the bullets survive as bullets.
        desc_html = rc.first_group(
            r"<div class=['\"]longdesc description['\"]>(.*?)</div>\s*<div class=['\"]mc-location", article)
        desc = rc.clean_blocks(desc_html)
        link = _match_text(r"class=['\"]mc-details['\"]><a[^>]+href=['\"]([^'\"]+)['\"]", article) or _REPAIR_CAFES_URL
        coords = _coords_from_google_maps(article)
        ev = common.make_event(
            title_text,
            start,
            common.parse_iso_date(end_raw[:19]),
            venue,
            "Bonn",
            desc,
            link,
            "Repair Cafés Bonn",
            "repair café reparatur offene werkstatt nachhaltigkeit fahrrad nähen",
            0.9,
            coords=coords,
            admission=AdmissionDefault.FREE_BY_NATURE,
        )
        if ev:
            ev["description_html"] = richtext.sanitize_rich_text(desc_html)
            events.append(ev)
    return events


def events_from_brotfabrik(html: str) -> list:
    text = rc.clean(html)
    events = []
    pattern = re.compile(
        r"(?P<prefix>[A-ZÄÖÜa-zäöüß0-9][^|]{5,160}?)\s*\|\s*"
        r"(?P<time>\d{1,2}:\d{2})\s*Uhr\s*"
        r"(?P<date>\d{1,2}\.\d{1,2}\.20\d{2})"
    )
    for match in pattern.finditer(text):
        title, category = _split_brotfabrik_prefix(match.group("prefix"))
        if re.search(r"^(heute|aktuelles programm|kontaktimprovisation /)$", title, re.I):
            continue
        start = rc.with_time(common.parse_date(match.group("date")), match.group("time"))
        ev = common.make_event(
            title,
            start,
            start,
            "Brotfabrik Bonn",
            "Bonn",
            category,
            _BROTFABRIK_URL + "#programm",
            "Brotfabrik Bonn",
            f"brotfabrik {category} theater kultur konzert",
            0.82,
        )
        if ev:
            events.append(ev)
    return events


def _brotfabrik_explicit_place(description: str) -> str:
    """The API's Klima department uses `g`; only explicit copy can replace it."""
    text = rc.clean_blocks(description)
    labelled = re.search(
        r"(?:^|\n)\s*(?:Wo[?:]|Treffpunkt(?:\s*\|\s*Meeting Point)?\s*:)\s*"
        r"([^\n]+(?:\n(?!\s*\n)[^\n]+)*)", text, re.I,
    )
    if labelled:
        lines = [line.strip() for line in text[labelled.start(1):].splitlines() if line.strip()]
        parts = [lines[0]]
        for line in lines[1:4]:
            if re.fullmatch(r"(?:[^:]{1,80}(?:straße|str\.|weg|gasse|platz)\s*\d+[a-z]?|\d{5}\s+[^:]+|Bonn,?\s*\d{5})", line, re.I):
                parts.append(line)
            else:
                break
        return ", ".join(parts)
    # These source phrases name the building, not the organization or a link.
    place = re.search(r"\b(?:in der|im Studio \d+ der)\s+Brotfabrik\b", text, re.I)
    return "Brotfabrik Bonn" if place else ""


def _has_text(html: str) -> bool:
    return bool(rc.clean(html))


def _brotfabrik_course_description(course: dict, courses: list) -> str:
    """Compose course copy from the Bildungswerk course API record."""
    text = course.get("KTEXT") or ""
    if not _has_text(text):
        # Parallel levels of one course share a description; only one carries it.
        title = (course.get("KTITEL") or "").strip()
        text = next((c.get("KTEXT") or "" for c in courses
                     if (c.get("KTITEL") or "").strip() == title and _has_text(c.get("KTEXT") or "")), "")
    parts = [rc.clean_blocks(text)] if _has_text(text) else []
    if (course.get("KUTITEL") or "").strip():
        parts.insert(0, rc.clean(course["KUTITEL"]) + ".")
    facts = []
    if str(course.get("Anzahl") or "0") not in ("", "0"):
        facts.append(f"{course['Anzahl']} Termine")
    if (course.get("KLEITER") or "").strip():
        facts.append(f"Kursleitung: {rc.clean(course['KLEITER'])}")
    if str(course.get("Price") or "") not in ("", "0"):
        price = f"Kursgebühr {course['Price']} Euro"
        if str(course.get("Price_R") or "") not in ("", "0"):
            price += f", ermäßigt {course['Price_R']} Euro"
        facts.append(price)
    if facts:
        parts.append(". ".join(facts) + ".")
    leader = course.get("KLEITER_TEXT") or ""
    if _has_text(leader):
        parts.append(rc.clean_blocks(leader))
    return "\n\n".join(parts)


def _brotfabrik_detail_fetcher() -> Callable[[str], str]:
    """Copy for API rows without a description from the Bildungswerk course API."""
    cache: dict[str, list] = {}

    def fetch_detail(url: str) -> str:
        idt = re.search(r"bildungswerk-brotfabrik\.de/workshops/\?IDT=(\d+)", url or "")
        if idt:
            if "courses" not in cache:
                try:
                    cache["courses"] = json.loads(common.fetch_url(
                        _BILDUNGSWERK_COURSES_API, timeout=30, accept="application/json,*/*;q=0.8",
                        sec_fetch_mode="cors", sec_fetch_dest="empty",
                        headers={"Referer": "https://bildungswerk-brotfabrik.de/workshops/"},
                    ))
                except Exception as exc:
                    common.log_source_error("Bildungswerk Brotfabrik Kurse", exc)
                    cache["courses"] = []
            courses = cache["courses"] if isinstance(cache["courses"], list) else []
            course = next((c for c in courses if str(c.get("IDD_ext")) == idt.group(1)), None)
            return _brotfabrik_course_description(course, courses) if course else ""
        return ""

    return fetch_detail


def events_from_brotfabrik_items(items: list, detail_fetcher: Callable[[str], str] | None = None) -> list:
    events = []
    for raw_item in items if isinstance(items, list) else []:
        item = raw_item
        # Theater Marabu's own calendar is the authoritative source; this API keeps stale Marabu links.
        if (item.get("Gewerk") or "").strip().casefold() == "marabu":
            continue
        if detail_fetcher and not _has_text(item.get("Beschreibung") or "") and item.get("Url"):
            item = {**item, "Beschreibung": detail_fetcher(item["Url"])}
        title = (item.get("Titel") or "").strip()
        start = common.parse_iso_date(item.get("Datum") or "")
        start = rc.with_time(start, item.get("Uhrzeit") or "")
        end = None
        if item.get("Datumbis") and item.get("Datumbis") != "0000-00-00":
            end = common.parse_iso_date(item.get("Datumbis"))
        end = rc.with_time(end, item.get("Uhrzeit") or "") if end else start
        gewerk = (item.get("Gewerk") or "Programm").strip()
        explicit_category = {
            "theater": "stage",
            "kino": "cinema",
            "tanz": "stage",
            "musik": "concert",
        }.get(gewerk.casefold(), "")
        ort = (item.get("Ort") or "").strip()
        # The Klima department stores `g` instead of a place. Recover labelled
        # copy first so make_event never treats the fragment as a venue.
        venue = (
            _brotfabrik_explicit_place(item.get("Beschreibung") or "")
            if ort == "g"
            else (ort or "Brotfabrik Bonn")
        )
        verified_repair_cafe = (
            ort == "g" and not venue and title.casefold() == "repair café in der brotfabrik"
            and re.split(r"[?#]", item.get("Url") or "", maxsplit=1)[0] == "https://klimaviertel-beuel.de/termine/"
        )
        if verified_repair_cafe:
            venue = "Brotfabrik Bonn, Studio 6"
        ev = common.make_event(
            title,
            start,
            end,
            venue,
            "Bonn",
            item.get("Beschreibung") or "",
            item.get("Url") or _BROTFABRIK_URL + "#programm",
            "Brotfabrik Bonn",
            f"brotfabrik {gewerk}",
            0.86,
            default_category_key=explicit_category,
            category_locked=bool(explicit_category),
        )
        if ev:
            if ort == "g":
                retain_omitted_source_place(ev, ort)
            if verified_repair_cafe:
                ev["venue_address"] = "Kreuzstraße 16, 53225 Bonn"
            events.append(ev)
    return events


def _botgart_detail_description(html: str) -> str:
    description = re.search(
        r'<div[^>]+id=["\']event-description["\'][^>]*>(.*?)</div>',
        html or "",
        re.S | re.I,
    )
    if description:
        return common.concise_description(rc.clean(description.group(1)), max_chars=360)
    metadata = re.search(
        r'<meta[^>]+(?:name|property)=["\'](?:description|og:description)["\'][^>]+'
        r'content=["\']([^"\']+)',
        html or "",
        re.S | re.I,
    )
    return common.concise_description(
        rc.clean(metadata.group(1) if metadata else ""), max_chars=360)


def _botgart_fallback_description(title: str, kind: str, start: datetime | None) -> str:
    schedule = f" am {start:%d.%m.%Y}" if start else ""
    if start and start.strftime("%H:%M") != "00:00":
        schedule += f" um {start:%H:%M} Uhr"
    category = f" aus dem Bereich „{kind}“" if kind else ""
    return (
        f"Die Veranstaltung „{title}“{category} findet{schedule} "
        "in den Botanischen Gärten Bonn statt."
    )


def events_from_botgart(html: str, detail_fetcher: Callable[[str], str] | None = None) -> list:
    events = []
    for href, body in re.findall(r'<a[^>]+href="([^"]+/de/ihr-besuch/veranstaltungen/[^"]+)"[^>]*>(.*?)</a>', html, re.S | re.I):
        text = rc.clean(body)
        match = re.search(
            r"^(?P<kind>[A-Za-zÄÖÜäöüß]+)\s+"
            r"(?:(?:Mo|Di|Mi|Do|Fr|Sa|So|Montag|Dienstag|Mittwoch|Donnerstag|Freitag|Samstag|Sonntag),?\s+)?"
            r"(?P<date>\d{1,2}\.\d{1,2}\.20\d{2})\s+"
            r"(?P<time>\d{1,2}:\d{2})\s+Uhr\s+"
            r"(?P<title>.+)$",
            text,
            re.I,
        )
        if not match:
            continue
        start = rc.with_time(common.parse_date(match.group("date")), match.group("time"))
        title = match.group("title")
        kind = match.group("kind")
        link = rc.abs_url("https://www.botgart.uni-bonn.de", href)
        fallback = _botgart_fallback_description(title, kind, start)
        description = ""
        if detail_fetcher and common.window_contains(start):
            try:
                description = _botgart_detail_description(detail_fetcher(link))
            except Exception as exc:
                common.log_source_error("Botanische Gärten Bonn detail", exc)
        ev = common.make_event(
            title,
            start,
            start,
            "Botanische Gärten Bonn",
            "Bonn",
            description or fallback,
            link,
            "Botanische Gärten Bonn",
            f"botanische gärten bonn {kind} natur führung exkursion vortrag",
            0.9,
        )
        if ev:
            events.append(ev)
    return events


def events_from_bonner_muenster(html: str) -> list:
    events = []
    for block in re.findall(r'<li class="list-entry teaser-tile.*?</li>', html, re.S | re.I):
        href = _match_text(r'<a href="([^"]*/detail/[^"]+)"', block)
        title = _match_clean(r'<h[1-6][^>]*class="[^"]*headline[^"]*"[^>]*>(.*?)</h[1-6]>', block)
        if not title:
            title = _match_clean(r'<a[^>]+href="[^"]*/detail/[^"]+"[^>]*>([^<]*?:[^<]+)</a>', block)
        date_text = _match_clean(
            r'((?:Mo|Di|Mi|Do|Fr|Sa|So)\.\s+\d{1,2}\.\s+[A-Za-zÄÖÜäöüß]+\.?\s+20\d{2}\s+\d{1,2}:\d{2}\s*-\s*\d{1,2}:\d{2})',
            block,
        )
        if not (title and date_text):
            continue
        venue, title_text = _split_muenster_title(title)
        start, end = _parse_muenster_datetime(date_text)
        if not start:
            continue
        ev = common.make_event(
            title_text,
            start,
            end or start,
            venue or "Bonner Münster",
            "Bonn",
            date_text,
            rc.abs_url("https://www.bonner-muenster.de", href),
            "Bonner Münster Musik",
            "bonner münster kirchenmusik orgel konzert chor klassik",
            0.9,
        )
        if ev:
            events.append(ev)
    return events


def _fetch_volkssternwarte() -> list:
    try:
        return common.fetch_ical(
            _VOLKSSTERNWARTE_ICAL,
            "Volkssternwarte Bonn",
            "Bonn",
            "volkssternwarte astronomie vortrag sternenhimmel wissenschaft",
            0.92,
        )
    except Exception as e:
        common.log_source_error("Volkssternwarte Bonn", e)
        return []


def _brotfabrik_theatre_schedule(body: str, event: dict) -> dict:
    # The detail heading is the authoritative clock range only when its date
    # and entry time agree with the API occurrence. Never reinterpret a
    # multi-date programme, an existing end, or a conflicting start time.
    if event.get("end_at") or event.get("daily_schedule") or event.get("all_day"):
        return {}
    if event.get("start_date") != event.get("end_date"):
        return {}
    headings = [rc.clean(block) for block in re.findall(r"<h[1-6]\b[^>]*>(.*?)</h[1-6]>", body, re.I | re.S)]
    matches = [match for heading in headings if (match := re.fullmatch(
        r"(\d{1,2}\.\s+[A-Za-zäöüÄÖÜ]+\s+20\d{2})\s+"
        r"Einlass:\s*(\d{1,2})[.:](\d{2})\s*Uhr\s+Ende:\s*(\d{1,2})[.:](\d{2})\s*Uhr",
        heading, re.I,
    ))]
    if len(matches) != 1:
        return {}
    date_text, start_h, start_m, end_h, end_m = matches[0].groups()
    day = common.parse_date(date_text)
    if not day:
        return {}
    try:
        start = day.replace(hour=int(start_h), minute=int(start_m), tzinfo=common.LOCAL_TIMEZONE)
        end = day.replace(hour=int(end_h), minute=int(end_m), tzinfo=common.LOCAL_TIMEZONE)
    except ValueError:
        return {}
    start_clock = start.strftime("%H:%M")
    if (
        event.get("start_at") != start.isoformat(timespec="minutes")
        or event.get("start_date") != day.date().isoformat()
        or event.get("time") != start_clock
        or end == start
    ):
        return {}
    if end < start:
        end += timedelta(days=1)
    return {
        "time": f"{start_clock}–{end:%H:%M}",
        "end_date": end.date().isoformat(),
        "end_at": end.isoformat(timespec="minutes"),
    }


def _brotfabrik_theatre_context(html: str, event: dict) -> dict:
    # The centre's API names the department (Theater). The theatre's own
    # event page labels the actual format and prints a compact price line.
    content = re.search(r'<div\b[^>]*\bclass="[^"]*\bentry-content\b[^"]*"[^>]*>(.*?)<footer\b', html, re.I | re.S)
    if not content:
        return {}
    body = content.group(1)
    schedule = _brotfabrik_theatre_schedule(body, event)
    paragraphs = [rc.clean(block) for block in re.findall(r"<p\b[^>]*>(.*?)</p>", body, re.I | re.S)]
    if "Konzert" not in paragraphs:
        return {"schedule": schedule, "description": rc.clean_blocks(body)} if schedule else {}
    for paragraph in paragraphs:
        if not re.fullmatch(r"\d+,-(?:\s*\([^)]*\))?(?:\s*,\s*\d+,-(?:\s*\([^)]*\))?)*", paragraph):
            continue
        tickets = re.findall(r"(\d+),-(?:\s*\(([^)]*)\))?", paragraph)
        rates = sorted(tickets, key=lambda ticket: bool(ticket[1]))
        price = ", ".join(f"{amount} € ({label})" if label else f"{amount} €" for amount, label in rates)
        break
    else:
        price = ""
    return {"category_key": "concert", "price": price, "description": rc.clean_blocks(body), "schedule": schedule}


def _brotfabrik_concert_facts(event: dict, context: dict) -> dict:
    corrected = {**event, **context.get("schedule", {})}
    if not context.get("category_key"):
        return corrected
    category = CATEGORY_BY_KEY[context["category_key"]]
    corrected.update({
        "category_key": category["key"],
        "category_label": category["label"],
        "category_locked": True,
        "category_confidence": 1.0,
        "category_reason": "source:brotfabrik-theatre-programme",
    })
    if context.get("price"):
        corrected.update(price=context["price"], admission_basis="explicit")
    return corrected


def _brotfabrik_needs_theatre_details(event: dict) -> bool:
    return (
        event.get("link", "").startswith("https://www.brotfabrik-theater.de/")
        and event.get("category_key") == "stage"
        and (event.get("description") or "").casefold().rstrip(".") == "infos und tickets auf der theater seite"
    )


def _fetch_brotfabrik() -> list:
    try:
        items = json.loads(common.fetch_url(
            _BROTFABRIK_EVENTS_API,
            timeout=20,
            accept="application/json,*/*;q=0.8",
            sec_fetch_mode="cors",
            sec_fetch_dest="empty",
            headers={"Referer": _BROTFABRIK_URL},
        ))
        events = events_from_brotfabrik_items(items, detail_fetcher=_brotfabrik_detail_fetcher())
        if events:
            return rc.enrich_descriptions(
                events,
                source="Brotfabrik Bühne",
                cache_namespace="brotfabrik-theatre-programme",
                extract_context=_brotfabrik_theatre_context,
                fallback=lambda event: event.get("description", ""),
                needs_enrichment=_brotfabrik_needs_theatre_details,
                merge_context=_brotfabrik_concert_facts,
                timeout=8,
            )
    except Exception as e:
        common.log_source_error("Brotfabrik Bonn API", e)
    return rc.fetch_html_events("Brotfabrik Bonn", _BROTFABRIK_URL, events_from_brotfabrik, source_id="brotfabrik-bonn")


def _vox_bona_list_is_empty() -> bool:
    # Tribe serves zero bytes for an empty export. Require the current
    # upcoming list to agree; it also displays cards for *past* concerts.
    url = _VOX_BONA_ICAL.split("?")[0]
    try:
        html = common.fetch_url(url, timeout=15)
    finally:
        http._record_endpoint(url, source_id="vox-bona")
    views = re.findall(r'<script data-js="tribe-events-view-data" type="application/json">(.*?)</script>', html, re.S)
    if len(views) != 1 or "</html>" not in html or "tribe-events-calendar-list__event" in html:
        return False
    view = json.loads(views[0])
    return (
        view.get("slug") == "list" and view.get("url") == url + "liste/"
        and view.get("today") == common.runtime_window().start.strftime("%Y-%m-%d 00:00:00")
        and view.get("events") == [] and view.get("next_url") == ""
        and view.get("messages", {}).get("notice") == ["Es sind keine anstehenden Veranstaltungen vorhanden."]
    )


def _fetch_vox_bona() -> list:
    source_id = "vox-bona"
    try:
        events = ical.fetch_ical(
            _VOX_BONA_ICAL,
            "Vox Bona",
            "",
            "vox bona chor kirchenmusik klassik konzert",
            0.9,
            source_id=source_id,
            city_resolver=_vox_bona_city,
        )
        # A filtered tour date can leave no rows without a parser failure.
        result = getattr(run_state._SOURCE_CONTEXT, "result", None)
        endpoint = result.endpoints.get(_VOX_BONA_ICAL, {}) if result is not None else {}
        if endpoint.get("parser_empty"):
            if endpoint.get("status") != 200 or endpoint.get("bytes") != 0 or not _vox_bona_list_is_empty():
                raise rc.ParserEmptyError("no VEVENT blocks in Vox Bona calendar")
            http._record_endpoint(_VOX_BONA_ICAL, parser_empty=False, empty_confirmed_by_listing=True)
        return events
    except Exception as e:
        run_state.log_source_error("Vox Bona", e, source_id=source_id)
        return []
    finally:
        http._record_endpoint(_VOX_BONA_ICAL, source_id=source_id)


def _fetch_bonner_muenster() -> list:
    events = []
    urls = [_BONNER_MUENSTER_URL] + [
        f"https://www.bonner-muenster.de/musik/index.html?reloaded&sort=date_asc&page={page}"
        for page in range(2, 7)
    ]
    for url in urls:
        try:
            page_events = events_from_bonner_muenster(common.fetch_url(url, timeout=25))
        except Exception as e:
            common.log_source_error("Bonner Münster Musik", e)
            continue
        if url != _BONNER_MUENSTER_URL and not page_events:
            break
        events.extend(page_events)
    return rc.dedupe(events)


def _parse_short_date(value: str) -> datetime | None:
    match = re.search(r"(\d{1,2})\.(\d{1,2})\.(\d{2,4})", value or "")
    if not match:
        return None
    day, month, year = match.groups()
    normalized_year = f"20{year}" if len(year) == 2 else year
    return common.parse_date(f"{day}.{month}.{normalized_year}")


def _with_end_time(start: datetime | None, text: str) -> datetime | None:
    if not start:
        return None
    times = re.findall(r"(\d{1,2}):(\d{2})", text or "")
    if len(times) < 2:
        return start
    hour, minute = (int(part) for part in times[1])
    return start.replace(hour=hour, minute=minute)


def _split_brotfabrik_prefix(prefix: str) -> tuple[str, str]:
    prefix = rc.clean(prefix)
    categories = (
        "Hofkultur", "Theater", "Kino", "Bib", "Kulturkneipe", "Tanz", "Konzert",
        "Ausstellung", "Workshop", "Performance",
    )
    for category in categories:
        suffix = f" {category}"
        if prefix.endswith(suffix):
            return prefix[:-len(suffix)].strip(" -"), category
    parts = prefix.rsplit(" ", 1)
    if len(parts) == 2:
        return parts[0].strip(" -"), parts[1]
    return prefix, "Programm"


def _months_in_window() -> list[tuple[int, int]]:
    months = []
    cursor = datetime(common.runtime_window().start.year, common.runtime_window().start.month, 1)
    end = datetime(common.runtime_window().end.year, common.runtime_window().end.month, 1)
    while cursor <= end:
        months.append((cursor.month, cursor.year))
        year = cursor.year + (1 if cursor.month == 12 else 0)
        month = 1 if cursor.month == 12 else cursor.month + 1
        cursor = datetime(year, month, 1)
    return months


def _parse_muenster_datetime(text: str) -> tuple[datetime | None, datetime | None]:
    match = re.search(
        r"(\d{1,2})\.\s*([A-Za-zÄÖÜäöüß]+)\.?\s*(20\d{2})\s+"
        r"(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})",
        text or "",
    )
    if not match:
        return None, None
    day, month_name, year, sh, sm, eh, em = match.groups()
    month = MONTH_ALL.get(month_name.lower().rstrip("."))
    if not month:
        return None, None
    start = datetime(int(year), month, int(day), int(sh), int(sm))
    end = datetime(int(year), month, int(day), int(eh), int(em))
    return start, end


def _split_muenster_title(text: str) -> tuple[str, str]:
    text = rc.clean(text)
    if " : " not in text:
        return "Bonner Münster", text
    venue, title = text.split(" : ", 1)
    return venue.strip(), title.strip()


def _vox_bona_city(location: str) -> str:
    text = (location or "").lower()
    if "bonn" in text:
        return "Bonn"
    if "köln" in text or "koeln" in text:
        return "Köln"
    return ""


def _coords_from_google_maps(text: str) -> tuple[float, float] | None:
    match = re.search(r"daddr=([0-9.]+)N,([0-9.]+)E", text or "")
    if not match:
        return None
    return float(match.group(1)), float(match.group(2))


_match_text = rc.first_group
_match_clean = rc.first_group_clean


def _clean_price(text: str) -> str:
    """Repair the KULT41 ticket label, which appends its currency blindly.

    The template emits "Eintritt: " + the maintained value + "€", so a value
    that already carries a unit arrives doubled ("Eintritt: 10€€") and an
    unmaintained one arrives as a bare label.
    """
    text = re.sub(r"€\s*(?:€\s*)+", "€", rc.clean(text))
    return "" if re.fullmatch(r"Eintritt:?\s*€?", text) else text


# The festival navigation lists every host town as
# ``<a href="/bonn/bonn.html">Bonn<small> - 2. Mai 2026</small></a>``. Only the
# Bonn leg is published here: the remaining legs are Middle-Rhine towns whose
# coordinates this project does not carry, so they would land without a
# resolvable location instead of being filtered by the radius check.
_RHEIN_IN_FLAMMEN_ENTRY = re.compile(
    r'<a href="(/bonn/[^"]*\.html)"[^>]*>\s*(Bonn)\s*<small>[^<]*?(\d{1,2}\.\s*[^<]+?)\s*</small>\s*</a>',
    re.I,
)


def events_from_rhein_in_flammen(html: str) -> list:
    events = []
    for href, town, date_text in _RHEIN_IN_FLAMMEN_ENTRY.findall(html or ""):
        start = common.parse_date(rc.clean(date_text))
        if start is None:
            continue
        title = f"Rhein in Flammen {town}"
        venue = "Rheinaue und Rheinufer"
        event = common.make_event(
            title, start, start, venue, town,
            common.factual_event_description(title, date_value=start, venue=venue, city=town),
            rc.abs_url(_RHEIN_IN_FLAMMEN_URL, href), "Rhein in Flammen Bonn",
            "fest festival feuerwerk rhein open air stadtleben", 1.0,
            all_day=True,
        )
        if event:
            events.append(event)
    return rc.dedupe(events)
