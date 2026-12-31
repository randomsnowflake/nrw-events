"""Owning implementation of dedup rules; core is a compatibility facade."""

from __future__ import annotations

from .ai_contracts import TARGET_SOURCE_IDS

_AGGREGATOR_SOURCE_MARKERS = (
    "bonn.jetzt", "eventbrite", "meetup", "radio bonn", "ruhr-guide",
    "kinderflohmarkt.com", "stadtjournal bad honnef",
)


_MARKET_DIRECTORY_SOURCE_MARKERS = (
    "marktcom", "krencky24", "meine-flohmarkt-termine",
    "meine-kunsthandwerker-termine", "flohmarkt-termine", "flohmap",
)


_CIVIC_AGGREGATOR_SOURCE_MARKERS = (
    "bonn.de events", "bonn.de sports", "bonn district festivals",
)


_CIVIC_AGGREGATOR_SOURCE_EXACT = frozenset({"ahrtal"})


# Calendars of other people's events: at equal authority the organiser's own
# record and link win, whatever the relevance scores say.
_TIE_LOSING_CALENDARS = frozenset({"bonn.jetzt", "siegburg"})


# Sources whose copy is never published: their generated fallback sentence must
# not replace a primary duplicate's description.
_RESTRICTED_FALLBACK_SOURCE_IDS = frozenset({
    "beuel-net", "bonn-de-events", "bonn-de-sports",
}) | TARGET_SOURCE_IDS


_REVIEWED_OCCURRENCE_SOURCE_TITLE_ALIASES = {
    # Festival identity reviewed against b-future.org on 2026-10-02. Keep
    # the detailed public calendar slot over the sparse annual press overview.
    ("bonn-district-festivals", "bfuturejournalismusfestival"):
        "bonn-bfuture-festival",
    ("bonn-de-events", "bfuturefestival"):
        "bonn-bfuture-festival",
    ("marktcom", "familienferienflohmarktbonn"):
        "bonn-rigalsche-wiese-flohmarkt",
    # 11.11. Marktplatz opening, reviewed 2026-10-13: the organiser titles it
    # with the session motto, Bonn.de as "Sessionseröffnung Bonn".
    ("karneval-in-bonn", "eroeffnungderkarnevalssessiontraditionemhaetzefastelovendheundjetzt"):
        "bonn-karneval-sessionseroeffnung-marktplatz",
    ("bonn-de-events", "sessionseroeffnungbonn"):
        "bonn-karneval-sessionseroeffnung-marktplatz",
    # The city's annual press overview, reviewed 2026-10-15 (live duplicate).
    ("bonn-district-festivals", "karnevalseroeffnung"):
        "bonn-karneval-sessionseroeffnung-marktplatz",
    # Reviewed 2026-11-01: the museum's calendar text for its first-Sunday offer
    # reads "Freier Eintritt an jedem 1. Sonntag"; Bonn.de titles it by the offer.
    ("kunstmuseum-bonn", "museumssonntag"):
        "bonn-kunstmuseum-museumssonntag",
    ("bonn-de-events", "freiereintrittinskunstmuseumbonn"):
        "bonn-kunstmuseum-museumssonntag",
    ("beuel-net", "festderbeuelervereinepromenadenfest"):
        "beuel-2026-beuelfest-promenadenfest",
    ("beuel-net", "promenadenfestundbeuelfest"):
        "beuel-2026-beuelfest-promenadenfest",
    ("brueckenforum-bonn", "beuelfestundpromenadenfest"):
        "beuel-2026-beuelfest-promenadenfest",
    ("bonn-de-events", "repaircafeholzunddrechselarbeiten"):
        "repair-cafe-mva-woodworking",
    ("repair-cafes-bonn", "holzarbeitenunddrechselnimrepaircafemvabonn"):
        "repair-cafe-mva-woodworking",
    ("bonn-de-events", "repaircaferadschraubenundanderebasteleien"):
        "repair-cafe-mva-general",
    ("repair-cafes-bonn", "repaircafemvabonnfahrradgeraetenaehen"):
        "repair-cafe-mva-general",
    ("bonn-de-events", "akkordeonkonzertvonbonnakko"):
        "hardtberg-bonnakko-concert",
    (
        "hardtberg-kultur",
        "gastkonzertensemblebonnakkomagischeklaengeauftastenundknoepfen",
    ): "hardtberg-bonnakko-concert",
    ("bonn-de-events", "lukasrietzschelsanditz"):
        "haus-der-geschichte-sanditz",
    ("haus-der-geschichte", "buchvorstellungsanditzlukasrietzschel"):
        "haus-der-geschichte-sanditz",
    (
        "pantheon-bonn",
        "diegeschwisterpfisterpraesentierenurslipfisterpeggymarchfrauhuggenbergerundich",
    ): "pantheon-ursli-pfister-peggy-march",
    (
        "bonn-de-events",
        "urslipfisterundjoroloffbandpeggymarchfrauhuggenbergerundichmusikshow",
    ): "pantheon-ursli-pfister-peggy-march",
    ("rathausmusik", "musikaufderrathaustreppetheroots"):
        "rathausmusik-2026-09-10-primary",
    ("beuel-net", "musikaufderrathaustreppethecottiesbeatrb"):
        "rathausmusik-2026-09-10-primary",
    # Reviewed 2026-10-20: Theater Bonn plays 25.10. at 18:00; Bonn.de's
    # mirror of the production says 19:30.
    ("theater-bonn", "dieleidendesjungenwerther"): "theater-bonn-werther",
    ("bonn-de-events", "dieleidendesjungenwerther"): "theater-bonn-werther",
    # Reviewed 2026-10-20: the ADFC page runs the Quartiersmanagement's
    # workshop the Repair Cafés list. Its header says Ellesdorfer Straße 50,
    # its own copy "Garage an der Ellesdorfer Str. 40".
    ("repair-cafes-bonn", "fahrradselbsthilfewerkstattlannesdorf"):
        "lannesdorf-fahrrad-selbsthilfe-werkstatt",
    ("adfc-bonn", "fahrradselbsthilfewerkstattlannesdorfmehlem"):
        "lannesdorf-fahrrad-selbsthilfe-werkstatt",
    # Reviewed 2026-10-20: Bonn.de's "Fotowalk" is the Institut français and
    # LVR-LandesMuseum walk from Colmantstraße.
    ("institut-francais-bonn", "fotowalkfranzoesischesbonn"):
        "institut-francais-fotowalk",
    ("bonn-de-events", "fotowalk"):
        "institut-francais-fotowalk",
    # Reviewed 2026-10-24: Beuel.net lists the Gewerbegemeinschaft's
    # last-Sunday market (beuelhats.de) that Brückenforum runs on the square.
    ("brueckenforum-bonn", "flohundtroedelmarktbeuelerrathausplatz"):
        "beuel-rathausplatz-flohmarkt",
    ("beuel-net", "flohmarktambeuelerrathaus"):
        "beuel-rathausplatz-flohmarkt",
    # Reviewed 2026-11-23 (kirchenpavillon.ekir.de): one Lichtermarkt of the
    # Kirchenpavillon on the Xtra-Platz at Kaiserplatz; Bonn.de titles it by year.
    ("bonn-de-events", "lichtermarkt2026"):
        "bonn-kaiserplatz-lichtermarkt",
    ("veranstaltungen-bonn-submission", "lichtermarktamkaiserplatz"):
        "bonn-kaiserplatz-lichtermarkt",
}


# Alias families whose publishers are reviewed to disagree on the start clock
# or house number of one occurrence, mapped to the source whose facts were
# confirmed. They fold across those conflicts when two sources list the family
# on the same day, and the confirmed source's record wins.
_REVIEWED_SOURCE_CONFLICT_FAMILIES = {
    "bonn-bitcircus-linkup-2027-01-01": "bitcircus101",
    "bonn-friedenskirche-blaeserkonzert-2026": "bonn-de-events",
    "theater-bonn-werther": "theater-bonn",
    "bonn-turing-matinee-2027-01-10": "theater-bonn",
    "bonn-operngala-aids-stiftung-2026": "bonn-de-events",
    "bonn-daniel-hope-tauftagskonzert-2026": "bonn-de-events",
    "bonn-brotfabrik-sleep-2026-12-30": "brotfabrik-bonn",
    "bonn-brotfabrik-sommer-2027-01-10": "brotfabrik-bonn",
    "bonn-golda-schultz-2027-01-08": "beethoven-haus-bonn",
    "bonn-tanzhaus-galaball-2026": "bonn-de-events",
    "alfter-winterwerkstatt-tours-2026-27": "bonn-de-events",
    "alfter-martin-timm-2027-01-04": "bornheim-events",
    "alfter-kraftzeit-2026-12-28": "bonn-de-events",
    "lannesdorf-fahrrad-selbsthilfe-werkstatt": "repair-cafes-bonn",
    "bonn-moehneverzaell-2027-01-09": "bonn-de-events",
    "bonn-moehneverzaell-2027-01-16": "bonn-de-events",
    "bonn-karneval-busrundfahrt-2027-01-17": "bonn-de-events",
}


_FRIEDENSKIRCHE_ADVENT_CONCERT_PUBLISHERS = {
    ("bonn-de-events", "blaeserkonzertzum4adventauchzummitsingen"): (
        "https://www.bonn.de/veranstaltungskalender/veranstaltungen/hauptkalender/"
        "extern/Blaeserkonzert-zum-4.Advent-auch-zum-Mitsingen-"
    ),
    ("veranstaltungen-bonn-submission", "adventskonzertderblaeser"):
        "https://friedenskirche-bonn.ekir.de/inhalt/2026-11-blaeserkonzert",
}


_BONN_CITY_EXTERNAL = "https://www.bonn.de/veranstaltungskalender/veranstaltungen/hauptkalender/extern/"
_BROTFABRIK_PERFORMANCES = {
    "2026-12-30T20:00+01:00": ("bonn-brotfabrik-sleep-2026-12-30", {
        "bonn-de-events": _BONN_CITY_EXTERNAL + "SLEEP-CONCERT",
        "brotfabrik-bonn": "https://www.brotfabrik-theater.de/sleep-concert",
    }),
    "2027-01-10T15:00+01:00": ("bonn-brotfabrik-sommer-2027-01-10", {
        "bonn-de-events": _BONN_CITY_EXTERNAL + "Ein-Sommernachtstraum-Generation-Zukunft-e.V",
        "brotfabrik-bonn": "https://www.brotfabrik-theater.de/ein-sommernachtstraum",
    }),
}


_GOLDA_SCHULTZ_RECITAL_PUBLISHERS = {
    "beethoven-haus-bonn": "https://www.beethoven.de/de/termine/view/5118219190796288/Liederabend",
    "bonn-de-events": (
        "https://www.bonn.de/veranstaltungskalender/veranstaltungen/hauptkalender/"
        "extern/Liederabend-januar2027"
    ),
}


# The listings name the same 7 January tour and registration contact.
# The Gedenkstätte's own listing supplies the meeting point and schedule.
_BONN_MEDICAL_HISTORY_WALK_PUBLISHERS = {
    ("bonn-de-events", "https://www.bonn.de/veranstaltungskalender/veranstaltungen/hauptkalender/"
     "extern/kostenloser-Stadtrundgang-"): 1,
    ("bundeskunsthalle", "https://www.bundeskunsthalle.de/veranstaltungen/detail/10504"): 2,
    ("bonn-de-events", "https://www.bonn.de/veranstaltungskalender/veranstaltungen/hauptkalender/"
     "gedenkstaette/medizinverbrechen-und-ns-krankenmorde-in-bonn"): 3,
}

_ARAKAWA_INSTALLATION_PUBLISHERS = {
    ("bundeskunsthalle", "eiarakawanashmegapleasedrawfreely"):
        "https://www.bundeskunsthalle.de/en/ei-arakawa-nash",
    ("bonn-de-events", "megapleasedrawfreelyvonundmiteiarakawanash"):
        "https://www.bonn.de/veranstaltungskalender/veranstaltungen/hauptkalender/"
        "extern/Mega-Please-Draw-Freely-von-und-mit-Ei-Arakawa-Nash-",
}

_TANZHAUS_GALABALL_PUBLISHERS = {
    ("bonn-de-events", "galaball2026"):
        "https://www.bonn.de/veranstaltungskalender/veranstaltungen/hauptkalender/extern/Galaball-2026",
    ("brueckenforum-bonn", "tanzballtanzhausbonn"):
        "https://www.brueckenforum.de/events/tanzball-tanzhaus-bonn",
}


#: Organisers publishing their own complete programme across several stages or
#: rooms (single-venue organisers are recognised by venue ID = source ID).
#: Reviewed 2026-11-07 from the feed's sources with two to eight venues.
ORGANISER_PROGRAMME_SOURCE_IDS = frozenset({
    "bonner-m-nster-musik", "brotfabrik-bonn", "haus-der-geschichte", "haus-der-springmaus",
    "institut-francais-bonn", "junges-theater-bonn", "kruemelbuehne-bonn", "kunstrasen-bonn",
    "literaturhaus-bonn", "museum-koenig-bonn", "pantheon-bonn", "theater-bonn", "vhs-bonn",
    "volkssternwarte-bonn",
})


_REUSED_OVERVIEW_LINK_THRESHOLD = 5


_CITYWIDE_VENUE_ALIAS_FAMILIES = {
    "street-food-festival": (
        frozenset({
            "theaterplatz",
            "bad godesberg",
            "bad godesberg innenstadt",
            "bad godesberger innenstadt",
            "innenstadt bad godesberg",
        }),
    ),
}


_REVIEWED_VENUE_ALIAS_FAMILIES = (
    frozenset({
        "moehneplatz bonn beuel", "moehneplatz", "rathaustreppe",
        "beueler rathaustreppe", "beueler rathaus", "beueler rathausplatz",
        "rathaus beuel",
    }),
    frozenset({
        "sieglarer marktplatz", "marktplatz sieglar", "troisdorf sieglar",
    }),
    # Reviewed 2026-11-05: Stadtmarketing places the Stoffmarkt on the
    # Theaterplatz, Bonn.de names only the Bad Godesberg town centre.
    frozenset({
        "theaterplatz", "bad godesberger innenstadt", "bad godesberg innenstadt",
        "innenstadt bad godesberg",
    }),
    # Reviewed 2026-11-07: bonn.de names the museum library (with its typo) for the LVR's Objektbegutachtung.
    frozenset({
        "lvr landesmuseum bonn", "bibliothek des lvr landesmuseums bonn", "bibliothek des lvr landesmusuems bonn",
    }),
    # Reviewed 2026-11-07: Siegburg's calendar and bonn.de name the same room at Kaiserstraße 130 differently.
    frozenset({"kuenstlerischer projektraum", "projektraum fuer zeitgenoessische kunst"}),
)


_VENUE_LOCATION_FIELDS = (
    "venue_id",
    "venue_address",
    "venue_district",
    "venue_type",
    "venue_latitude",
    "venue_longitude",
    "distance_km",
    "location_confidence",
    "location_source",
)


def source_authority(source: str) -> int:
    """Rank direct/local publishers above aggregators."""
    normalized = " ".join((source or "").casefold().split())
    # Annual district permissions are discovery leads, not current event
    # confirmations. Every independently imported duplicate takes precedence.
    if "bonn district festivals" in normalized:
        return 0
    if any(marker in normalized for marker in _AGGREGATOR_SOURCE_MARKERS):
        return 1
    if any(marker in normalized for marker in _MARKET_DIRECTORY_SOURCE_MARKERS):
        return 1
    if (
        normalized in _CIVIC_AGGREGATOR_SOURCE_EXACT
        or any(marker in normalized for marker in _CIVIC_AGGREGATOR_SOURCE_MARKERS)
    ):
        return 2
    return 3
