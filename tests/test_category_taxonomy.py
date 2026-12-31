import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from nrw_events import category_taxonomy as taxonomy
from nrw_events.category_taxonomy import (
    CATEGORIES,
    categorize_event,
    category_cache_key,
    configure_fallback_cache,
)
from nrw_events.event_vocabulary import (
    MARKET_CLASSIFICATION_TERMS,
    MARKET_TERM_POLICIES,
    ROUTINE_MARKET_DROP_TERMS,
)
from nrw_events.validation import validate_event


class CategoryTaxonomyTests(unittest.TestCase):
    def test_collectors_and_costume_exchanges_are_markets(self):
        for title in (
            "21. Herseler Karnevalsbörse",
            "Briefmarken-, Münzen- & Ansichtskartenbörse Info- und Tauschtag",
            "Info- und Tauschtag für Ansichtskarten, Briefmarken und Münzen",
        ):
            self.assertEqual(categorize_event("karneval", title)["key"], "market")
        for title in ("Spielenachmittag und Puzzletauschbörse", "Seniorensitzung Bonner Stadtsoldaten-Corps"):
            self.assertNotEqual(categorize_event("karneval", title)["key"], "market")

    def test_afterparty_format_beats_market_context(self):
        for title in ("Abglühen | Christmas Market Afterparty", "After-Party zum Weihnachtsmarkt"):
            result = categorize_event("", title, "Wenn der Weihnachtsmarkt schließt, feiern wir weiter.")
            self.assertEqual(result["key"], "nightlife")
        for title in ("Weihnachtsmarkt mit Afterparty", "Flohmarkt und After-Party"):
            self.assertEqual(categorize_event("", title)["key"], "market")
        self.assertEqual(categorize_event("Kino", "Filmvorführung: Christmas Market Afterparty")["key"], "cinema")

    def test_staged_farce_outranks_wordplay_about_wine(self):
        description = "Eva Eiselt zeigt eine tragikomische Weihnachtsfarce in ihrer Paraderolle als Udo Fröhliche."
        self.assertEqual(categorize_event("", 'Eva Eiselt: "Wein achten"', description)["key"], "stage")
        self.assertEqual(categorize_event("", "Weinprobe im Kulturstall", description)["key"], "food")
        self.assertEqual(categorize_event("", "Wein ins Wochenende", "Eine kleine Farce im Weingut.")["key"], "food")

    def test_explicit_roleplaying_round_beats_cinema_metaphor(self):
        description = "Pen & Paper ist Kino im Kopf. Wir spielen ein gemeinsames Abenteuer."
        self.assertEqual(categorize_event("", "Pen & Paper-Rollenspielrunde: Mausritter", description)["key"], "activities")
        self.assertEqual(categorize_event("Kino", "Filmvorführung: Eine Rollenspielrunde", description)["key"], "cinema")

    def test_cabaret_hint_and_copy_beat_incidental_christmas_festival(self):
        copy = "Mitten in die schönste Zeit des Jahres schiebt sich das Weihnachtsfest. Die Kabarettisten packen aus."
        self.assertEqual(categorize_event("kabarett kleinkunst", "Fritz und Hermann – Weihnachtsspezial", copy)["key"], "stage")
        self.assertEqual(categorize_event("kabarett kleinkunst", "Weihnachtskonzert", copy)["key"], "concert")
        self.assertEqual(categorize_event("kabarett kleinkunst", "Weihnachtsspezial", "Wir feiern das Weihnachtsfest.")["key"], "festival")

    def test_live_ballet_and_demonstrations_outrank_incidental_art_and_music(self):
        for hint, title, description, expected in (
            ("Musik/Konzert, Tanz, Theater", "Grand Classic Ballet - der Nussknacker",
             "Ein Ballettklassiker zur Musik von Tschaikowsky.", "stage"),
            ("Musik/Konzert, Tanz, Theater", "Grand Classic Ballet - Schwanensee",
             "Das Ensemble tanzt zur Musik von Tschaikowsky.", "stage"),
            ("", "Ballett: Schwanensee", "", "stage"),
            ("Demo, Demonstration, Kultur", "Demo: Die Kultur in Bonn steht auf der Kippe",
             "Kunst, Museen und Ausstellungsräume. Demonstrieren Sie mit uns!", "activities"),
            ("", "Demonstration für den Erhalt der Kultur", "Kunst und Ausstellungen.", "activities"),
            ("", "Kundgebung für Kultur", "Kunst und Ausstellungen.", "activities"),
        ):
            with self.subTest(title=title):
                result = categorize_event(hint, title, description)
                self.assertEqual(result["key"], expected)
                self.assertEqual(result["confidence"], 0.95)
                previous = "concert" if expected == "stage" else "exhibition"
                event = validate_event({
                    "title": title, "description": description, "category": hint,
                    "source": "Test", "city": "Bonn", "start_date": "2026-11-14",
                    "venue": "Beethovenhalle", "link": "https://example.test/event", "score": 2,
                    "category_key": previous, "category_label": taxonomy.CATEGORY_BY_KEY[previous]["label"],
                    "category_confidence": 0.65, "category_reason": f"{previous}:description=kunst,musik",
                })
                self.assertEqual(event.category_key, expected)
                self.assertEqual(validate_event(event.to_dict()).category_key, expected)
                explicit = event.to_dict()
                explicit.update(category_key=previous, category_label=taxonomy.CATEGORY_BY_KEY[previous]["label"],
                                category_confidence=1.0, category_reason="source:locked-default:" + previous)
                self.assertEqual(validate_event(explicit).category_key, previous)

    def test_ballet_and_demo_rules_preserve_other_formats_and_source_decisions(self):
        for hint, title, description, venue, expected in (
            ("cinema-special", "Royal Ballet & Opera London Saison 2026/27 - Carmen", "", "Rex", "cinema"),
            ("Kino", "Royal Ballet: Schwanensee", "", "Kino", "cinema"),
            ("", "Filmvorführung: Ballett", "", "", "cinema"),
            ("", "Ballett-Workshop", "", "", "workshop"),
            ("", "Vortrag über Ballett", "", "", "talk"),
            ("", "Konzert: Musik aus dem Ballett", "", "", "concert"),
        ):
            with self.subTest(title=title):
                self.assertEqual(categorize_event(hint, title, description, venue=venue)["key"], expected)
        self.assertNotEqual(categorize_event("", "Demo: Technik", "Kunst und Ausstellungen.")["key"], "activities")
        self.assertNotEqual(categorize_event(
            "Workshop", "Demo: Software für Kunst und Ausstellungen", "Produktvorführung.",
        )["key"], "activities")
        self.assertNotEqual(categorize_event(
            "Workshop", "Demonstration: Neue Software", "Produktvorführung.",
        )["key"], "activities")
        self.assertEqual(categorize_event(
            "", "Ballett: Schwanensee", default_category_key="cinema", category_locked=True,
        )["key"], "cinema")

    def test_recognizes_source_backed_formats_missing_from_other(self):
        cases = [
            ("BV Holzlar: Vortragsreihe Thema Fusion", "", "talk"),
            ("Gemeinsame Jahrestagung: Funktionelle Neurologische Störungen", "", "talk"),
            ("Informationsabend Amateurfunk", "", "talk"),
            ("Infoveranstaltung Studium und Praktikum im Ausland", "", "talk"),
            ("Poster-Session", "Forschungsarbeiten vorstellen und Feedback erhalten.", "talk"),
            ("Brühl spricht! – Moderierter Bürgerdialog", "", "talk"),
            ("Tauschmarkt", "", "market"),
            ("Stoffencircus: Stoff- und Tuchmarkt", "", "market"),
            ("Kleidertauschparty", "", "market"),
            ("Pflanzentauschtag auf dem Kölner Platz", "", "market"),
            ("Kräuterwanderung", "", "outdoor"),
            ("Vor Ort: Aquarienbau", "Bei dieser Betriebsbesichtigung erhalten Sie Einblicke.", "outdoor"),
            ("Kardinalfehler | Komödie", "Eine Komödie in zwei Akten.", "stage"),
            ("Der tut's noch", "Polit-Kabarettist Winfried Schmickler zu Gast.", "stage"),
            ("Groovin‘", "Die DJs legen feinstes Vinyl auf.", "nightlife"),
            ("De Knippschaff – Ensemble", "Geschichten durch Mitsingkonzerte lebendig halten.", "concert"),
            ("Masterclass zu Gravitationswellen", "Interaktive Aufgaben mit Forschungsdaten.", "workshop"),
            ("Wachstücher herstellen", "Anmeldung erforderlich.", "workshop"),
            ("Natürliche Reinigungsmittel selbst herstellen", "", "workshop"),
            ("3. Spieltag: Dragons Rhöndorf vs BG Hessing Leitershofen", "Tickets im Vorverkauf.", "sports"),
            ("Hoftag – Im Zeichen der Apfelernte", "Feiere gemeinsam Erntedank an unserer langen Tafel.", "festival"),
            ("Müllsammelaktion", "Mitmachen kann jede und jeder.", "activities"),
            ("World Clean Up Day 2026", "", "activities"),
            ("Nippes spielt!", "Der Brettspielnachmittag für Spielbegeisterte.", "activities"),
            ("Nippeser Strickmamsellcher", "Stricken und Klönen in der Stadtteilbibliothek.", "activities"),
            ("Café Interkult", "Ein offenes Café zum Austausch und Kennenlernen.", "activities"),
            ("Bücherplausch", "Offener Treffpunkt rund ums Lesen.", "talk"),
            ("Finissage – #ifeelyou", "", "exhibition"),
            ("Jubiläum der Schützenbruderschaft", "Großer Zapfenstreich auf dem Kirchplatz.", "festival"),
        ]
        for title, description, expected in cases:
            with self.subTest(title=title):
                result = categorize_event("kommunal kultur markt ausstellung konzert führung", title, description)
                self.assertEqual(result["key"], expected)
                self.assertGreaterEqual(result["confidence"], taxonomy.HEURISTIC_CONFIDENCE_THRESHOLD)

    def test_english_market_counts_only_in_the_title(self):
        # Live 2026-11-05: a founders' sales workshop became a market via "the market".
        self.assertNotEqual(categorize_event(
            "", "Mastering the Art of Sales: Part 1",
            "If you're not selling, you risk building something the market doesn't actually want.",
        )["key"], "market")
        self.assertEqual(categorize_event("", "Vintage Market Bonn", "")["key"], "market")

    def test_new_formats_do_not_classify_ambiguous_topics_or_venues(self):
        for title, description in [
            ("Unklare Veranstaltung", "Treffpunkt: Café am Markt"),
            ("Alltag", "Meine Großmutter strickte früher oft."),
            ("Unklare Veranstaltung", "Eine interessante Firma."),
            ("Arbeitsmarktentwicklung", ""),
            ("Einwanderungsbewegungen", ""),
            ("Tagungsband zur Forschung", ""),
            ("Hauptausschuss", "Sitzung des Hauptausschusses."),
            ("Gemeinsamer Abend", ""),
            ("Kontakte herstellen", ""),
            ("Unklare Veranstaltung", "Gemeinsamer Abend im Café am Markt."),
        ]:
            with self.subTest(title=title):
                self.assertEqual(categorize_event("", title, description)["key"], "other")

    def test_fallback_signals_preserve_existing_formats(self):
        cases = [
            ("Theaterstück", "Zu den Konzerten tritt auch ein Kabarettist auf.", "stage"),
            ("Live-Band", "Jubiläum der Initiative und Infoveranstaltung.", "concert"),
            ("Workshop", "Bücherplausch mit einem Referenten.", "workshop"),
            ("Käptn Book: Hip-Hop-Tanzworkshop", "", "workshop"),
            ("Fahrradversteigerung", "Vorherige Besichtigung der Fahrräder möglich.", "market"),
            ("Betriebsbesichtigung", "Besichtigung moderner Industrieöfen.", "outdoor"),
        ]
        for title, description, expected in cases:
            with self.subTest(title=title):
                self.assertEqual(categorize_event("", title, description)["key"], expected)

    def test_fallback_discards_broad_bags_and_prefers_the_event_over_biography(self):
        self.assertEqual(categorize_event(
            "Konzerte Komödie Finissage", "Unklare Veranstaltung",
        )["key"], "other")
        self.assertEqual(categorize_event(
            "", "Two-Night-Stand in Hürth",
            "Zu den beiden Konzerten bringt der Kölsch-Kabarettist seine Jazzgitarre mit.",
        )["key"], "concert")

    def test_recognizes_children_reading_series_spelling_variants(self):
        for prefix in ("Käptn Book", "Käpt'n Book", "Käpt’n Book", "Kaeptn Book"):
            with self.subTest(prefix=prefix):
                self.assertEqual(categorize_event("", prefix + ": Bea Davies – Eine Schachtel voll Geheimnis")["key"], "kids")

    def tearDown(self):
        configure_fallback_cache()

    def test_data_policy_has_explicit_schema_and_priority_order(self):
        payload = json.loads(
            Path(taxonomy.__file__).with_name("categories.json").read_text(encoding="utf-8")
        )
        required = {"value", "match_mode", "scope", "weight", "comment"}
        keyword_groups = [entry["keywords"] for entry in payload["forced_rules"]]
        keyword_groups.extend(payload["contexts"].values())
        keyword_groups.extend(entry["keywords"] for entry in payload["rules"])
        keyword_groups.extend(entry["keywords"] for entry in payload["fallback_rules"])
        self.assertTrue(all(required <= keyword.keys() for group in keyword_groups for keyword in group))
        priorities = [rule.priority for rule in taxonomy.RULES]
        self.assertEqual(priorities, sorted(priorities, reverse=True))

    def test_comparison_text_handles_umlaut_variants_without_duplicate_policy_terms(self):
        self.assertEqual(categorize_event("", "Töpfermarkt")["key"], "market")
        self.assertEqual(categorize_event("", "Toepfermarkt")["key"], "market")
        market = next(entry for entry in taxonomy._CATEGORY_POLICY["rules"] if entry["key"] == "market")
        normalized = [taxonomy.comparison_text(keyword["value"]) for keyword in market["keywords"]]
        self.assertEqual(len(normalized), len(set(normalized)))

    def test_supported_description_classification_meets_quality_threshold(self):
        result = categorize_event("", "Sommerabend", "Ein Vortrag über Bienen.")
        self.assertEqual(result["key"], "talk")
        self.assertGreaterEqual(result["confidence"], taxonomy.HEURISTIC_CONFIDENCE_THRESHOLD)

    def test_market_terms_have_one_explicit_filter_and_taxonomy_policy(self):
        policy_by_term = {policy.term: policy for policy in MARKET_TERM_POLICIES}

        self.assertEqual(len(policy_by_term), len(MARKET_TERM_POLICIES))
        self.assertEqual(
            set(MARKET_CLASSIFICATION_TERMS) & set(ROUTINE_MARKET_DROP_TERMS),
            {term for term, policy in policy_by_term.items()
             if policy.classify_as_market and policy.drop_as_routine_market},
        )
        self.assertTrue(policy_by_term["wochenmarkt"].classify_as_market)
        self.assertTrue(policy_by_term["wochenmarkt"].drop_as_routine_market)
        self.assertTrue(policy_by_term["frischemarkt"].classify_as_market)
        self.assertTrue(policy_by_term["frischemarkt"].drop_as_routine_market)

    def test_forced_title_format_is_computed_once_per_event(self):
        with mock.patch(
            "nrw_events.category_taxonomy._forced_title_format",
            return_value="",
        ) as forced:
            categorize_event("", "Sondertermin", "")

        forced.assert_called_once()

    def test_bicycle_markets_outrank_incidental_advice(self):
        description = (
            "Privatleute bieten ihre gebrauchten Fahrräder und Ersatzteile an. "
            "ADFC-Aktive beraten, leisten Hilfestellung; eine mobile Fahrradwerkstatt ist vor Ort."
        )
        for title in (
            "Gebrauchtfahrradmarkt Vorplatz der Kreuzkirche",
            "Fahrradmarkt", "Gebrauchtfahrrad-Markt", "Gebraucht-Fahrradmarkt",
            "Fahrrad Markt", "Fahrradmärkte", "Gebrauchtfahrradmaerkte",
        ):
            with self.subTest(title=title):
                result = categorize_event("Termin Gebrauchtfahrradmarkt", title, description)
                self.assertEqual(result["key"], "market")
                self.assertEqual(result["reason"], "forced:market-title-format")

    def test_bicycle_market_mentions_preserve_other_formats(self):
        for title, expected in (
            ("Fahrradreparaturkurs", "workshop"),
            ("Repair Café", "workshop"),
            ("Radtour zum Fahrradmarkt", "sports"),
            ("Reparaturworkshop auf dem Fahrradmarkt", "workshop"),
            ("Vortrag über den Fahrradmarkt", "talk"),
            ("Fahrradmarktentwicklung", "workshop"),
        ):
            with self.subTest(title=title):
                self.assertEqual(categorize_event(
                    "", title, "Aktive geben Hilfestellung beim Reparieren.",
                )["key"], expected)

    def test_quartets_and_silent_reading_outrank_incidental_topics_and_venue_names(self):
        cases = [
            (
                "kommunal kultur markt ausstellung konzert führung",
                "Linos Saxophonquartett: Die Welt der Filmmusik",
                "Von Charlie Chaplin über John Williams bis zu Disneys Dschungelbuch.",
                "concert",
            ),
            ("", "Streichquartett: Filmmusik", "", "concert"),
        ]
        cases.extend(
            (
                "veranstaltung museum ausstellung führung kino vortrag",
                f"Café l{apostrophe}Atelier: Silent Reading – Gemeinsam lesen. In aller Ruhe.",
                "Alle bringen ihre eigene Lektüre mit ins Café l’Atelier.",
                "activities",
            )
            for apostrophe in ("'", "’", "ʼ")
        )
        for hint, title, description, expected in cases:
            with self.subTest(title=title):
                result = categorize_event(hint, title, description)
                self.assertEqual(result["key"], expected)
                self.assertEqual(result["confidence"], 0.95)

    def test_quartet_and_reading_topics_preserve_competing_event_formats(self):
        for title, expected in (
            ("Filmvorführung: Das Saxophonquartett", "cinema"),
            ("Filmvorstellung: Das Streichquartett", "cinema"),
            ("Dokumentarfilm über ein Saxophonquartett", "cinema"),
            ("Workshop für Streichquartett", "workshop"),
            ("Vortrag über Silent Reading", "talk"),
            ("Atelier für Malerei", "exhibition"),
            ("Silent Readingsammlung", "other"),
        ):
            with self.subTest(title=title):
                self.assertEqual(categorize_event("", title)["key"], expected)
        self.assertEqual(categorize_event(
            "", "Silent Reading", default_category_key="workshop", category_locked=True,
        )["key"], "workshop")

    def test_format_corrections_reach_canonical_records_without_overriding_source_categories(self):
        for title, previous, confidence, reason, expected in (
            (
                "Linos Saxophonquartett: Die Welt der Filmmusik", "cinema", 0.84,
                "cinema:title=film;description=film", "concert",
            ),
            (
                "Café l'Atelier: Silent Reading", "exhibition", 0.84,
                "exhibition:title=atelier;description=atelier", "activities",
            ),
            ("Silent Reading", "workshop", 1.0, "bonn-source-category:Aktion/Workshop", "workshop"),
            ("Streichquartett-Konzert", "concert", 1.0, "bonn-source-category:Musik/Konzert", "concert"),
        ):
            with self.subTest(title=title):
                raw = {
                    "title": title, "description": "Gemeinsamer Abend.",
                    "source": "Test", "source_id": "test", "city": "Bonn",
                    "start_date": "2026-11-06", "venue": "LVR-Landesmuseum Bonn",
                    "link": "https://example.test/event", "score": 2.0,
                    "category_key": previous, "category_label": taxonomy.CATEGORY_BY_KEY[previous]["label"],
                    "category_confidence": confidence, "category_reason": reason,
                }
                event = validate_event(raw)
                self.assertEqual(event.category_key, expected)
                self.assertEqual(validate_event(event.to_dict()).category_key, expected)

    def test_compound_event_formats_classify_without_source_bags(self):
        cases = (
            ("b’future-Journalismusfestival", "festival"),
            ("Herbstkirmes Duisdorf", "festival"),
            ("Repaircafe im Selbstwerk Bonn", "workshop"),
            ("AfterJobParty Museumsmeile", "nightlife"),
            ("Hennefer Radsporttag", "sports"),
            ("Naturyoga für jedermann auf der Insel", "sports"),
            ("Köln Triathlon", "sports"),
            ("Bilderbuchkino in der Stadtbücherei", "cinema"),
            ("Internationale Orgelkunst: Sommer-Orgelfestival", "concert"),
            ("2. Bad Honnefer Kleinkunstpreis", "stage"),
            ('ADFC-Feierabendtour "Über Berg und Tal"', "outdoor"),
        )

        for title, expected in cases:
            with self.subTest(title=title):
                self.assertEqual(categorize_event("", title, "")["key"], expected)

    def test_compound_rules_do_not_turn_topic_words_into_event_formats(self):
        cases = (
            "Vortrag zur Sportwissenschaft",
            "Debatte über den Arbeitsmarkt 2030",
            "Forschung zur Festivalkultur",
            "Das Manifest",
        )

        for title in cases:
            with self.subTest(title=title):
                self.assertNotIn(
                    categorize_event("", title, "")["key"],
                    {"sports", "market", "festival"},
                )

    def test_locked_source_default_overrides_conflicting_title_format(self):
        result = categorize_event(
            "festival open air",
            "Rahmenprogramm: Führung und Filmvorführung",
            "Begleitprogramm der Internationalen Stummfilmtage.",
            default_category_key="cinema",
            category_locked=True,
        )

        self.assertEqual(result["key"], "cinema")
        self.assertEqual(result["confidence"], 1.0)
        self.assertEqual(result["reason"], "source:locked-default:cinema")

    def test_unlocked_default_is_only_a_fallback(self):
        concert = categorize_event(
            "",
            "Jazzkonzert im Foyer",
            default_category_key="stage",
        )
        unknown = categorize_event(
            "",
            "Sondertermin",
            default_category_key="stage",
        )

        self.assertEqual(concert["key"], "concert")
        self.assertEqual(unknown["key"], "stage")
        self.assertEqual(unknown["confidence"], 1.0)
        self.assertEqual(unknown["reason"], "source:default:stage")

    def test_focused_source_bag_clears_confidence_threshold(self):
        result = categorize_event("Musik", "Sondertermin", "")

        self.assertEqual(result["key"], "concert")
        self.assertEqual(result["confidence"], 0.6)

    def test_einfuehrung_does_not_trigger_guided_tour_rule(self):
        result = categorize_event(
            "",
            'Martin Booms – Philosophie im Kino – "Einführung, Film & Diskussion"',
            "",
        )

        self.assertEqual(result["key"], "cinema")
        self.assertNotEqual(result["reason"], "forced:outdoor-title-format")

    def test_performance_compounds_are_not_forced_to_outdoor(self):
        cases = {
            "Theateraufführung: Faust": "stage",
            "Filmvorführung: Casablanca": "cinema",
            "Uraufführung: Neues Stück": "stage",
            "Stadtführung Altstadt": "outdoor",
            "Führung durch das Kunstmuseum Bonn": "exhibition",
        }
        for title, expected in cases.items():
            with self.subTest(title=title):
                result = categorize_event("", title, "")
                self.assertEqual(result["key"], expected)

    def test_reviewed_cache_resolves_unknown_series_without_an_external_classifier(self):
        cache_key = category_cache_key("example-source", "Jeden Dienstag: Sondertermin")
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "categories.json"
            path.write_text(json.dumps({
                "version": 1,
                "entries": {
                    cache_key: {"key": "talk", "confidence": 0.9, "reason": "editorial-review"},
                },
            }), encoding="utf-8")
            configure_fallback_cache(str(path))

            result = categorize_event(
                "",
                "Jeden Dienstag: Sondertermin",
                source_id="example-source",
            )

        self.assertEqual(result["key"], "talk")
        self.assertEqual(result["confidence"], 0.9)
        self.assertEqual(result["reason"], "fallback:cache:editorial-review")

    def test_category_lock_requires_a_valid_explicit_default(self):
        with self.assertRaises(ValueError):
            categorize_event("", "Termin", category_locked=True)
        with self.assertRaises(ValueError):
            categorize_event("", "Termin", default_category_key="not-real")

    def test_general_intent_terms_reduce_unclassified_events(self):
        cases = {
            "Feriencamp des VfB": "kids",
            "Brotbacken im Steinofen": "workshop",
            "FSFE Community Meeting": "talk",
            "Sommerferienaktion mit Juppi": "kids",
        }
        for title, expected in cases.items():
            with self.subTest(title=title):
                self.assertEqual(categorize_event("", title)["key"], expected)

    def test_exports_more_than_the_original_coarse_categories(self):
        keys = [category["key"] for category in CATEGORIES]

        self.assertGreaterEqual(len(keys), 12)
        self.assertEqual(len(keys), len(set(keys)))
        for key in ["concert", "nightlife", "market", "food", "sports", "workshop", "cinema", "activities"]:
            self.assertIn(key, keys)

    def test_activities_and_meetings_use_explicit_public_event_signals(self):
        cases = [
            ("", "Offener Spieletreff", "", "activities"),
            ("", "After Work Spieleabend", "", "activities"),
            ("", "Spielenachmittag", "", "activities"),
            ("", "Gemütlicher Kaffeeklatsch – gemeinsam statt einsam", "", "activities"),
            ("", "Alzheimer-Selbsthilfegruppe", "", "activities"),
            ("", "Foto Club Wachtberg – Clubabend", "", "activities"),
            ("", "Buchtreff", "", "talk"),
            ("", "Radlertreff des ADFC", "", "sports"),
            ("", "18. Biker-Treffen", "Live-Musik am Abend", "festival"),
            ("", "Treffpunkt im Park", "", "outdoor"),
            ("", "Mitgliederversammlung des Vereins", "", "other"),
        ]

        for source_category, title, description, expected in cases:
            with self.subTest(title=title):
                self.assertEqual(categorize_event(source_category, title, description)["key"], expected)

    def test_contextual_formats_require_corroborating_reusable_evidence(self):
        cases = [
            (
                "",
                "Abendliche Ruhezeit",
                "Die Teilnehmenden meditieren gemeinsam; das Angebot ist offen für alle.",
                "activities",
            ),
            (
                "",
                "Kreativwoche",
                "Gemeinsam schreiben, erzählen und gestalten wir; dabei entstehen eigene Hefte.",
                "workshop",
            ),
            (
                "",
                "Mobil bleiben",
                "Wir frischen Verkehrsregeln auf, bauen Unsicherheiten ab und stärken Fahrfähigkeiten.",
                "workshop",
            ),
            (
                "",
                "Dunkler Donnerstag",
                "Ein Abend mit Gothic, Dark Wave und düsteren Klängen im Live Club.",
                "concert",
            ),
            (
                "",
                "Einladung in die Eifel",
                "Du magst Tiere? Dann komm mit uns in die Eifel.",
                "outdoor",
            ),
            (
                "",
                "20 Jahre Nachbarschaftshilfe e. V.",
                "Wir feiern von Mittag bis Abend.",
                "festival",
            ),
        ]

        for source_category, title, description, expected in cases:
            with self.subTest(title=title):
                self.assertEqual(
                    categorize_event(source_category, title, description)["key"],
                    expected,
                )

        # One vague word must not be enough to invent a format.
        self.assertEqual(categorize_event("", "Gemeinsamer Abend", "")["key"], "other")
        self.assertEqual(categorize_event("", "Hommage", "")["key"], "other")

    def test_categorizes_clear_event_intent(self):
        cases = [
            ("", "Techno Party im Club", "", "nightlife"),
            ("", "Wochenmarkt Münsterplatz", "", "market"),
            ("", "Streetfood-Festival in Eitorf", "", "food"),
            ("", "Open-Air Kino Rheinaue", "", "cinema"),
            ("", "Rennradeln nach Feierabend", "", "sports"),
            ("", "Keramik-Workshop", "", "workshop"),
            ("", "A Cappella-Konzert", "", "concert"),
            ("", "Unklare Veranstaltung", "", "other"),
        ]

        for source_category, title, description, expected in cases:
            with self.subTest(title=title):
                self.assertEqual(categorize_event(source_category, title, description)["key"], expected)

    def test_seasonal_market_names_are_markets_without_generic_source_hints(self):
        for title in (
            "Bonner Weihnachtsmarkt",
            "Duisdorfer Adventsmarkt",
            "Nikolausmarkt Beuel",
            "Bonner Dreikönigsmarkt",
            "Kessenicher Herbstmarkt",
            "Frühlingsmarkt in der Altstadt",
            "Töpfermarkt Bonn",
            "Kunsthandwerkermarkt",
            "Schallplattenbörse",
            "Feierabendmarkt - meet&eat in Wesseling",
            "Vieh- und Krammarkt",
            "Drachenfelser Lichtermarkt",
            "Sternenmarkt vor dem Rathaus",
            "Rösrather Wintermarkt mit Verkaufsoffenem Sonntag",
            "Martinsmarkt in Löhndorf",
            "Hubertusmarkt (23.-25.10.)",
            "Adventsmärktchen in Lantershofen",
        ):
            with self.subTest(title=title):
                self.assertEqual(categorize_event("", title)["key"], "market")

    def test_seasonal_market_names_do_not_absorb_programme_items_at_the_market(self):
        self.assertEqual(categorize_event("musik", "Live-Musik mit Rob Taylor zum Martinsmarkt", "Live-Musik im Weingut.")["key"], "concert")
        self.assertEqual(
            categorize_event("", "Drachenfelser Lichtermarkt", 'Der Markt startet mit "Singen in Wachtberg".')["key"],
            "market",
        )

    def test_winterleuchten_light_trail_is_a_town_event_not_an_exhibition(self):
        result = categorize_event(
            "Veranstaltung  Bad Honnef kommunal lokal markt kultur",
            "Winterleuchten",
            "Das Winterleuchten zieht Jung und Alt in die Innenstadt und ist beliebtes Fotomotiv.",
        )
        self.assertEqual(result["key"], "festival")

    def test_known_bonn_fixture_regressions_use_specific_intent_before_broad_family_or_stage_terms(self):
        cases = [
            ("Märkte/Messen", "Kinderbücher-Flohmarkt", "", "market"),
            ("", "Kindersachenbasar Rund ums Kind", "", "market"),
            ("", "Antik&Design in der Kölner Flora", "", "market"),
            (
                "flohmarkt second hand markt",
                "Kindersachen Flohmarkt, Förderverein 1. BC Beuel",
                "Bekleidung für Kinder und Jugendliche",
                "market",
            ),
            (
                "flohmarkt second hand markt",
                "Bonn, Fashion, Family & Kids Markt im Telekom Dome",
                "Fashion, Family & Kids Markt",
                "market",
            ),
            ("", "Linedance-Schnupperworkshops Donnerstags", "", "workshop"),
            ("", "Offener Theaterworkshop", "", "workshop"),
            ("", "Running City Tours - Joggen & Sightseeing verbinden", "", "sports"),
            ("", "6. GSBA World Championships", "", "sports"),
            ("", "Rochuswallfahrt nach Seligenthal", "", "outdoor"),
            ("", "Public Viewing Fußball Weltmeisterschaft 2026", "", "festival"),
        ]

        for source_category, title, description, expected in cases:
            with self.subTest(title=title):
                self.assertEqual(categorize_event(source_category, title, description)["key"], expected)

    def test_neighbourhood_calendar_titles_do_not_inherit_a_blanket_family_label(self):
        cases = {
            "BV Roleber-Gielgen / BV Holzlar: Herbstfahrt": "outdoor",
            "Mühlenverein: Tag des offenen Denkmals": "festival",
            "Martinszug Holzlar": "kids",
            "Proklamation und Karneval Om Berg": "festival",
            "BV Holzlar: Weihnachtsbaum schmücken": "workshop",
            "BV Kohlkaul: Martinimarkt": "market",
            "BV Holzlar: Geburtstagskaffee": "other",
            "BV Kohlkaul: Weihnachtsfeier": "festival",
        }
        for title, expected in cases.items():
            with self.subTest(title=title):
                self.assertEqual(
                    categorize_event("stadtteil verein gemeinschaft", title)["key"],
                    expected,
                )

    def test_lantern_parades_are_family_events_in_every_spelling(self):
        for title in (
            "St. Martins-Umzug in Sinzig",
            "St. Martinsumzüge (03.11.-13.11.)",
            "Martinszüge in Bonn",
            "Laternenumzüge im Veedel",
            "Sankt Martinszug 2026 in Niederbachem",
        ):
            with self.subTest(title=title):
                self.assertEqual(categorize_event("", title)["key"], "kids")
        self.assertEqual(categorize_event("", "Führungen in St. Martin")["key"], "outdoor")

    def test_category_result_exposes_debug_reason_and_confidence(self):
        result = categorize_event("Märkte/Messen", "Kinderbücher-Flohmarkt", "")

        self.assertEqual(result["key"], "market")
        self.assertGreater(result["confidence"], 0)
        self.assertIn("market", result["reason"])

    def test_title_only_keywords_do_not_match_descriptions(self):
        category = categorize_event("", "Unklare Veranstaltung", "Treffpunkt am Markt")

        self.assertEqual(category["key"], "other")

    def test_generic_source_hint_with_many_categories_does_not_overpower_specific_page_context(self):
        category = categorize_event(
            "kommunal kultur markt ausstellung konzert führung",
            "New Perspectives in der Sammlung",
            "Frauke Dannert im Max Ernst Museum",
        )

        self.assertEqual(category["key"], "exhibition")

    def test_source_hint_does_not_turn_workshop_with_dance_word_into_stage(self):
        category = categorize_event("Tanz", "Linedance-Schnupperworkshops Donnerstags", "")

        self.assertEqual(category["key"], "workshop")

    def test_livetalk_is_forced_to_talk_not_concert(self):
        category = categorize_event(
            "kommunal kultur konzert",
            "Livetalk: Arthrose – was hilft wirklich?",
            "Live aus der Klinik mit Expertengespräch",
        )

        self.assertEqual(category["key"], "talk")
        self.assertEqual(category.get("confidence"), 1.0)
        self.assertEqual(category.get("reason"), "forced:talk")

    def test_explicit_event_formats_override_misleading_source_categories(self):
        cases = [
            (
                "Outdoor", "Klassik am Rinderstall",
                "Ein Benefizkonzert mit Kammermusik und international renommierten Musikern.",
                "concert",
            ),
            (
                "Konzert", "Bürgerverein Unkel lädt zur Fahrradtour nach Rhöndorf ein",
                "Der Verein lädt zur gemeinsamen Fahrradtour ein.",
                "sports",
            ),
            (
                "Kinder", "Turmmuseum im Katharinenturm geöffnet",
                "Das Museum ist geöffnet. Für Kinder ist der Eintritt frei.",
                "exhibition",
            ),
            (
                "Sonder-Veranstaltung", "Museumsdienstag",
                "Ermäßigter Eintritt. Frühöffnung für angemeldete Gruppen mit Führung oder Workshop.",
                "exhibition",
            ),
            (
                "Session", "tune learning session - Klezmer on the spot",
                "Wir lernen gemeinsam mehrere Klezmerstücke nach Gehör.",
                "workshop",
            ),
        ]

        for source_category, title, description, expected in cases:
            with self.subTest(title=title):
                self.assertEqual(
                    categorize_event(source_category, title, description)["key"],
                    expected,
                )

    def test_historical_education_event_is_not_food_because_of_its_museum_venue(self):
        result = categorize_event(
            "Sonstige Veranstaltung",
            "Erinnerung an den transatlantischen Versklavungshandel und dessen Abschaffung",
            (
                "Zwei Vorträge beleuchten Geschichte und Gegenwart der Sklaverei. "
                "Anschließend gibt es eine kurze Führung durch die Ausstellung."
            ),
            venue="Schokoladenmuseum",
            source="Köln Open Data",
        )

        self.assertEqual(result["key"], "talk")

    def test_history_workshop_is_a_talk_not_other(self):
        result = categorize_event(
            "Sonstige Veranstaltung",
            "Rodenkirchen erinnert sich (64)",
            (
                "Vom Herrengarten zum Stadtgrün – die Bedeutung der Gartenanlagen "
                "für die Stadtentwicklung. Geschichtswerkstatt mit Dr. Cornelius Steckner."
            ),
        )

        self.assertEqual(result["key"], "talk")

    def test_long_classical_concert_copy_ignores_incidental_family_word(self):
        result = categorize_event(
            "naturregion sieg outdoor kultur markt",
            "Klassik am Rinderstall",
            (
                "Die Familie Becher lädt zum Benefizkonzert-Wochenende ein. "
                "International renommierte Musiker spielen Kammermusik."
            ),
        )

        self.assertEqual(result["key"], "concert")

    def test_forced_rules_ignore_incidental_description_words(self):
        cases = [
            (
                "Konzert", "Sommerkonzert des Chors",
                "Danach gibt es Pilates im Park.", "concert",
            ),
            (
                "", "Livemusik im Garten",
                "Der Künstler zeigt auch eine Karikatur.", "concert",
            ),
        ]

        for source_category, title, description, expected in cases:
            with self.subTest(title=title):
                result = categorize_event(source_category, title, description)
                self.assertEqual(result["key"], expected)
                self.assertFalse(result.get("reason", "").startswith("forced:"))

    def test_forced_rules_use_word_boundaries(self):
        result = categorize_event("", "Pilatesabendliches Konzert", "Livemusik")

        self.assertEqual(result["key"], "concert")
        self.assertNotEqual(result.get("reason"), "forced:sports")

    def test_clear_event_formats_do_not_fall_back_to_other(self):
        cases = [
            ("Cryptoparty", "activities"),
            ("Wissens-Olympiade", "activities"),
            ("Sonntagsspaziergang", "outdoor"),
            ("Taisho e.V. - Karate", "sports"),
            ("2. Birresdorfer Sibbeschröm-Turnier", "sports"),
            ("Basketball Double-Header Länderspieltag", "sports"),
            ("Fassanstich", "festival"),
            ("Hafentag im Deutzer Hafen", "festival"),
            ("3. Kleidertauschbörse in Berkum", "market"),
        ]

        for title, expected in cases:
            with self.subTest(title=title):
                result = categorize_event("", title, "")
                self.assertEqual(result["key"], expected)
                self.assertTrue(result.get("reason", "").startswith("forced:"))

    def test_plain_keywords_do_not_match_inside_unrelated_words(self):
        cases = [
            ("Sonstige Veranstaltung", "Ablauf der Mitgliederversammlung", "", "other"),
            ("Vorträge/Lesungen/Diskussionen", "Diskurs über Demokratie", "", "talk"),
            ("Sonstige Veranstaltung", "Kunststoffe im Alltag", "", "other"),
            ("Musik/Konzert", "Tournee-Auftakt", "", "concert"),
            ("Sonstige Veranstaltung", "Familientag im Kloster", "", "other"),
            ("Umwelt", "Schadstoff und Elektro-Kleinteile-Mobil", "", "other"),
        ]

        for source_category, title, description, expected in cases:
            with self.subTest(title=title):
                self.assertEqual(
                    categorize_event(source_category, title, description)["key"],
                    expected,
                )

    def test_incidental_music_mention_does_not_outrank_art_exhibition_copy(self):
        result = categorize_event(
            "official calendar rss bonn",
            "Eintritt frei: Interactions 2026",
            "Wir laden zum Spiel mit vielen Kunstwerken ein. Die Werke beschäftigen "
            "sich mit Bildern, Sprache oder Musik/Sound und laden ein, an der Kunst "
            "aktiv teilzuhaben.",
        )
        self.assertEqual(result["key"], "exhibition")

    def test_touring_shows_are_stage_or_music_programme_not_guided_tours(self):
        touring_cases = [
            ("kabarett kleinkunst", "Miss Allie - Paradiesvogel Tour 2026", "", "stage"),
            ("kabarett kleinkunst", "Stunk Unplugged - Tour 26", "", "stage"),
            ("comedy kabarett impro", "Nicole Staudinger - Time for Tacheles-Tour 2026", "", "stage"),
            (
                "theater konzert kultur comedy",
                "RÄUBER: Deutschland Tour 2026",
                "ACHTUNG ORTSWECHSEL! Die Veranstaltung wird in das Kulturkino Vogelsang verlegt.",
                "concert",
            ),
            ("konzert musik", "ONE of THESE a CELEBRATION of PINK FLOYD - TOUR 2026 - Animals Tour", "", "concert"),
            ("", "Irgendwer - Namenlos Tour 2026", "", "stage"),
            # No year: the source category or the copy names the performance.
            ("Concert", "Carl Carlton & Melanie Wiegmann - „Miles Of Time Tour“", "", "concert"),
            ("brückenforum KONZERT konzert comedy theater show markt party", "Satoshi | Viva Moldova Europe Tour", "KONZERT", "concert"),
            ("kabarett kleinkunst", "Gerd Köster & Weggefährten - Stabil nervös", "Seit 2024 gemeinsam auf Tour.", "stage"),
        ]
        for source_category, title, description, expected in touring_cases:
            with self.subTest(title=title):
                self.assertEqual(categorize_event(source_category, title, description)["key"], expected)

        guided_cases = [
            ("Veranstaltung Grafschaft kommunal lokal", "Die Senioren aus Karweiler auf Tour 2026", ""),
            ("Tour", "Schiffstour auf dem Rhein", ""),
            ("Sportveranstaltung", "ADFC-Feierabendtour", ""),
            ("Führung/Rundgang, Tour", "Stadttour mit wohnungsloser Person", ""),
            ("Event", "Urban Colour: Streetart Tour Bonn", ""),
            ("", "Stadtführung Bonn - Tour 2026", ""),
        ]
        for source_category, title, description in guided_cases:
            with self.subTest(title=title):
                self.assertEqual(categorize_event(source_category, title, description)["key"], "outdoor")

    def test_calendar_wide_municipal_bags_do_not_classify_events(self):
        cases = [
            ("lokal veranstaltung markt kultur outdoor", "Sicherheit im Alter: Betrugsprävention", "other"),
            ("unkel mittelrhein kultur konzert markt", "Gedenken an das Pogrom am 10. November 1938", "other"),
            ("lokal markt kultur outdoor fest", "Herzwoche", "other"),
            # Real source tags around the bag still count.
            ("Konzert  Sinzig kommunal lokal markt kultur", "Herbstabend", "concert"),
            ("lohmar lokal natur kultur markt Brauchtum Konzert", "Abend im Saal", "concert"),
            ("lohmar lokal natur kultur markt Konzert", "Abend im Saal", "concert"),
            ("bornheim Ausstellung lokal markt kultur natur", "Offenes Atelier", "exhibition"),
        ]
        for source_category, title, expected in cases:
            with self.subTest(title=title):
                self.assertEqual(categorize_event(source_category, title)["key"], expected)

    def test_mind_wandering_and_film_marathons_are_not_hikes_or_races(self):
        self.assertNotEqual(categorize_event("", "Mind wandering and its relevance for mental health")["key"], "outdoor")
        self.assertNotEqual(
            categorize_event("", "Cine Bonn Bleu – Preisverleihung", "Der Kurz Film Marathon")["key"], "sports",
        )
        self.assertEqual(categorize_event("", "Herbstwanderung im Siebengebirge")["key"], "outdoor")
        self.assertEqual(categorize_event("", "Bonn Marathon 2027")["key"], "sports")

    def test_numbered_run_editions_are_races(self):
        self.assertEqual(categorize_event("lokal veranstaltung markt kultur outdoor", "29. Altendorf-Ersdorfer Obstmeilenlauf")["key"], "sports")
        self.assertEqual(categorize_event("", "10. Siebengebirgs-Spendenlauf")["key"], "sports")
        self.assertNotEqual(categorize_event("", "3. Ablauf der Sitzung")["key"], "sports")

    def test_known_indoor_museum_tours_are_exhibitions_without_reclassifying_outdoor_tours(self):
        indoor_cases = [
            (
                "Bundeskunsthalle Kultur Veranstaltung",
                "Führung: Peter Hujar",
                "",
                "Bundeskunsthalle",
                "Bundeskunsthalle",
            ),
            (
                "Kultur",
                "Studentische Sonntagsführung im Akademischen Kunstmuseum Bonn",
                "",
                "Akademisches Kunstmuseum Bonn",
                "Universität Bonn",
            ),
            (
                "Kultur",
                "Kuratorenführung durch die Ausstellung Paolo Porelli",
                "",
                "Stadtmuseum im Kulturhaus",
                "Siegburg",
            ),
        ]
        for source_category, title, description, venue, source in indoor_cases:
            with self.subTest(title=title):
                result = categorize_event(
                    source_category,
                    title,
                    description,
                    venue=venue,
                    source=source,
                )
                self.assertEqual(result["key"], "exhibition")
                self.assertEqual(result["reason"], "forced:indoor-museum-guided-tour")

        outdoor_cases = [
            ("Öffentliche Führung Kriminalistischer Stadtrundgang", "Eingang Stadtmuseum Siegburg"),
            ("Öffentliche Führung Siegburg für Entdecker", "Eingang des Stadtmuseums"),
            ("Sonntagsführung im Botanischen Garten", "Botanische Gärten Bonn"),
            ("Führung Rund um Burg Wissem", "Burg Wissem"),
        ]
        for title, venue in outdoor_cases:
            with self.subTest(title=title):
                result = categorize_event(
                    "Kultur",
                    title,
                    "",
                    venue=venue,
                    source="Siegburg",
                )
                self.assertEqual(result["key"], "outdoor")

    def test_compound_film_formats_are_strong_but_incidental_standalone_film_is_weak(self):
        cases = [
            ("Kultur", "Dokumentarfilm über Bonn", "", "cinema"),
            ("Kultur", "Filmvorstellung: Riefenstahl (2024)", "", "cinema"),
            ("Fest/Festival", "Kurzfilmfestival", "", "cinema"),
            ("Kino & Film", "Filmnächte in Andernach", "", "cinema"),
            (
                "Theater/Bühne",
                "Die Göttliche Komödie nach Dante",
                "Die Inszenierung wurde später auch als Film veröffentlicht.",
                "stage",
            ),
        ]

        for source_category, title, description, expected in cases:
            with self.subTest(title=title):
                self.assertEqual(
                    categorize_event(source_category, title, description)["key"],
                    expected,
                )

    def test_weak_hint_does_not_expand_a_focused_source_category_bag(self):
        category = categorize_event(
            "Elektro Konzert Ausstellung",
            "Unbekannte Abendveranstaltung",
            "",
        )

        self.assertEqual(category["key"], "concert")

    def test_ambiguous_signals_still_work_when_corroborated(self):
        cases = [
            ("Nachtleben", "Elektro Party", "", "nightlife"),
            (
                "Musik/Konzert",
                "GA-Sommergarten – Albie Donnelly's Supercharge",
                "Heute gibt es wieder ein GA-Sommergarten-Konzert mit Live-Musik.",
                "concert",
            ),
            (
                "Allgemein Sinzig",
                "Energie tanken im Kräutergarten",
                "Entspannungsübungen inmitten der Natur zwischen Kräutern und Wiesen.",
                "outdoor",
            ),
            (
                "Natur und Umwelt",
                "Tag der offenen Gemüsegartenpforte",
                "Besucher können den ökologischen Garten besichtigen.",
                "outdoor",
            ),
            ("Kino & Film", "Filmabend", "Öffentliche Vorführung im Kino", "cinema"),
        ]

        for source_category, title, description, expected in cases:
            with self.subTest(title=title):
                self.assertEqual(
                    categorize_event(source_category, title, description)["key"],
                    expected,
                )

    def test_current_classifier_regressions_avoid_broad_substring_traps(self):
        cases = [
            ("konzert", 'Handarbeitstreff "Em Ahle Kluster"', "", "activities"),
            ("konzert", 'Frühstückszeit "Em Ahle Kluster"', "", "other"),
            ("", "Künstlerische Intervention: Mapping Waidmarkt – Soundwalk", "", "outdoor"),
            ("", "NEU! Die sanfte Art sich zu bewegen: Gymnastik mal tänzerisch!", "", "sports"),
            ("", "Rückbildungsgymnastik mit Babybetreuung", "", "sports"),
            ("", "English Club am Vormittag B1-B2", "", "other"),
            ("kommunal kultur konzert", "Livetalk: Arthrose der großen Gelenke", "Live aus der Klinik", "talk"),
            ("", "52. Jazz für Ohr und Gaumen: Andino Project", "", "concert"),
            ("", "TruckScout24 EHF FINAL4", "europäisches Spitzenhandball", "sports"),
            ("", "Hohes Venn 463", "Treffpunkt Himmeroder Wall", "outdoor"),
            ("", "18. Biker-Treffen der Biker in der Bundespolizei Sankt Augustin", "Live Musik am Abend", "festival"),
            (
                "Allgemein Rheinbach",
                "Gedenken 5. Jahrestag der Unwetterkatastrophe",
                "Im Anschluss gehen wir gemeinsam zur Erinnerungsstele in der Neugartenstraße.",
                "other",
            ),
        ]

        for source_category, title, description, expected in cases:
            with self.subTest(title=title):
                self.assertEqual(categorize_event(source_category, title, description)["key"], expected)

    def test_general_imported_edge_case_signals_land_on_better_fit_pages(self):
        cases = [
            ("Musik/Konzert", "Indie Band EP Release Show", "", "concert"),
            ("Tanz", "Barhopping für Singles", "", "nightlife"),
            ("Bildung / Weiterbildung", "Freies Malen für Erwachsene", "", "workshop"),
            ("open air", "Puppenspiel auf der Kinderbühne", "", "kids"),
            ("", "Jazz für Ohr und Gaumen", "", "concert"),
            ("", "Autorenlesung Udo Weinbörner", "", "talk"),
            ("", "Spiele ausprobieren", "Brettspiel-Event zum Ausprobieren der nominierten Spiele", "activities"),
            ("", "Wanderung mit Weinmomenten", "", "food"),
            ("", "Andino Project", "", "other"),
            ("", "Live-Band im Biergarten", "", "concert"),
            ("", "Garden Party im Stadtgarten", "", "outdoor"),
        ]

        for source_category, title, description, expected in cases:
            with self.subTest(title=title):
                self.assertEqual(categorize_event(source_category, title, description)["key"], expected)

    def test_current_feed_qa_keyword_regressions(self):
        cases = [
            ("", "Bad Bodendorfer Freitagsmarkt", "", "market"),
            ("", "Büchermarkt zur Reisezeit", "", "market"),
            ("", "Boule auf der Insel Grafenwerth", "", "sports"),
            ("", "Schlemmerabend", "", "food"),
            ("", "Singen & Grillen am Bach", "", "food"),
            ("", "Jubiläum Sing & Swing", "", "concert"),
            ("", "Brasilianische Hits mit dem Duo Bailae", "Brasilien Forro Samba", "concert"),
            ("", "Look at my toys!", "HackerSpace Meetup", "talk"),
            ("", "Cirque Buffon - Carrousel", "", "stage"),
            ("", "Literatur-Klatsch: Born this way", "", "talk"),
            ("", "Chris Warnat liest aus ihren Krimis", "", "talk"),
            ("", "Lieblingsbücher – Lesezirkel in der Bücherbrücke", "", "talk"),
            ("", "Blick hinter die Kulissen der Steyler Mission", "", "outdoor"),
            ("", "Animany Convention Troisdorf 2026", "", "festival"),
            ("", "Sportwochenende des SV Leimersdorf", "", "sports"),
            ("", "Gag-Schreiben", "", "workshop"),
            ("", "SchachXperten", "", "sports"),
            ("Sonstige Veranstaltung", "Foto Club Wachtberg - Clubabend", "Im Fotoclub Wachtberg treffen sich Fotoamateure.", "activities"),
            ("", 'Schumanns Carneval und von Ravel die "mirroirs"', "Klavierabend", "concert"),
            ("", "Pop-up-WeinLounge im Park", "Sommerlicher Weinausschank", "food"),
            ("concert", "Montez @ KUNST!RASEN", "", "concert"),
        ]

        for source_category, title, description, expected in cases:
            with self.subTest(title=title):
                self.assertEqual(categorize_event(source_category, title, description)["key"], expected)

    def test_feed_quality_gate_regressions_avoid_substrings_and_use_domain_intent(self):
        cases = [
            (
                "",
                "Persönliche Hilfestellung für eMedien",
                "Spezifische Problemlösung für Onleihe und Libby (Overdrive). Im Rahmen der Reihe Digitale Werkstatt.",
                "workshop",
            ),
            (
                "stadtteilfest market kirmes outdoor local",
                "Deutsch Holländischer Stoffmarkt",
                "Deutsch Holländischer Stoffmarkt, Münsterplatz",
                "market",
            ),
            ("", "Sommerleseclub 2026", "Anmeldung in der Stadtbücherei", "kids"),
            ("", "Lesesommer RLP", "", "kids"),
            ("Vorträge/Lesungen/Diskussionen", "Das Philosophische Café - Thema: Populismus", "", "talk"),
            ("", "Präventionsabend: Risiken im Netz – Fake News, Cybercrime & Co.", "Für alle mit und ohne schulischen Bezug", "talk"),
            ("", "Kaffee, Kuchen und KI", "Künstliche Intelligenz entdecken im Interim der Zentralbibliothek.", "talk"),
            ("", "NO GO – Performance im öffentlichen Raum", "Performance von Angie Hiesl und Roland Kaiser", "stage"),
            ("", "Fortis Colonia: Fort VI, Deckstein", "Kölner Festungstage", "outdoor"),
            ("", "AI26 – The Lamarr Conference on Artificial Intelligence", "Internationale KI-Konferenz im WCCB mit Speakern aus Wissenschaft und Wirtschaft.", "talk"),
            ("", "Um drei Ecken gedacht - Rechenschieber und Vermessung", "Sonderausstellung im Arithmeum", "exhibition"),
            ("", "Adenauer auf der Wolke", "Himmlische Karikaturen zum 150. Geburtstag", "exhibition"),
            ("concert", "Alien Fight Club @ Alte VHS", "Concert listing", "concert"),
            ("Vorträge/Lesungen/Diskussionen", "Openair-Kino \u201eSpillover\u201c & Diskussion", "Filmvorführung mit Gespräch", "cinema"),
        ]

        for source_category, title, description, expected in cases:
            with self.subTest(title=title):
                self.assertEqual(categorize_event(source_category, title, description)["key"], expected)

    def test_fest_suffix_still_catches_real_festivals_without_matching_hilfestellung(self):
        cases = [
            ("", "Sommerfest Oberbachem", "", "festival"),
            ("", "Feuerwehrfest in Winterscheid", "", "festival"),
            ("", "Fest der Verbundenheit", "", "festival"),
            ("", "Persönliche Hilfestellung", "", "workshop"),
            ("", "Kölner Festungstage", "", "outdoor"),
            ("kommunal kultur ausstellung konzert führung", "Frischemarkt in der Innenstadt", "Regionale Frischeprodukte", "market"),
            ("", "Fantomaus – Plötzlich Superheld", "Ein musikalisches Lese-Abenteuer mit Autor und Musiker.", "kids"),
            ("", "Quiltingtreff", "Nähkunst mit der Hand – gemeinsam Quilten in der Stadtteilbibliothek.", "workshop"),
            ("konzert", "Rat (öffentliche Sitzung)", "", "other"),
        ]

        for source_category, title, description, expected in cases:
            with self.subTest(title=title):
                self.assertEqual(categorize_event(source_category, title, description)["key"], expected)

    def test_general_matching_prefers_event_format_over_substrings_and_broad_source_bags(self):
        cases = [
            (
                "Klimaschutz kommunal lokal markt kultur",
                "Info- und Aktionswochen zu Solar und Wärmepumpe",
                "Die zentralen Technologien der Energiewende werden erklärt.",
                "talk",
            ),
            (
                "Aktion/Workshop, Kostenlos, Tanz",
                "Mehrtägiges Hip-Hop-Kunstprojekt im HDJ",
                "Tanz, Rap, DJing und Graffiti für Jugendliche.",
                "workshop",
            ),
            (
                "kommunal kultur markt ausstellung konzert führung",
                "Kreativer Hüttenbau",
                "Ein Pädagoge baut mit den Teilnehmenden verschiedene Behausungen.",
                "workshop",
            ),
            (
                "sankt augustin lokal kultur markt fest sport natur",
                "Sport im Park",
                "Kostenlos bewegen und draußen mitmachen.",
                "sports",
            ),
            (
                "naturregion outdoor kultur markt",
                "Ferienspaß: Tischtennis für alle",
                "Spiel und Teamgeist in der Turnhalle.",
                "sports",
            ),
            (
                "Ausstellungen, Barrierefrei",
                "Werden zwischen Materie, Geschichte und Natur",
                "In der Ausstellung zeigen zwei Keramikkünstler ihre Arbeiten.",
                "exhibition",
            ),
            (
                "Ausstellung, Fest/Festival",
                "Sundowner Bar",
                "Elektronische Musik, Kunst, kühle Drinks und Fingerfood.",
                "nightlife",
            ),
            (
                "lokal kultur markt",
                "Kreativsommer im Museum",
                "Kleine Bastelprofis gestalten gemeinsam kreative Arbeiten.",
                "workshop",
            ),
            (
                "Aktion/Workshop, Kostenlos, Lesung",
                "Buchvorstellungen am Abend",
                "Mehrere neue Bücher werden dem Publikum vorgestellt.",
                "talk",
            ),
            (
                "wein wanderung führung kultur ausstellung",
                "Turnusführung Museum",
                "Eine Führung durch das Museum.",
                "outdoor",
            ),
            (
                "lokal kultur markt fest sport natur",
                "Tennismeisterschaften der Seniorinnen und Senioren",
                "Das Turnier beginnt am Vormittag.",
                "sports",
            ),
            (
                "lokal kultur markt fest sport natur",
                "Sicher sprechen und diskutieren im Bildungsurlaub",
                "Ein fünftägiger Kurs mit praktischen Übungen.",
                "workshop",
            ),
        ]

        for source_category, title, description, expected in cases:
            with self.subTest(title=title):
                self.assertEqual(categorize_event(source_category, title, description)["key"], expected)

    def test_compound_words_do_not_trigger_forum_or_park_categories(self):
        # "Rheinforum" is a venue, not a discussion forum; "Parkbuchhandlung"
        # is a bookshop, not a park. Both used to match as bare substrings.
        cases = [
            ("kino film kultur", "Kinotag im Rheinforum", '"Das Dschungelbuch".', "cinema"),
            ("lesung literatur", "Weidle stellen »Die rastlosen Jahre« vor",
             "Veranstaltungsort: Parkbuchhandlung, Bonn-Bad Godesberg.", "talk"),
            # Genuine matches must survive.
            ("", "Forum Wissenschaft", "", "talk"),
            ("", "CULTRA x Stadtpark Ost", "", "outdoor"),
            ("", "Treffpunkt im Park", "", "outdoor"),
        ]
        for source_category, title, description, expected in cases:
            with self.subTest(title=title):
                self.assertEqual(
                    categorize_event(source_category, title, description)["key"], expected
                )


    def test_kabarett_and_comedy_remain_in_the_stage_category(self):
        cases = [
            # A cabaret house passes its own genre; the title is just a name.
            ("kabarett kleinkunst", "Max Uthoff - uns.ich.er", "", "stage"),
            ("kabarett kleinkunst", "Wladimir Kaminer - Müttertage", "", "stage"),
            ("comedy kabarett impro", "LOL Sommer Open Air", "", "stage"),
            ("", "Kabarett-Abend", "", "stage"),
            ("", "Improtheater Bonn", "", "stage"),
            ("", "Poetry Slam", "", "stage"),
            # Drama, dance and opera stay on the stage category.
            ("", "Theaterstück Hamlet", "", "stage"),
            ("", "Tanztheater", "", "stage"),
            ("", "Oper: Carmen", "", "stage"),
            # A concert keeps winning on its own title.
            ("kabarett kleinkunst", "Konzert der Big Band", "", "concert"),
        ]
        for source_category, title, description, expected in cases:
            with self.subTest(title=title):
                self.assertEqual(
                    categorize_event(source_category, title, description)["key"], expected
                )

    def test_biographical_youth_and_family_history_do_not_create_kids_events(self):
        cases = [
            (
                "kabarett kleinkunst",
                "Oliver Kalkofe - Nie war früher schöner als jetzt",
                "Der Autor blickt auf seine eigene Jugend zurück.",
                "stage",
            ),
            (
                "gesundheit beratung",
                "Herz-Check Bonn",
                "Empfohlen für Menschen ab 40 Jahren mit Herzerkrankungen in der Familie.",
                "activities",
            ),
        ]

        for source_category, title, description, expected in cases:
            with self.subTest(title=title):
                self.assertEqual(
                    categorize_event(source_category, title, description)["key"], expected
                )

    def test_compound_gallery_title_outweighs_incidental_concert_copy(self):
        result = categorize_event(
            "kommunal kultur",
            "Freiluftgalerie Rhöndorf",
            "Die Vernissage findet vor einem Konzert im Pavillon statt.",
        )

        self.assertEqual(result["key"], "exhibition")


if __name__ == "__main__":
    unittest.main()
