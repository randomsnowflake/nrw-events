import json
import subprocess
import sys
import tempfile
import unicodedata
import unittest
from pathlib import Path
from unittest import mock

from nrw_events.deduplication import deduplicate
from nrw_events.identity import assign_event_ids
from nrw_events.identity_reconciliation import _reconcile_published_ids
from nrw_events.normalization import (
    VENUE_REGISTRY,
    VERIFIED_VENUE_LOCATIONS,
    resolve_venue,
)
from nrw_events.validation import canonicalize_event, validate_event

from scripts import audit_venue_locations, enrich_verified_venue_locations


def event(**overrides):
    candidate = {
        "title": "Testtermin",
        "source": "Test",
        "start_date": "2026-08-05",
        "end_date": "2026-08-05",
        "city": "Bonn",
        "venue": "",
        "description": "",
        "price": "",
        "link": "https://example.test/event",
        "score": 1.0,
        "distance_km": 0,
    }
    candidate.update(overrides)
    return candidate


class VenueRegistryTests(unittest.TestCase):
    def test_record_fair_alias_requires_the_brueckenforum_address(self):
        label = "SCHALLPLATTENBÖRSE Bonn"
        address = "Friedrich-Breuer-Straße 17 53225 Bonn, Beuel"
        self.assertEqual(resolve_venue(f"{label}, {address}", "Bonn").venue_id, "brueckenforum-bonn")
        for value, city in ((label, "Bonn"), (f"{label}, Kaiserplatz 1, 53113 Bonn", "Bonn"),
                            (f"{label}, {address}", "Köln")):
            with self.subTest(value=value, city=city):
                self.assertEqual(resolve_venue(value, city).venue_id, "")

    def test_record_fair_duplicates_merge_without_losing_other_occurrences(self):
        market = validate_event(event(
            event_id="schallplattenboerse-bonn-b433802eb3", title="Schallplattenbörse Bonn",
            source="marktcom", source_id="marktcom", venue="SCHALLPLATTENBÖRSE Bonn",
            venue_address="Friedrich-Breuer-Straße 17 53225 Bonn, Beuel",
            start_date="2026-10-25", end_date="2026-10-25", category_key="market",
            link="https://www.marktcom.de/veranstaltung/record-fair",
        ))
        richer = event(
            event_id="schallplattenboerse-d7a1c8bbfd", title="Schallplattenbörse",
            source="Brückenforum Bonn", source_id="brueckenforum-bonn", venue="Brückenforum Bonn",
            start_date="2026-10-25", end_date="2026-10-25", category_key="market",
            time="11:00–16:00", price="5 Euro", link="https://www.brueckenforum.de/events/schallplattenboerse/",
        )
        [merged] = deduplicate([market, validate_event(richer)])
        self.assertEqual((merged.venue_id, merged.time, merged.price), ("brueckenforum-bonn", "11:00–16:00", "5 Euro"))
        self.assertEqual(set(merged.source_links), {market.link, richer["link"]})
        previous = {"events": [
            {**market.to_dict(), "event_id": "schallplattenboerse-bonn-b433802eb3", "venue": "SCHALLPLATTENBÖRSE Bonn", "venue_id": ""},
            richer,
        ]}
        [published] = assign_event_ids(_reconcile_published_ids([merged], previous))
        self.assertEqual(published["event_id"], "schallplattenboerse-d7a1c8bbfd")
        self.assertIn("schallplattenboerse-bonn-b433802eb3", published["previous_event_ids"])
        for patch in ({"start_date": "2026-11-08", "end_date": "2026-11-08"}, {"title": "Mädelsflohmarkt"}):
            with self.subTest(patch=patch):
                self.assertEqual(len(deduplicate([market, validate_event({**richer, **patch})])), 2)

    def test_generic_alias_requires_a_city(self):
        self.assertEqual(resolve_venue("Marktplatz", "").venue_id, "")
        self.assertEqual(
            resolve_venue("Marktplatz", "Siegburg").venue_id,
            "siegburg-marktplatz",
        )

    def test_room_or_tent_after_double_slash_uses_the_verified_place(self):
        venue = resolve_venue("Münsterplatz // Europazelt", "Bonn")

        self.assertEqual((venue.venue_latitude, venue.venue_longitude), (50.7341797, 7.099188))
        self.assertEqual(resolve_venue("Münsterplatz // Europazelt", "Köln").venue_latitude, None)

    def test_mva_calendar_label_resolves_to_repair_cafe(self):
        venue = resolve_venue("MVA - Müllverwertungsanlage", "Bonn")

        self.assertEqual(venue.venue, "Repair Café MVA Bonn")
        self.assertEqual(venue.venue_id, "repair-cafe-mva-bonn")

    def test_salsa_stadtbefestigung_label_resolves_to_alter_zoll(self):
        # Salsa in Bonn names the cannons on the bastion "Bonner Stadtbefestigung"
        # and only carries "Alter Zoll" in the street field the detail pass adds.
        venue = resolve_venue("Bonner Stadtbefestigung, Stadtbefestigung Alter Zoll 53113 Bonn", "Bonn")

        self.assertEqual(venue.venue_id, "stadtgarten-alter-zoll-bonn")
        self.assertEqual(resolve_venue("Bonner Stadtbefestigung", "Köln").venue_id, "")

    def test_theater_bonn_main_stage_and_bonn_de_opera_are_one_occurrence(self):
        # 2026-10-18: Theater Bonn lists "Opernhaus Bühne", bonn.de "Oper Bonn".
        self.assertEqual(resolve_venue("Opernhaus Bühne", "Bonn").venue_id, "oper-bonn")
        self.assertEqual(resolve_venue("Opernhaus", "Bonn").venue_id, "oper-bonn")
        self.assertEqual(resolve_venue("Opernhaus", "Köln").venue_id, "")
        self.assertEqual(resolve_venue("Opernhaus Foyer", "Bonn").venue_id, "")
        self.assertEqual(resolve_venue("Oper Foyerbühne", "Bonn").venue_id, "")  # a separate stage
        theater = validate_event(event(
            title="Das Mädchen aus dem goldenen Westen", source="Theater Bonn", source_id="theater-bonn",
            start_date="2026-10-18", end_date="2026-10-18", time="18:00", venue="Opernhaus Bühne",
            category_key="stage", link="https://www.theater-bonn.de/de/programm/das-madchen-aus-dem-goldenen-westen/234664",
        ))
        city_calendar = validate_event(event(
            title="Das Mädchen aus dem Goldenen Westen", source="Bonn.de Events", source_id="bonn-de-events",
            start_date="2026-10-18", end_date="2026-10-18", time="18:00–20:45", venue="Oper Bonn",
            category_key="stage", link="https://www.bonn.de/veranstaltungskalender/das-maedchen-aus-dem-goldenen-westen.php",
        ))

        [merged] = deduplicate([city_calendar, theater])

        self.assertEqual((merged.source_id, merged.venue_id), ("theater-bonn", "oper-bonn"))

    def test_st_josef_beuel_has_verified_structured_location(self):
        venue = resolve_venue("St. Josef Beuel", "Bonn-Beuel")

        self.assertEqual(venue.venue_id, "st-josef-beuel")
        self.assertEqual(venue.venue_address, "Hermannstraße 35, 53225 Bonn")
        self.assertEqual(venue.venue_type, "church")
        self.assertAlmostEqual(venue.venue_latitude or 0, 50.7369187)
        self.assertAlmostEqual(venue.venue_longitude or 0, 7.1177258)

    def test_distinguishes_the_beuel_square_church_and_parish_hall(self):
        for title, venue, address, venue_id, expected in (
            ("Beueler Nikolausmarkt 2026", "St. Josef Beuel", "Hermannstraße 35", "st-josef-beuel", "josefplatz-beuel"),
            ("Flohmarkt", "Pfarrkirche St. Josef", "Joseph-Platz, 53225 Bonn", "st-josef-beuel", "josefplatz-beuel"),
            ("Martinslieder", "Tisch der Vielfalt", "", "", "josefplatz-beuel"),
            ("Flohmarkt", "Beueler Josef Platz", "", "", "josefplatz-beuel"),
            ("Flohmarkt", "St.-Josephs-Platz", "", "", "josefplatz-beuel"),
            ("Weihnachtsbasar / Christmas Bazaar", "Pfarrheim St. Josef", "An St. Josef 19a, 53225 Bonn", "", "pfarrheim-st-josef-beuel"),
            ("Familiengottesdienst zum Nikolausmarkt", "St. Josef Beuel", "", "", "st-josef-beuel"),
        ):
            with self.subTest(title=title, venue=venue):
                result = validate_event(event(title=title, venue=venue, venue_address=address, venue_id=venue_id))
                self.assertEqual(result.venue_id, expected)
        self.assertFalse(resolve_venue("Joseph-Platz", "Köln").venue_id)
        self.assertFalse(resolve_venue("Vorplatz St. Joseph", "Bonn-Geislar").venue_id)
        self.assertFalse(resolve_venue("Pfarrheim St. Joseph", "Bonn-Geislar").venue_id)

    def test_verified_asbach_trailhead_parking_resolves_outside_known_city_table(self):
        venue = resolve_venue("Parkplatz Bennau an der L 272", "Asbach")

        self.assertEqual(venue.venue, "Parkplatz Bennau an der L 272")
        self.assertEqual(venue.venue_address, "L 272, 53567 Asbach")
        self.assertAlmostEqual(venue.venue_latitude or 0, 50.6655, places=4)
        self.assertAlmostEqual(venue.venue_longitude or 0, 7.39594, places=4)

    def test_asbach_parking_proposal_and_registry_reference_the_verified_osm_way(self):
        root = Path(__file__).resolve().parents[1]
        proposals = json.loads(
            (root / "scripts/venue_geocoding_proposals.json").read_text(encoding="utf-8")
        )["proposals"]
        registry = json.loads(
            (root / "scripts/nrw_events/verified_venue_locations.json").read_text(encoding="utf-8")
        )["locations"]
        key = ("Asbach", "Parkplatz Bennau an der L 272")
        proposal = next(item for item in proposals if (item["city"], item["venue"]) == key)
        location = next(item for item in registry if (item["city"], item["venue"]) == key)

        self.assertEqual(proposal["match"]["osmUrl"], "https://www.openstreetmap.org/way/379381601")
        self.assertEqual(proposal["evidence"]["osmUrl"], proposal["match"]["osmUrl"])
        self.assertEqual(location["evidence"]["osmUrl"], proposal["match"]["osmUrl"])
        self.assertEqual(
            (proposal["match"]["latitude"], proposal["match"]["longitude"]),
            (location["latitude"], location["longitude"]),
        )

    def test_nfd_venue_name_resolves_like_its_nfc_equivalent(self):
        nfd_name = unicodedata.normalize("NFD", "Werkstattbühne")

        venue = resolve_venue(nfd_name, "Bonn")

        self.assertEqual(venue.venue, "Werkstattbühne")
        self.assertEqual(venue.venue_id, "werkstattbuehne-bonn")
        self.assertAlmostEqual(venue.venue_latitude or 0, 50.7363281468)

    def test_place_per_day_stays_one_visible_text_without_a_merged_address(self):
        # Universität Bonn, "Fragmente im Fokus" (2026-10-01/02): two days, two places.
        value = "Donnerstag: Rabinstraße 8, 53111 Bonn, Seminarraum 4; Freitag: CERC, Konrad-Zuse-Platz 1-3, 53227 Bonn"
        venue = resolve_venue(value, "Bonn")
        self.assertEqual((venue.venue, venue.venue_address, venue.venue_latitude), (value, "", None))
        single = resolve_venue("Donnerstag: Rabinstraße 8, 53111 Bonn", "Bonn")
        self.assertEqual(single.venue_address, "Rabinstraße 8, 53111 Bonn")

    def test_misspelled_source_street_resolves_through_the_reviewed_venue(self):
        # bonn.de spells Oppelner Straße "Opplener Str."; geocoders find nothing for it.
        venue = resolve_venue("Quartiersmanagement Neu-Tannenbusch, Opplener Str. 126b, 53119 Bonn", "Bonn-Tannenbusch")
        self.assertEqual(venue.coordinate_source, "verified_venue_locations")
        self.assertAlmostEqual(venue.venue_latitude or 0, 50.7501925)

    def test_umbrella_library_name_alone_invents_no_branch(self):
        venue = resolve_venue("Stadtbibliothek Bonn", "Bonn")
        self.assertEqual((venue.venue_address, venue.venue_latitude), ("", None))
        result = canonicalize_event(event(venue="Stadtbibliothek Bonn"))
        self.assertNotEqual(result["location_source"], "venue_registry")
        self.assertEqual(resolve_venue("Stadtteilbibliothek Auerberg", "Bonn").venue_address, "Warschauer Straße 66, 53117 Bonn")

    def test_registry_point_survives_only_a_matching_source_address(self):
        # Kulturraum Auerberg is registered at Kölnstraße 367, 53117 Bonn.
        pin = resolve_venue("Kulturraum Auerberg", "Bonn")
        registry_point = {"venue_latitude": pin.venue_latitude, "venue_longitude": pin.venue_longitude}
        same = canonicalize_event(event(
            venue="Kulturraum Auerberg", venue_address="Kölnstraße 367, 53117 Bonn",
            location_source="venue_registry", **registry_point,
        ))
        self.assertEqual((same["venue_latitude"], same["location_source"]), (pin.venue_latitude, "venue_registry"))

        other = canonicalize_event(event(
            venue="Kulturraum Auerberg", venue_address="Mülheimer Platz 1, 53111 Bonn",
            location_source="venue_registry", **registry_point,
        ))
        self.assertEqual(other["venue_address"], "Mülheimer Platz 1, 53111 Bonn")
        self.assertIsNone(other["venue_latitude"])
        self.assertNotEqual(other["location_source"], "venue_registry")

    def test_house_number_ranges_and_spelling_variants_are_one_building(self):
        from nrw_events.normalization import addresses_conflict
        self.assertFalse(addresses_conflict("Bonngasse 22-24, 53111 Bonn", "Bonngasse 22–24 53111"))
        self.assertFalse(addresses_conflict("Friederich-Breuer-Str. 17, 53225 Bonn", "Friedrich-Breuer-Straße 17, 53225 Bonn"))
        self.assertFalse(addresses_conflict("Münsterplatz, 53111 Bonn", "Bonngasse 22, 53111 Bonn"))
        self.assertTrue(addresses_conflict("Moltkestraße 2-8, 53173 Bonn", "Moltkestraße 41, 53173 Bonn"))
        self.assertTrue(addresses_conflict("Oppelner Str. 128, 53119 Bonn", "Warschauer Straße 66, 53117 Bonn"))
        self.assertFalse(addresses_conflict("Amt Burggraben 18, 53121 Bonn", "Am Burggraben 18, 53121 Bonn"))
        # Same postcode and number on another street is another building (Codex review, PR #419).
        self.assertTrue(addresses_conflict("Roitzheimer Str. 22, 53879 Euskirchen", "HIT Georgstr. 22, 53879 Euskirchen"))
        self.assertIsNone(resolve_venue("Flohmarkt, Roitzheimer Str. 22, 53879 Euskirchen", "Euskirchen").venue_latitude)
        self.assertFalse(addresses_conflict("Breite Straße 107a, 53111 Bonn", "Breitestraße 107a, 53111 Bonn"))
        self.assertTrue(addresses_conflict("Renoisstraße 1b, 53129 Bonn", "Renoisstraße 1a, 53129 Bonn"))
        # A city after the number without a comma is no suffix: "160 Bonn" is 160, not 160b.
        self.assertFalse(addresses_conflict("Adenauerallee 160 Bonn", "Adenauerallee 160, 53113 Bonn"))
        self.assertFalse(addresses_conflict("Kaiserplatz 1 a, 53113 Bonn", "Kaiserplatz 1a, 53113 Bonn"))
        self.assertIsNotNone(resolve_venue("Museum Koenig, Adenauerallee 160 Bonn", "Bonn").venue_latitude)

    def test_street_named_after_a_town_is_no_venue(self):
        self.assertEqual(resolve_venue("Aachener Str. 47, 53359 Rheinbach", "Rheinbach").venue, "")
        self.assertEqual(resolve_venue("Pantheon, Siegburger Straße 42", "Bonn").venue, "Pantheon Theater")

    def test_registry_rebuild_is_diff_free(self):
        root = Path(__file__).resolve().parents[1]
        completed = subprocess.run(
            [
                sys.executable,
                str(root / "scripts/build_verified_venue_locations.py"),
                str(root / "scripts/venue_geocoding_proposals.json"),
                "--registry", str(root / "scripts/nrw_events/verified_venue_locations.json"),
                "--decisions", str(root / "scripts/venue_geocoding_audit.json"),
                "--check",
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)

    def test_registry_check_does_not_trust_existing_checked_at(self):
        root = Path(__file__).resolve().parents[1]
        registry = json.loads(
            (root / "scripts/nrw_events/verified_venue_locations.json").read_text(encoding="utf-8")
        )
        registry["locations"][0]["checkedAt"] = "1999-01-01"
        with tempfile.TemporaryDirectory() as directory:
            candidate = Path(directory) / "registry.json"
            candidate.write_text(json.dumps(registry), encoding="utf-8")
            completed = subprocess.run(
                [
                    sys.executable,
                    str(root / "scripts/build_verified_venue_locations.py"),
                    str(root / "scripts/venue_geocoding_proposals.json"),
                    "--registry", str(candidate),
                    "--decisions", str(Path(directory) / "decisions.json"),
                    "--check",
                ],
                check=False,
                capture_output=True,
                text=True,
            )

        self.assertNotEqual(completed.returncode, 0)

    def test_audit_generator_marks_only_unresolved_venues_as_candidates(self):
        payload = audit_venue_locations.audit_payload([
            {"title": "Known", "city": "Bonn", "venue": "TiK Theater Im Keller", "link": "https://example.test/1"},
            {"title": "Unknown", "city": "Bonn", "venue": "Invented Test Hall", "link": "https://example.test/2"},
        ])
        classifications = {item["venue"]: item["classification"] for item in payload["candidates"]}
        self.assertEqual(classifications["TiK Theater Im Keller"], "verified")
        self.assertEqual(classifications["Invented Test Hall"], "candidate")

    def test_cityless_verified_lookup_requires_a_registrywide_unique_name(self):
        self.assertIsNone(resolve_venue("Katharinenhof", "").venue_latitude)
        self.assertIsNotNone(resolve_venue("Katharinenhof", "Bonn").venue_latitude)

    def test_snapshot_enrichment_reports_verified_source_and_reapplies_radius(self):
        event = {"venue": "Mehrzweckhalle Lantershofen", "city": "Grafschaft", "location_confidence": "unresolved"}
        with tempfile.TemporaryDirectory() as directory:
            feed = Path(directory) / "feed.json"
            feed.write_text(json.dumps({"events": [event]}), encoding="utf-8")
            with mock.patch.object(sys, "argv", ["enrich", str(feed)]):
                enrich_verified_venue_locations.main()
            enriched = json.loads(feed.read_text(encoding="utf-8"))["events"][0]
            self.assertEqual(enriched["location_source"], "verified_venue_locations")

            feed.write_text(json.dumps({"events": [event]}), encoding="utf-8")
            with mock.patch.object(enrich_verified_venue_locations.common, "MAX_RADIUS_KM", 0.01), \
                    mock.patch.object(sys, "argv", ["enrich", str(feed)]):
                enrich_verified_venue_locations.main()
            self.assertEqual(json.loads(feed.read_text(encoding="utf-8"))["events"], [])

    def test_registry_ids_and_aliases_are_unique(self):
        ids = [record.id for record in VENUE_REGISTRY]
        aliases = [
            alias.casefold()
            for record in VENUE_REGISTRY
            for alias in (record.display_name, *record.aliases)
        ]

        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(len(aliases), len(set(aliases)))

    def test_verified_map_locations_are_unique_per_city_and_name(self):
        keys = [
            (record.city.casefold(), record.venue.casefold())
            for record in VERIFIED_VENUE_LOCATIONS
        ]

        self.assertEqual(len(keys), len(set(keys)))

    def test_official_alias_replaces_address_blob_with_structured_fields(self):
        canonical = canonicalize_event(event(
            venue="kleines theater, Koblenzer Str. 78, Bonn, 53177, Deutschland",
        ))

        self.assertEqual(canonical.venue, "Kleines Theater Bad Godesberg")
        self.assertEqual(canonical.venue_id, "kleines-theater-bad-godesberg")
        self.assertEqual(canonical.venue_address, "Koblenzer Straße 78, 53177 Bonn")
        self.assertEqual(canonical.venue_district, "Bonn-Bad Godesberg")
        self.assertEqual(canonical.venue_type, "theater")
        self.assertAlmostEqual(canonical.venue_latitude or 0, 50.6808563311)
        self.assertEqual(canonical.location_source, "venue_registry")

    def test_unknown_address_is_separated_without_inventing_an_identity(self):
        canonical = canonicalize_event(event(
            city="Much",
            venue="Jugendzentrum Much, Klosterstraße 4a, 53804 Much",
        ))

        self.assertEqual(canonical.venue, "Jugendzentrum Much")
        self.assertEqual(canonical.venue_address, "Klosterstraße 4a, 53804 Much")
        self.assertEqual(canonical.venue_id, "")
        self.assertEqual(canonical.venue_type, "")

    def test_city_placeholder_is_removed_when_an_address_follows(self):
        resolved = resolve_venue(
            "Bad Honnef, Quellenstraße 2, 53604 Bad Honnef", "Bad Honnef")

        self.assertEqual(resolved.venue, "")
        self.assertEqual(
            resolved.venue_address, "Quellenstraße 2, 53604 Bad Honnef")

    def test_postcode_and_trailing_city_are_coalesced(self):
        resolved = resolve_venue(
            "Beethovenhalle Bonn, Wachsbleiche 16, Bonn, 53111", "Bonn")

        self.assertEqual(resolved.venue, "Beethovenhalle Bonn")
        self.assertEqual(resolved.venue_address, "Wachsbleiche 16, 53111 Bonn")

    def test_prestructured_unknown_address_survives_validation(self):
        canonical = canonicalize_event(event(
            venue="Jugendzentrum Much",
            city="Much",
            venue_address="Klosterstraße 4a, 53804 Much",
        ))

        self.assertEqual(canonical.venue, "Jugendzentrum Much")
        self.assertEqual(canonical.venue_address, "Klosterstraße 4a, 53804 Much")

    def test_city_placeholder_is_empty_but_registered_park_survives(self):
        self.assertEqual(resolve_venue("Brühl", "Brühl").venue, "")
        rheinaue = resolve_venue("Rheinaue", "Rheinaue")
        self.assertEqual(rheinaue.venue, "Rheinaue")
        self.assertEqual(rheinaue.venue_id, "rheinaue-bonn")

    def test_bikini_beach_has_primary_source_address_and_coordinates(self):
        venue = resolve_venue("Bikini Beach", "Bonn")

        self.assertEqual(venue.venue_id, "bikini-beach-bonn")
        self.assertEqual(venue.venue_address, "Karl-Duwe-Straße 1, 53227 Bonn")
        self.assertAlmostEqual(venue.venue_latitude or 0, 50.7155999)
        self.assertAlmostEqual(venue.venue_longitude or 0, 7.1566788)

    def test_verified_location_adds_map_point_without_public_venue_id(self):
        venue = resolve_venue("Mehrzweckhalle Lantershofen", "Grafschaft")

        self.assertEqual(venue.venue, "Mehrzweckhalle Lantershofen")
        self.assertEqual(venue.venue_id, "")
        self.assertEqual(
            venue.venue_address,
            "Graf-Blankard-Str. 25, 53501 Grafschaft-Lantershofen",
        )
        self.assertAlmostEqual(venue.venue_latitude or 0, 50.55506)
        self.assertAlmostEqual(venue.venue_longitude or 0, 7.1031)

    def test_verified_location_is_scoped_to_its_municipality(self):
        venue = resolve_venue("Mehrzweckhalle Lantershofen", "Köln")

        self.assertIsNone(venue.venue_latitude)

    def test_verified_location_can_complete_a_canonical_venue(self):
        venue = resolve_venue("Museum Koenig Bonn", "Bonn")

        self.assertEqual(venue.venue_id, "museum-koenig-bonn")
        self.assertAlmostEqual(venue.venue_latitude or 0, 50.7221437)
        self.assertAlmostEqual(venue.venue_longitude or 0, 7.1134825)

    def test_siegburg_marktplatz_aliases_share_one_stable_identity_and_point(self):
        for label in (
            "Marktplatz",
            "Marktplatz Siegburg",
            "Siegburger Marktplatz",
            "Denkmal am Markt",
        ):
            venue = resolve_venue(label, "Siegburg")
            self.assertEqual(venue.venue, "Marktplatz Siegburg")
            self.assertEqual(venue.venue_id, "siegburg-marktplatz")
            self.assertAlmostEqual(venue.venue_latitude or 0, 50.79706)
            self.assertAlmostEqual(venue.venue_longitude or 0, 7.20717)

    def test_burg_wissem_is_an_exact_registered_place(self):
        burg = resolve_venue("Burg Wissem", "Troisdorf")

        self.assertEqual(burg.venue_id, "burg-wissem")
        self.assertAlmostEqual(burg.venue_latitude or 0, 50.8174198)

    def test_new_page_venues_have_stable_identities_and_exact_points(self):
        cases = (
            ("Stadtgarten am Alten Zoll", "Bonn", "stadtgarten-alter-zoll-bonn", 50.7345375),
            ("Museum Koenig", "Bonn", "museum-koenig-bonn", 50.7221437),
            ("August Macke Haus", "Bonn", "museum-august-macke-haus", 50.7374719),
            ("Treff Kassenraum Schloss Augustusburg", "Brühl", "schloss-augustusburg-bruehl", 50.8284022),
            ("Pferderennbahn Parkplatz", "Köln", "pferderennbahn-parkplatz-koeln", 50.9844437),
            ("Trödelscheune Waldbröl", "Waldbröl", "troedelscheune-waldbroel", 50.8963377),
        )

        for label, city, venue_id, latitude in cases:
            with self.subTest(label=label):
                venue = resolve_venue(label, city)
                self.assertEqual(venue.venue_id, venue_id)
                self.assertAlmostEqual(venue.venue_latitude or 0, latitude)

    def test_alter_and_alten_zoll_share_the_venue_but_not_the_rhine_dock(self):
        for label in ("Alter Zoll", "Alten Zoll", "Stadtgarten am Alten Zoll"):
            with self.subTest(label=label):
                venue = resolve_venue(label, "Bonn")
                self.assertEqual(venue.venue_id, "stadtgarten-alter-zoll-bonn")

        dock = resolve_venue("Bonn Alter Zoll - Landebrücke 4", "Bonn")
        self.assertNotEqual(dock.venue_id, "stadtgarten-alter-zoll-bonn")

    def test_augustusburg_room_label_and_parent_share_one_identity(self):
        parent = resolve_venue("Schloss Augustusburg - UNESCO-Welterbe", "Brühl")
        meeting_point = resolve_venue("Treff Kassenraum Schloss Augustusburg", "Brühl")

        self.assertEqual(parent.venue_id, "schloss-augustusburg-bruehl")
        self.assertEqual(meeting_point.venue_id, parent.venue_id)
        self.assertEqual(meeting_point.venue, "Schloss Augustusburg")

    def test_theaterplatz_keeps_its_verified_exact_point_without_a_page_identity(self):
        theaterplatz = resolve_venue("Theaterplatz", "Bonn-Bad Godesberg")

        self.assertFalse(theaterplatz.venue_id)
        self.assertAlmostEqual(theaterplatz.venue_longitude or 0, 7.1542197)

    def test_unknown_casing_is_preserved_instead_of_title_cased(self):
        resolution = resolve_venue("brauhaus im stiefel", "Bonn")

        self.assertEqual(resolution.venue, "brauhaus im stiefel")

    def test_explicit_registered_id_outranks_conflicting_source_text(self):
        resolution = resolve_venue(
            "temporary source label",
            "Bonn",
            explicit_id="bundeskunsthalle",
        )

        self.assertEqual(resolution.venue, "Bundeskunsthalle")
        self.assertEqual(resolution.venue_id, "bundeskunsthalle")

    def test_branch_addresses_remain_available_to_legacy_identity_rules(self):
        canonical = canonicalize_event(event(
            title="Flohmarkt am HIT-Markt",
            city="Troisdorf",
            venue="HIT-Markt, Spicher Straße 101, 53844 Troisdorf",
            category="Flohmarkt",
        ))

        self.assertEqual(canonical.venue, "HIT-Markt")
        self.assertEqual(canonical.venue_address, "Spicher Straße 101, 53844 Troisdorf")
        self.assertEqual(canonical.venue_id, "hit-markt-rotter-see")

    def test_generic_verified_venue_does_not_override_another_branch_address(self):
        canonical = canonicalize_event(event(
            title="Flohmarkt, HIT Roitzheimer Str. 117, 53879 Euskirchen",
            city="Euskirchen",
            venue="Flohmarkt",
            venue_address="HIT Roitzheimer Str. 117, 53879 Euskirchen",
            category="Flohmarkt",
        ))

        self.assertEqual(canonical.venue, "Flohmarkt")
        self.assertEqual(
            canonical.venue_address,
            "HIT Roitzheimer Str. 117, 53879 Euskirchen",
        )
        self.assertIsNone(canonical.venue_latitude)
        self.assertIsNone(canonical.venue_longitude)

    def test_generic_verified_venue_still_resolves_its_matching_branch_address(self):
        canonical = canonicalize_event(event(
            title="Flohmarkt, HIT Georgstr. 22, 53879 Euskirchen",
            city="Euskirchen",
            venue="Flohmarkt",
            venue_address="HIT Georgstr. 22, 53879 Euskirchen",
            category="Flohmarkt",
        ))

        self.assertEqual(
            canonical.venue_address,
            "HIT Georgstr. 22, 53879 Euskirchen",
        )
        self.assertAlmostEqual(canonical.venue_latitude or 0, 50.6539617)
        self.assertAlmostEqual(canonical.venue_longitude or 0, 6.7704394)


if __name__ == "__main__":
    unittest.main()
