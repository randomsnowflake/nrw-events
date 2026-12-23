"""Shared text normalization for stable comparison keys."""

from __future__ import annotations

import json
import os
import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import lru_cache
from html import unescape
from pathlib import Path

_GERMAN_TRANSLITERATION = str.maketrans({
    "ä": "ae",
    "ö": "oe",
    "ü": "ue",
    "ß": "ss",
})


COMPARISON_CACHE_SIZE = 16384
_COMPARISON_CACHE_MAX_TEXT = 4096


def _comparison_text_uncached(value: str, separator: str) -> str:
    folded = unicodedata.normalize("NFC", value or "").casefold().translate(_GERMAN_TRANSLITERATION)
    ascii_text = unicodedata.normalize("NFKD", folded).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", separator, ascii_text).strip(separator)


@lru_cache(maxsize=COMPARISON_CACHE_SIZE)
def _cached_comparison_text(value: str, separator: str) -> str:
    return _comparison_text_uncached(value, separator)


def comparison_text(value: str, *, separator: str = " ") -> str:
    """Casefold and transliterate text into a punctuation-insensitive key."""
    if (
        isinstance(value, str)
        and len(value) <= _COMPARISON_CACHE_MAX_TEXT
        and os.environ.get("NRW_EVENTS_NORMALIZATION_CACHE", "1") != "0"
    ):
        return _cached_comparison_text(value, separator)
    return _comparison_text_uncached(value, separator)


@dataclass(frozen=True, slots=True)
class VenueRecord:
    """One auditable place identity shared by every source adapter."""

    id: str
    display_name: str
    aliases: tuple[str, ...] = ()
    city: str = ""
    district: str = ""
    venue_type: str = ""
    address: str = ""
    latitude: float | None = None
    longitude: float | None = None


@dataclass(frozen=True, slots=True)
class VenueResolution:
    """Canonical venue fields ready for the public event contract."""

    venue: str
    venue_id: str = ""
    venue_address: str = ""
    venue_district: str = ""
    venue_type: str = ""
    venue_latitude: float | None = None
    venue_longitude: float | None = None
    coordinate_source: str = ""


@dataclass(frozen=True, slots=True)
class VerifiedVenueLocation:
    """A checked map point that does not create a public venue identity."""

    city: str
    venue: str
    address: str
    latitude: float
    longitude: float
    aliases: tuple[str, ...] = ()


def _venue(
    venue_id: str,
    display_name: str,
    *aliases: str,
    city: str = "",
    district: str = "",
    venue_type: str = "",
    address: str = "",
    coordinates: tuple[float, float] | None = None,
) -> VenueRecord:
    latitude, longitude = coordinates or (None, None)
    return VenueRecord(
        venue_id,
        display_name,
        aliases,
        city,
        district,
        venue_type,
        address,
        latitude,
        longitude,
    )


# The first 17 records come from the two Bonn open-data GeoJSON layers already
# used by the importer (OD=4490 and OD=4489). The remaining records cover the
# most frequent stable places in the current feed. Missing facts stay empty;
# the registry never guesses coordinates or addresses from a broad category.
VENUE_REGISTRY: tuple[VenueRecord, ...] = (
    # Theater Bonn's old and new calendars name the main stage; the foyer is separate.
    _venue("oper-bonn", "Oper Bonn", "Opernhaus Bühne", "Opernhaus Bonn", "Opernhaus", city="Bonn", district="Bonn", venue_type="theater", address="Am Boeselagerhof 1, 53111 Bonn", coordinates=(50.7366531557, 7.10680608)),
    _venue("schauspielhaus-bad-godesberg", "Schauspielhaus Bad Godesberg", "Schauspielhaus", city="Bonn", district="Bonn-Bad Godesberg", venue_type="theater", address="Am Michaelshof 9, 53177 Bonn", coordinates=(50.6832698865, 7.1538043057)),
    _venue("werkstattbuehne-bonn", "Werkstattbühne", city="Bonn", district="Bonn", venue_type="theater", address="Rheingasse 1, 53111 Bonn", coordinates=(50.7363281468, 7.1066077703)),
    _venue("contra-kreis-theater", "Contra-Kreis-Theater", city="Bonn", district="Bonn", venue_type="theater", address="Am Hof 3-5, 53113 Bonn", coordinates=(50.7333174226, 7.1011347839)),
    # Address from the operator's site; pin from the named OSM building (way/109711625).
    _venue("ruengsdorfer-kulturbad", "Rüngsdorfer KulturBad", "KulturBad Rüngsdorf", "Rüngsdorfer KulturBad e.V.", city="Bonn", district="Bonn-Bad Godesberg", venue_type="cultural_center", address="Rheinstraße 82, 53179 Bonn", coordinates=(50.6811666, 7.1780678)),
    _venue("kleines-theater-bad-godesberg", "Kleines Theater Bad Godesberg", "Kleines Theater", city="Bonn", district="Bonn-Bad Godesberg", venue_type="theater", address="Koblenzer Straße 78, 53177 Bonn", coordinates=(50.6808563311, 7.1554770039)),
    _venue("junges-theater-bonn", "Junges Theater Bonn", city="Bonn", district="Bonn-Beuel", venue_type="theater", address="Hermannstraße 50, 53225 Bonn", coordinates=(50.7364969604, 7.116846546)),
    _venue("st-josef-beuel", "St. Josef Beuel", "St Josef", "St. Josef", "Sankt Josef", "Pfarrkirche St. Josef", "Pfarrkirche St. Joseph", city="Bonn", district="Bonn-Beuel", venue_type="church", address="Hermannstraße 35, 53225 Bonn", coordinates=(50.7369187, 7.1177258)),
    # The mapped Roman inscription is a landmark on the forecourt, west of the church.
    _venue("josefplatz-beuel", "Josefplatz", "Josefplatz Beuel", "Tisch der Vielfalt", city="Bonn", district="Bonn-Beuel", venue_type="square", address="Hermannstraße 35, 53225 Bonn", coordinates=(50.7370408, 7.1172979)),
    _venue("pfarrheim-st-josef-beuel", "Pfarrheim St. Josef", "Pfarrheim St. Josef Beuel", "Pfarrheim Sankt Josef", "Katholisches Pfarrheim St. Josef", city="Bonn", district="Bonn-Beuel", venue_type="community_centre", address="An St. Josef 19a, 53225 Bonn", coordinates=(50.7367871, 7.119094)),
    _venue("theater-im-ballsaal", "Theater im Ballsaal", city="Bonn", district="Bonn", venue_type="theater", address="Frongasse 9, 53121 Bonn", coordinates=(50.7274839852, 7.0746502028)),
    _venue("theater-im-keller-bonn", "Theater im Keller (tik)", "Theater im Keller", "tik Bonn", city="Bonn", district="Bonn-Hardtberg", venue_type="theater", address="Rochusstraße 30, 53123 Bonn", coordinates=(50.7203595265, 7.0587439738)),
    _venue("kulturzentrum-brotfabrik", "Kulturzentrum Brotfabrik", "Brotfabrik Bonn", "Brotfabrik Bühne Bonn", city="Bonn", district="Bonn-Beuel", venue_type="cultural_center", address="Kreuzstraße 16, 53225 Bonn", coordinates=(50.7409106202, 7.1236954826)),
    _venue("euro-theater-central", "Euro Theater Central", city="Bonn", district="Bonn", venue_type="theater", address="Budapester Straße 19, 53111 Bonn", coordinates=(50.7360134126, 7.0944407837)),
    _venue("theater-marabu", "Theater Marabu", city="Bonn", district="Bonn-Beuel", venue_type="theater", address="Kreuzstraße 16, 53225 Bonn", coordinates=(50.7410341682, 7.1240597235)),
    _venue("pantheon-theater", "Pantheon Theater", "Pantheon", city="Bonn", district="Bonn-Beuel", venue_type="theater", address="Siegburger Straße 42, 53229 Bonn", coordinates=(50.7397197207, 7.1326091857)),
    _venue("haus-der-springmaus", "Haus der Springmaus", city="Bonn", district="Bonn", venue_type="theater", address="Frongasse 8-10, 53121 Bonn", coordinates=(50.7273918984, 7.0744090056)),
    _venue("kulturzentrum-tapetenfabrik", "Kulturzentrum Tapetenfabrik", city="Bonn", district="Bonn-Beuel", venue_type="cultural_center", coordinates=(50.7422640595, 7.1271582042)),
    _venue("gop-variete-bonn", "GOP Varieté", "GOP Varieté Bonn", city="Bonn", district="Bonn", venue_type="theater", address="Karl-Carstens-Straße 1, 53113 Bonn", coordinates=(50.7189927791, 7.1220603618)),
    _venue("malentes-theaterpalast", "Malentes Theaterpalast", city="Bonn", district="Bonn-Beuel", venue_type="theater", address="Holzlarer Weg 42, 53229 Bonn", coordinates=(50.743436371, 7.1597730589)),
    _venue("rheinbuehne-kabarett", "Rheinbühne Kabarett", "Rheinbühne", city="Bonn", district="Bonn", venue_type="theater", address="Oxfordstraße 20-22, 53111 Bonn", coordinates=(50.7376361538, 7.0987225323)),
    _venue("haus-der-geschichte-bonn", "Haus der Geschichte", city="Bonn", venue_type="museum"),
    _venue("arp-museum-bahnhof-rolandseck", "Arp Museum Bahnhof Rolandseck", city="Remagen", venue_type="museum"),
    _venue("stadtmuseum-siegburg", "Stadtmuseum im Kulturhaus", city="Siegburg", venue_type="museum"),
    _venue("kunstmuseum-bonn", "Kunstmuseum Bonn", city="Bonn", venue_type="museum", address="Helmut-Kohl-Allee 2, Bonn"),
    _venue("bundeskunsthalle", "Bundeskunsthalle", city="Bonn", venue_type="museum"),
    _venue(
        "repair-cafe-mva-bonn",
        "Repair Café MVA Bonn",
        "MVA - Müllverwertungsanlage",
        city="Bonn",
        venue_type="workshop",
    ),
    _venue("museum-koenig-bonn", "Museum Koenig Bonn", "Museum Koenig", "Zoologisches Forschungsmuseum Alexander Koenig", city="Bonn", district="Bonn-Gronau", venue_type="museum", address="Adenauerallee 160, 53113 Bonn", coordinates=(50.7221437, 7.1134825)),
    _venue("lvr-landesmuseum-bonn", "LVR-LandesMuseum Bonn", "LVR-LandesMuseum", city="Bonn", venue_type="museum"),
    _venue("interim-zentralbibliothek-koeln", "Interim Zentralbibliothek", city="Köln", venue_type="library"),
    _venue("brueckenforum-bonn", "Brückenforum Bonn", "Brückenforum", "Brückenforum GmbH", "SCHALLPLATTENBÖRSE Bonn, Friedrich-Breuer-Straße 17 53225 Bonn, Beuel", city="Bonn", district="Bonn-Beuel", venue_type="event_venue"),
    _venue("arkadenhof-universitaet-bonn", "Arkadenhof Universität Bonn", city="Bonn", venue_type="university"),
    _venue("kult41", "KULT41", city="Bonn", venue_type="cultural_center"),
    _venue("deutsches-museum-bonn", "Deutsches Museum Bonn", city="Bonn", district="Bonn-Bad Godesberg", venue_type="museum", address="Ahrstraße 45, 53175 Bonn", coordinates=(50.6989455, 7.1506573)),
    _venue("frauenmuseum-bonn", "Frauenmuseum", "Frauenmuseum Bonn", "Café Feminista", "Cafe Feminista des Frauenmuseums Bonn", city="Bonn", district="Bonn", venue_type="museum", address="Im Krausfeld 10, 53111 Bonn", coordinates=(50.7407435, 7.0923439)),
    _venue("rpz-bonn", "RPZ Bonn", "RPZ", "Rock & Pop Zentrum Bonn", "Rock & Pop Zentrum", city="Bonn", district="Bonn-Bad Godesberg", venue_type="music_venue", address="Moltkestraße 41, 53173 Bonn", coordinates=(50.6851613, 7.1569953)),
    # VHS and Stadtbibliothek also run other sites, so their names count here only with this address.
    _venue("haus-der-bildung-bonn", "Haus der Bildung", "Saal im Haus der Bildung", "Zentralbibliothek im Haus der Bildung", "VHS Bonn, Mülheimer Platz 1", "VHS Bonn, Mülheimer Platz 1, 53111 Bonn", "Volkshochschule Bonn, Mülheimer Platz 1", "Volkshochschule Bonn, Mülheimer Platz 1, 53111 Bonn", "Stadtbibliothek Bonn, Mülheimer Platz 1, 53111 Bonn", "Stadtbibliothek Bonn, Bottlerplatz 1, 53111 Bonn", city="Bonn", district="Bonn", venue_type="cultural_center", address="Mülheimer Platz 1, 53111 Bonn", coordinates=(50.7339657, 7.0969862)),
    _venue("selbstwerk-bonn", "Selbstwerk Bonn", city="Bonn", venue_type="workshop"),
    _venue("rex-lichtspieltheater", "Rex-Lichtspieltheater", city="Bonn", venue_type="cinema"),
    _venue("arithmeum-bonn", "Arithmeum", "Arithmeum - rechnen einst und heute", city="Bonn", venue_type="museum", address="Lennestraße 2, 53113 Bonn"),
    _venue("die-werke-bonn", "Die WERKE Bonn", city="Bonn", venue_type="workshop"),
    _venue("botanische-gaerten-bonn", "Botanische Gärten Bonn", city="Bonn", venue_type="garden"),
    _venue("rheinaue-bonn", "Rheinaue", "Freizeitpark Rheinaue", city="Bonn", venue_type="park", coordinates=(50.7106, 7.1283)),
    _venue("haus-der-jugend-bonn", "Haus der Jugend", city="Bonn", venue_type="cultural_center", address="Reuterstraße 100, 53129 Bonn"),
    _venue("kulturzentrum-hardtberg", "Kulturzentrum Hardtberg", "Hardtberger Kulturzentrum", "Kulturzentrum Hardtberg e.v.", city="Bonn", district="Bonn-Hardtberg", venue_type="cultural_center"),
    _venue("bonn-nachbarschaftszentrum-brueser-berg", "Nachbarschaftszentrum Brüser Berg", "NBB", "NBB Nachbarschaftszentrum Brüser Berg", "Ortsteilzentrum Brüser Berg", city="Bonn", district="Bonn-Brüser Berg", venue_type="cultural_center", address="Fahrenheitstraße 49, 53125 Bonn", coordinates=(50.697645, 7.057573)),
    _venue("museum-august-macke-haus", "Museum August Macke Haus", "August Macke Haus", "August-Macke-Haus", city="Bonn", district="Bonn-Nordstadt", venue_type="museum", address="Hochstadenring 36, 53119 Bonn", coordinates=(50.7374719, 7.0863201)),
    _venue("rhein-sieg-forum", "RHEIN SIEG FORUM", city="Siegburg", venue_type="event_venue"),
    _venue("siegburg-marktplatz", "Marktplatz Siegburg", "Marktplatz", "Siegburger Marktplatz", "Denkmal am Markt", city="Siegburg", venue_type="public_space", address="Markt, 53721 Siegburg", coordinates=(50.79706, 7.20717)),
    _venue("burg-wissem", "Burg Wissem", city="Troisdorf", venue_type="civic_structure", address="Burgallee 1, 53840 Troisdorf", coordinates=(50.8174198, 7.1655246)),
    _venue("stadtgarten-alter-zoll-bonn", "Stadtgarten am Alten Zoll", "Bühne im Stadtgarten am Alten Zoll", "Stadtgarten Alter Zoll", "Alter Zoll", "Alten Zoll", "Bonner Stadtbefestigung", city="Bonn", district="Bonn-Zentrum", venue_type="park", address="Adenauerallee, 53113 Bonn", coordinates=(50.7345375, 7.1078957)),
    _venue("schloss-augustusburg-bruehl", "Schloss Augustusburg", "Schloss Augustusburg - UNESCO-Welterbe", "Treff Kassenraum Schloss Augustusburg", "Kassenraum Schloss Augustusburg", city="Brühl", venue_type="civic_structure", address="Parkplatz Max-Ernst-Allee, 50321 Brühl", coordinates=(50.8284022, 6.9077385)),
    _venue("pferderennbahn-parkplatz-koeln", "Pferderennbahn-Parkplatz Köln", "Pferderennbahn Parkplatz", "Pferderennbahn-Parkplatz", "Köln Pferderennbahn Parkplatz", "Parkplatz Galopprennbahn Weidenpesch", city="Köln", district="Weidenpesch", venue_type="market", address="Scheibenstraße 40, 50737 Köln", coordinates=(50.9844437, 6.9512376)),
    _venue("troedelscheune-waldbroel", "Trödelscheune Waldbröl", "Trödelscheune", "Trödelscheune Waldbröl-Hermesdorf", city="Waldbröl", district="Hermesdorf", venue_type="market", address="Hauptstraße 92, 51545 Waldbröl", coordinates=(50.8963377, 7.6572297)),
    _venue("stadthalle-remagen", "Stadthalle Remagen", city="Remagen", venue_type="event_venue"),
    _venue("internationaler-club-bonn", "Internationaler Club", "International Club", city="Bonn", venue_type="university", address="Poppelsdorfer Allee 53, Bonn"),
    # Official vivenu event payload: event.location.geoCode and postal address.
    _venue("bikini-beach-bonn", "Bikini Beach", "Bikini Beach Bonn", city="Bonn", district="Bonn-Beuel", venue_type="event_venue", address="Karl-Duwe-Straße 1, 53227 Bonn", coordinates=(50.7155999, 7.1566788)),
    _venue("annaplatz-bad-honnef", "Annaplatz", "Anna-Platz", "Anna-Platz Rommersdorf", city="Bad Honnef", venue_type="public_space", address="Rommersdorfer Straße 90a, 53604 Bad Honnef"),
)


_VENUE_BY_ID = {venue.id: venue for venue in VENUE_REGISTRY}
_VENUE_BY_ALIAS: dict[str, VenueRecord] = {}
for _record in VENUE_REGISTRY:
    for _alias in (_record.display_name, *_record.aliases):
        _key = comparison_text(_alias)
        if _key in _VENUE_BY_ALIAS and _VENUE_BY_ALIAS[_key] != _record:
            raise ValueError(f"duplicate venue alias: {_alias}")
        _VENUE_BY_ALIAS[_key] = _record


def _load_verified_venue_locations() -> tuple[VerifiedVenueLocation, ...]:
    path = Path(__file__).with_name("verified_venue_locations.json")
    payload = json.loads(path.read_text(encoding="utf-8"))
    return tuple(VerifiedVenueLocation(
        city=str(item["city"]),
        venue=str(item["venue"]),
        address=str(item.get("address") or ""),
        latitude=float(item["latitude"]),
        longitude=float(item["longitude"]),
        aliases=tuple(str(alias) for alias in item.get("aliases", [])),
    ) for item in payload["locations"])


VERIFIED_VENUE_LOCATIONS = _load_verified_venue_locations()
_VERIFIED_LOCATION_BY_ALIAS: dict[str, list[VerifiedVenueLocation]] = {}
for _location in VERIFIED_VENUE_LOCATIONS:
    for _alias_key in {comparison_text(alias) for alias in (_location.venue, *_location.aliases)}:
        _VERIFIED_LOCATION_BY_ALIAS.setdefault(_alias_key, []).append(_location)


_TAG = re.compile(r"<[^>]+>")
_SPACE = re.compile(r"\s+")
_POSTCODE = re.compile(r"\b\d{5}\b")
# "Donnerstag: Rabinstraße 8 …; Freitag: CERC, …" names one place per day, not one venue.
_DAY_LABEL = re.compile(
    r"(?:^|;)\s*(?:Montag|Dienstag|Mittwoch|Donnerstag|Freitag|Samstag|Sonntag|Mo|Di|Mi|Do|Fr|Sa|So)\.?"
    r"(?:,?\s*\d{1,2}\.\d{1,2}\.(?:\d{2,4})?)?\s*:",
    re.IGNORECASE,
)
_COUNTRY_OR_REGION = re.compile(
    r"^(?:d|de|deutschland|germany|nrw|nordrhein-westfalen|rlp|rheinland-pfalz)\.?$",
    re.IGNORECASE,
)
_ROOM_DETAIL = re.compile(
    r"\b(?:raum(?:nummer)?|seminarraum|zimmer|etage|stock(?:werk)?|ebene)\b",
    re.IGNORECASE,
)
_STREET = re.compile(
    r"(?:\b[\wäöüÄÖÜß-]*(?:straße|strasse|weg|allee|gasse|ufer|platz|markt|chaussee|ring)\b|\b[\wäöüÄÖÜß-]*str\.)",
    re.IGNORECASE,
)


def _clean_venue_text(value: str) -> str:
    return _SPACE.sub(" ", unescape(_TAG.sub(" ", value or ""))).strip(" ,;·-–—")


def _same_place(left: str, right: str) -> bool:
    left_key = comparison_text(left)
    right_key = comparison_text(right)
    return bool(left_key and right_key and left_key == right_key)


def _compatible_city(left: str, right: str) -> bool:
    left_key = comparison_text(left)
    right_key = comparison_text(right)
    return bool(left_key and right_key and (
        left_key == right_key
        or left_key.startswith(right_key + " ")
        or right_key.startswith(left_key + " ")
    ))


_BEUEL_SQUARE = re.compile(
    r"^(?:(?:bonn )?beuel(?:er)? )?(?:(?:(?:st|sankt) )?jose(?:f|ph)s?\s*platz\b"
    r"|(?:(?:kirch|vor)platz|platz) (?:an |vor |der )*(?:pfarrkirche |kirche )?(?:st|sankt) jose(?:f|ph)\b"
    r"|tisch der vielfalt\b)"
)
_BEUEL_MARKET = re.compile(r"(?:beueler nikolausmarkt|(?:nikolaus|weihnachts)markt (?:in )?(?:bonn )?beuel)(?: 20\d{2})?")
_BEUEL_TABLE_AND_CHURCH = re.compile(r"(?:st|sankt) jose(?:f|ph) (?:beuel )?tisch der vielfalt$")


def _record_for(value: str, city: str, explicit_id: str = "", title: str = "") -> VenueRecord | None:
    if _compatible_city(city, "Bonn") and explicit_id in {"", "st-josef-beuel", "josefplatz-beuel"}:
        # City calendars sometimes put the church in the name and the square in the address.
        names = [comparison_text(part) for part in value.split(",")]
        church_or_blank = not names[0] or _VENUE_BY_ALIAS.get(names[0]) is _VENUE_BY_ID["st-josef-beuel"]
        title_key = comparison_text(title)
        local = comparison_text(city) in {"bonn", "bonn beuel"}
        if (
            (church_or_blank and _BEUEL_MARKET.fullmatch(title_key))
            or (local and (
                _BEUEL_SQUARE.match(names[0])
                or (church_or_blank and any(_BEUEL_SQUARE.match(name) for name in names[1:]))
                or (title_key and "carillon" not in title_key and _BEUEL_TABLE_AND_CHURCH.fullmatch(names[0]))
            ))
        ):
            return _VENUE_BY_ID["josefplatz-beuel"]
    if explicit_id and explicit_id in _VENUE_BY_ID:
        return _VENUE_BY_ID[explicit_id]
    candidates = [value]
    first_segment = value.split(",", 1)[0].strip()
    if first_segment and first_segment != value:
        candidates.append(first_segment)
    for candidate in candidates:
        candidate_key = comparison_text(candidate)
        record = _VENUE_BY_ALIAS.get(candidate_key)
        if not record:
            continue
        if not city and candidate_key in {"marktplatz"}:
            continue
        if (not city or not record.city or _compatible_city(record.city, city)
                or _same_place(candidate, city)):
            return record
    return None


def _verified_location_for(value: str, city: str) -> VerifiedVenueLocation | None:
    candidates = [value]
    # Calendars name rooms and tents after the place: "Münsterplatz // Europazelt".
    first_segment = re.split(r",| // ", value, maxsplit=1)[0].strip()
    if first_segment and first_segment != value:
        candidates.append(first_segment)
    for candidate in candidates:
        candidate_key = comparison_text(candidate)
        # Registry uniqueness does not establish locality for a generic plaza.
        if not city and candidate_key == "schuetzenplatz":
            continue
        locations = _VERIFIED_LOCATION_BY_ALIAS.get(candidate_key, [])
        for location in locations:
            if city and not _compatible_city(location.city, city):
                continue
            # A generic first segment (for example ``Flohmarkt``) must not
            # attach one branch's verified coordinates to another explicitly
            # addressed branch in the same municipality.
            if candidate != value:
                _, explicit_address = _split_venue(value, city)
                explicit_key = comparison_text(explicit_address)
                verified_key = comparison_text(location.address)
                if (
                    explicit_key
                    and verified_key
                    and explicit_key not in verified_key
                    and verified_key not in explicit_key
                    and not _same_building(explicit_address, location.address)
                ):
                    continue
            if city or len(locations) == 1:
                return location
    return None


# A suffix letter stands alone: the "B" of "160 Bonn" starts the city, it is no "160b".
_HOUSE_NUMBER = re.compile(r"[^\W\d]{2,}\.?\s+(\d{1,4})\s*([a-z]?)(?![^\W\d_])(?:\s*[-–]\s*(\d{1,4}))?(?!\d)", re.IGNORECASE)


def _house_numbers(address: str) -> set[str]:
    match = _HOUSE_NUMBER.search(address or "")
    if not match:
        return set()
    low = int(match.group(1))
    # "1a" and "1b" are different buildings; a range "22-24" covers whole numbers only.
    if match.group(2) and not match.group(3):
        return {f"{low}{match.group(2).lower()}"}
    return {str(number) for number in range(low, max(low, int(match.group(3) or low)) + 1)}


def _street_key(address: str) -> str:
    match = _HOUSE_NUMBER.search(address or "")
    street = (address or "")[:match.start(1)].rsplit(",", 1)[-1] if match else ""
    return re.sub(r"(?:strasse|str)\b", "str", comparison_text(street, separator=""))


def _same_street(left: str, right: str) -> bool:
    left_key, right_key = _street_key(left), _street_key(right)
    # "HIT Georgstr." names Georgstr.; "Friederich-Breuer-Str." and "Amt Burggraben" are typos of one street.
    return (
        not left_key or not right_key
        or left_key.endswith(right_key) or right_key.endswith(left_key)
        or SequenceMatcher(None, left_key, right_key).ratio() >= 0.8
    )


def _same_building(left: str, right: str) -> bool | None:
    """Compare two street addresses with house numbers; None when either lacks one."""
    left_numbers, right_numbers = _house_numbers(left), _house_numbers(right)
    if not left_numbers or not right_numbers:
        return None
    left_postcode, right_postcode = _POSTCODE.search(left), _POSTCODE.search(right)
    if left_postcode and right_postcode and left_postcode.group() != right_postcode.group():
        return False
    return bool(left_numbers & right_numbers) and _same_street(left, right)


def addresses_conflict(source: str, registry: str) -> bool:
    """Whether two street addresses with house numbers name different buildings."""
    return _same_building(source, registry) is False


def source_address_wins(event: Mapping[str, object], address: str) -> bool:
    """Whether a source ``address`` fills a gap or replaces a contradicting venue-name registry address."""
    current = str(event.get("venue_address") or "").strip()
    return bool(address.strip()) and (not current or (
        event.get("location_source") == "venue_registry" and addresses_conflict(address, current)
    ))


def _looks_like_address(segment: str, *, first: bool = False) -> bool:
    if _POSTCODE.search(segment):
        return True
    if not first and re.search(r"\d", segment):
        return True
    if not first:
        return bool(_STREET.search(segment))
    return any(
        re.match(r"\s*\d", segment[match.end():])
        for match in _STREET.finditer(segment)
    )


def _split_inline_address(segment: str) -> tuple[str, str]:
    """Split ``Venue Name Street 1`` while leaving pure addresses unnamed."""
    candidates = [match.start() for match in _STREET.finditer(segment)
                  if re.search(r"\d", segment[match.start():])]
    postcode = _POSTCODE.search(segment)
    if postcode:
        candidates.append(postcode.start())
    candidates = [position for position in candidates if position > 0]
    if not candidates:
        return segment, ""
    position = max(candidates)
    name = segment[:position].strip(" ,;·-–—(")
    address = segment[position:].strip(" ,;·-–—)")
    if re.fullmatch(r"[\w-]+er", name) and re.match(r"str(?:\.|a(?:ß|ss)e\b)", address, re.I):
        return segment, ""  # "Aachener Straße 47" is one street name, not a venue
    return (name, address) if name and address else (segment, "")


def _split_venue(value: str, city: str) -> tuple[str, str]:
    segments = [part.strip(" ,;·-–—") for part in value.split(",")]
    segments = [part for part in segments if part]
    if not segments:
        return "", ""

    inline_name, inline_address = _split_inline_address(segments[0])
    if inline_address:
        segments = [inline_name, inline_address, *segments[1:]]

    first_address = len(segments)
    for index, segment in enumerate(segments):
        if _looks_like_address(segment, first=index == 0):
            first_address = index
            break
    if first_address == 0:
        name_segments: list[str] = []
        address_segments = segments
    else:
        name_segments = segments[:first_address]
        address_segments = segments[first_address:]

    if name_segments:
        unique_name_segments = [name_segments[0]]
        seen_name_segments = {comparison_text(name_segments[0])}
        for segment in name_segments[1:]:
            key = comparison_text(segment)
            if (_ROOM_DETAIL.search(segment) or _same_place(segment, city)
                    or not key or key in seen_name_segments):
                continue
            seen_name_segments.add(key)
            unique_name_segments.append(segment)
        name_segments = unique_name_segments
    address_parts: list[str] = []
    seen_address_parts: set[str] = set()
    for segment in address_segments:
        if _COUNTRY_OR_REGION.match(segment) or _ROOM_DETAIL.search(segment):
            continue
        key = comparison_text(segment)
        if not key or key in seen_address_parts:
            continue
        seen_address_parts.add(key)
        address_parts.append(segment)

    # Source strings commonly delimit postcode and municipality separately
    # (``Street 1, 53111, Bonn``). Keep the public address conventional and,
    # when a source only provides a bare postcode, retain its explicit event
    # municipality instead of silently dropping that useful context.
    if len(address_parts) >= 2 and re.fullmatch(r"\d{5}", address_parts[-2]):
        address_parts[-2:] = [f"{address_parts[-2]} {address_parts[-1]}"]
    elif address_parts and re.search(r"(?:^|, )\d{5}$", address_parts[-1]) and city:
        address_city = "Bonn" if comparison_text(city).startswith("bonn ") else city
        postcode = address_parts[-1]
        if len(address_parts) >= 2 and _compatible_city(address_parts[-2], address_city):
            address_parts[-2:] = [f"{postcode} {address_city}"]
        else:
            address_parts[-1] = f"{postcode} {address_city}"

    return ", ".join(name_segments), ", ".join(address_parts)


def resolve_venue(
    value: str,
    city: str = "",
    *,
    explicit_id: str = "",
    title: str = "",
) -> VenueResolution:
    """Resolve source venue text without inventing facts for unknown places."""
    cleaned = _clean_venue_text(value)
    # Several days at several places: splitting would merge their addresses and pin neither.
    # The whole text stays the visible place, without an address or a point.
    if len(_DAY_LABEL.findall(cleaned)) >= 2:
        return VenueResolution(cleaned)
    # Municipal event FID=3947.731.1 confirms the same Burgstraße 5 site.
    if comparison_text(city) == "meckenheim":
        cleaned = re.sub(r"^Herrenhaus Burg Altendorf(?=,|$)", "Herrenhaus der Burg Altendorf", cleaned, flags=re.I)
    record = _record_for(cleaned, city, explicit_id, title)
    parsed_name, parsed_address = _split_venue(cleaned, city)
    location = _verified_location_for(cleaned, city)
    if record and addresses_conflict(parsed_address, record.address):
        # The source names another building: keep the identity, not the registry pin.
        return VenueResolution(
            record.display_name, record.id, parsed_address, record.district, record.venue_type,
        )
    if record:
        return VenueResolution(
            record.display_name,
            record.id,
            record.address or parsed_address or (location.address if location else ""),
            record.district,
            record.venue_type,
            record.latitude if record.latitude is not None else (location.latitude if location else None),
            record.longitude if record.longitude is not None else (location.longitude if location else None),
            "venue_registry" if record.latitude is not None else (
                "verified_venue_locations" if location else ""
            ),
        )
    if location:
        return VenueResolution(
            parsed_name or location.venue,
            venue_address=parsed_address or location.address,
            venue_latitude=location.latitude,
            venue_longitude=location.longitude,
            coordinate_source="verified_venue_locations",
        )
    if _same_place(parsed_name, city):
        parsed_name = ""
    return VenueResolution(parsed_name, venue_address=parsed_address)


def canonical_venue_id(event: Mapping[str, object]) -> str:
    """Return a stable identity for high-confidence recurring venue aliases.

    Sources describe the same place as a district, plaza collection, street
    address, or colloquial venue name. Keep this deliberately small and
    auditable: explicit source-provided identities win, followed by aliases
    backed by verified recurring event records.
    """
    explicit = str(event.get("venue_id") or "").strip()
    if explicit:
        return explicit

    title = comparison_text(str(event.get("title") or ""), separator="")
    venue = comparison_text(str(event.get("venue") or ""), separator="")
    venue_address = comparison_text(
        str(event.get("venue_address") or ""), separator=""
    )
    city = comparison_text(str(event.get("city") or ""), separator="")
    text = f"{title}{venue}{venue_address}{city}"

    # The Rigal'sche Wiese is inside Bad Godesberg, but it is not the generic
    # Innenstadt market area and therefore must be resolved first.
    if (
        (
            city in {"bonn", "bonnbadgodesberg", "badgodesberg"}
            or "badgodesberg" in text
        )
        and (
            "rigal" in text
            or "friedrichebertstrasse32" in text
        )
    ):
        return "rigalsche-wiese-bad-godesberg"

    if (
        city in {"bonn", "bonnduisdorf", "bonnhardtberg"}
        and (
            "rochusplatz" in venue
            or ("europaplatz" in venue and "rochusstrasse" in text)
        )
    ):
        return "duisdorf-rochusplatz-europaplatz"

    if (
        "badgodesberg" in text
        and ("antik" in title or "troedelmarkt" in title)
        and any(
            marker in text
            for marker in (
                "badgodesbergerinnenstadt",
                "theaterplatz",
                "amfronhof",
                "michaelshof",
                "fussgaengerzone",
            )
        )
    ):
        return "bad-godesberg-innenstadt"

    if "friedensplatz" in venue and city == "bonn":
        return "friedensplatz-bonn"

    if (
        city == "troisdorf"
        and "hitmarkt" in text
        and any(
            marker in text
            for marker in ("rottersee", "spicherstrasse101", "hitmarkt")
        )
    ):
        return "hit-markt-rotter-see"

    if (
        city == "linzamrhein"
        and "antik" in title
        and "markt" in title
    ):
        return "innenstadt-linz"

    return ""
