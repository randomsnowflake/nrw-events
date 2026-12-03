# NRW Events

**NRW Events** ist ein kostenloses Open-Source-Tool zur Event-Recherche für
**Bonn und die Umgebung**. Der Schwerpunkt liegt bewusst auf Bonn: Innenstadt,
Poppelsdorf, Endenich, Beuel, Bad Godesberg, Ippendorf, Dransdorf, Rheinaue,
Kottenforst, Siebengebirge/Königswinter und praktikablen Tageszielen im Umkreis
von ca. 42 km, inklusive Siegburg, Troisdorf und dem nahen Ahrtal.

Das Projekt sammelt öffentlich verfügbare Eventdaten aus verschiedenen Quellen,
entdoppelt die Treffer, bewertet sie nach **Nähe zu Bonn + Kategorie +
Quellenqualität** und gibt einen Markdown-Bericht nach Kategorien aus. Zusätzlich
wird eine JSON-Datei für die Weiterverarbeitung geschrieben.

Keine Frameworks, keine Paketinstallation, keine externen Python-Abhängigkeiten:
nur Python 3 Standardbibliothek.

## Live-Website

Die aufbereiteten Termine werden unter https://www.veranstaltungen-bonn.de/ veröffentlicht; jeder Eintrag verweist zur Originalquelle.

> **Unabhängig und nicht verbunden.** Dieses Repository ist nicht mit Bonn.de,
> Bundeskunsthalle oder irgendeiner
> anderen Quelle verbunden, gesponsert oder offiziell autorisiert. Es ist nur ein
> freies Open-Source-Werkzeug, das öffentlich erreichbare Informationen bündelt.

> **Keine hart codierten Events.** Events werden live zur Laufzeit aus den Quellen
> gelesen. Im Code liegen keine festen Eventnamen oder Eventdaten, sondern nur
> Quell-URLs, Geodaten und Bewertungs-/Kategorie-Logik.

## Tags

`bonn`, `nrw`, `veranstaltungen`, `events`, `freizeit`, `wochenende`,
`konzerte`, `ausstellungen`, `märkte`, `siebengebirge`, `ahrtal`, `open-source`,
`python`, `markdown`, `json`

## Warum?

Eventkalender in der Region Bonn sind fragmentiert: Open-Data-APIs, RSS-Feeds,
iCal-Feeds, JSON-LD-Seiten, HTML-Kalender und viele kleine lokale Veranstaltungen
wie Stadtteilfeste, Dorffeste, Kirmes, Flohmärkte, Führungen oder Wanderungen.
Große Aggregatoren übersehen gerade diese lokalen Dinge oft.

Dieses Tool fragt mehrere Quellen parallel ab und führt die Ergebnisse in einer
Liste zusammen. Der Bericht ist **Bonn-zentriert**: nähere und für Bonn praktisch
erreichbare Veranstaltungen werden höher bewertet.

## Schnellstart

```bash
# Nächste 3 Tage, z.B. ein Wochenende
bash scripts/nrw-events.sh

# Kommende 7 Tage
bash scripts/nrw-events.sh 7

# Nur heute
bash scripts/nrw-events.sh 1
```

Die Ausgabe erscheint als Markdown auf stdout. Eine vollständige JSON-Kopie wird
unter `~/.local/state/nrw-events/nrw-events-latest.json` gespeichert (oder unter
`$XDG_STATE_HOME/nrw-events`). Duplikate werden feldweise
angereichert; offizielle und direkte lokale Quellen haben dabei Vorrang vor
Aggregatoren und Suchtreffern. Zusätzlich schreibt der
Metadaten-Export daneben die stabile
Kategorieliste (`categories`) und je Event die kanonischen Felder
`category_key`/`category_label`; das rohe Quellenfeld `category` bleibt für
Debugging und Rückwärtskompatibilität erhalten.

`event_types` ergänzt die Kategorie um Themen, zu denen ein Termin zusätzlich
gehört: `carnival`, `christmas-market`, `funfair`, `halloween` und
`st-martin` (`scripts/nrw_events/event_types.py`). Explizite Quellwerte werden
validiert; abgeleitet wird nur aus Titel oder Serientitel, aus eng begrenzten
Quellen (`karneval-in-bonn`, `bonn-martinszuege`, `bonnkirmes`) und für
Halloween aus einer belegten Programmbeschreibung. Die Zielgruppen-Typen `adults`,
`children` und `family` setzt allein die JEV-Entscheidung bei der
Veröffentlichung (`docs/jev-decisions.md`), nie eine Textregel. Ebenso nur aus
dieser Entscheidung stammen `age_min` und `age_max` (Jahre, 0–17) bei
Kinderprogrammen; ein leeres `age_max` heißt „ab `age_min` Jahren“. „St. Martin“ allein zählt nur
in der Kategorie `kids`, weil der Name sonst meist eine Kirche meint. Die
Website spiegelt diese Regeln für ältere Snapshots; die gemeinsamen Testvektoren
stehen in `tests/data/halloween-topic-vectors.json` und
`tests/data/event-type-vectors.json`.

Zusätzlich zu den kompatiblen Anzeige-Feldern `date` und `time` enthält jedes
Event kanonische Zeitfelder: `start_date`, `end_date`, `start_at`, `end_at`,
`all_day` und `timezone`. Ort und Datenqualität sind als
`location_confidence`, `location_source` und `status` verfügbar. Abgesagte
Events bleiben bis zu ihrem ursprünglichen Termin mit `status: "cancelled"`,
`cancelled_at` und `cancellation_source` veröffentlicht; Verschiebungen können
zusätzlich `replacement_start_date` tragen. Sie erhalten Score 0 und werden
damit nie als normaler Tipp gerankt. Unvollständige oder ungültige Quellrecords
werden mit einem Grund pro Quelle in `source_results` gezählt.

Events mit nicht auflösbarem Ort bleiben mit `distance_km: null` und
`location_confidence: "unresolved"` erhalten. Nur belegte Distanzen außerhalb
des konfigurierten Radius werden verworfen; diese Entscheidung erscheint als
`filter:radius` pro Quelle in `source_results.rejection_reasons`. Dadurch misst
das Quality-Gate die ungeklärten Orte vor einer möglichen Consumer-Entscheidung
und nicht erst nach einem stillen Verlust.

Stabile Veranstaltungsorte werden deterministisch über das statische
`VENUE_REGISTRY` aufgelöst. Es ordnet geprüfte Aliasse einer `venue_id` sowie,
falls belegt, Anzeigename, Adresse, Stadtteil, Ortstyp und Koordinaten zu. Die
zugehörigen Ausgabefelder heißen `venue`, `venue_id`, `venue_address`,
`venue_district`, `venue_type`, `venue_latitude` und `venue_longitude`.
Unbekannte Orte bleiben unverändert und erhalten keine erfundene ID; eine im
Quelltext enthaltene Adresse wird lediglich vom Namen getrennt. Die ersten
Bonner Einträge stammen aus den bereits verwendeten städtischen
Open-Data-Layern OD=4490 und OD=4489. Registry-Treffer und Adressabdeckung sind
in `quality_metrics` als `registered_venue_count` und `venue_address_count`
messbar.

Jedes veröffentlichte Event trägt eine stabile `event_id`. Sie identifiziert
genau eine Veranstaltungs-Occurrence und ist damit als dauerhafte URL
verwendbar. Die ID wird nach der Deduplizierung und vor der Sortierung vergeben
und leitet sich ausschließlich aus normalisiertem Titel, `start_date`,
Startzeit, Venue-Identität (`venue_id`, sonst Venue-Name) und Ort ab. Aus
`time` geht dabei ausschließlich die führende Startzeit ein: das Feld trägt
häufig eine Spanne (`08:00–14:00`), und eine Endzeit, die eine Quelle ergänzt
oder wegfallen lässt, darf keine veröffentlichte URL bewegen. Feed-
Reihenfolge, Score, Quelle, Preis, Beschreibung und Link fließen bewusst nicht
ein — Anreicherung darf keine bereits veröffentlichte URL bewegen. `source_id`
benennt eine Quelle, kein Event, und ist nie Teil der Identität. Verschiedene
Termine und Uhrzeiten einer Serie bleiben verschieden. Kollisionen werden
erkannt und in inhaltsbasierter, reihenfolgeunabhängiger Ordnung mit einem
Suffix aufgelöst; siehe `scripts/nrw_events/identity.py`.

Die Website implementiert dieselbe Regel in TypeScript für Events, die nie
durch diesen Importer laufen (Formular-Einreichungen). Beide Implementierungen
sind auf die Golden Vectors in `tests/data/event_id_vectors.json` festgenagelt.
Ändert sich `identity.py`, müssen Vektoren und Website-Implementierung im
selben Review nachgezogen werden. `tests/test_public_event_contract.py` hält
zusätzlich die Feldliste und die Menge der `venue_id`-Werte fest, auf die die
Website ihre kanonischen Veranstaltungsorte abbildet.

Snapshot-Schema 4 ergänzt `first_seen_at` und `content_hash`. Die erste Angabe
bleibt über Läufe stabil; der Hash ändert sich bei einer inhaltlichen Änderung,
nicht aber durch Feed-Reihenfolge oder das Hashfeld selbst. Retention vergleicht
zuerst `event_id` und nutzt den bisherigen Fuzzy-Vergleich nur für alte
Snapshots ohne kompatible ID.

Die redaktionellen Signale `flea_market`, `ahr_wine`, `local_festival`,
`antique_market` und `bonn_local` werden pro Event als `ranking_features`
exportiert. `priority_bonus` ist deren Summe. Der erklärbare Basisscore
(`distance × category × trust`) bleibt davon unverändert.

## Serien und Highlights

Wiederkehrende Veranstaltungen erhalten bei mindestens zwei belegten
Occurrences eine stabile `series_id`, `series_title` und eine `run_id`. Die
Metadaten enthalten die dreistufige Struktur Serie → Run → Occurrence,
Kadenzen (`weekly`, `biweekly`, `monthly`, sonst konservativ `irregular`) sowie
die Zustände `active`, `dormant_seasonal`, `dormant_unknown` und `concluded`.
Ein persistentes `series-ledger.json` sammelt bestätigte und außerhalb des
Publikationsfensters angekündigte Termine. Saisonvertrauen braucht mindestens
zwei beobachtete Jahre; davor bleibt der ehrliche Cold-Start-Zustand
`dormant_unknown`. Geschätzte Folgetermine stehen ausschließlich in
`next_occurrence_estimated`, nie in `next_occurrence` oder `events.json`.

Neben Events und Metadaten wird atomar ein `highlights.json` mit derselben
`run_id` veröffentlicht. Die Auswahl ist offline reproduzierbar und kombiniert
`score`, `ranking_features` und generische Diversitätsgrenzen pro
`venue_id`/Kategorie. Ein LLM kann dieses gültige Basisergebnis später
verfeinern, ist aber keine Voraussetzung. Das Manifest verweist auf alle drei
Artefakte; ein inkonsistentes Highlight-Dokument degradiert den Lauf sichtbar.

Redaktionelle Ausschlüsse erscheinen dort als stabile, maschinenlesbare
`quality:<rule_id>`-Gründe, zum Beispiel `quality:civic.course`. Einzelne
redaktionell gewünschte Reihen einer Quelle nimmt `quality._EDITORIAL_KEEPS`
gezielt von einer Regel aus (Quelle, Regel, Titelfragment). Der
Metadaten-Export enthält außerdem `quality_metrics` und warnende, aber nicht
löschende `quality_warnings`. Ab mindestens zehn Events warnt der Lauf bei mehr
als 6 % `other` insgesamt sowie je Quelle bei mehr als 50 % niedriger
Kategorie-Konfidenz, 25 % ungeklärten Orten, 25 % fehlenden Ortsnamen oder 50 %
redaktionell verworfenen Kandidaten. Steigt die Quote fehlender Orte,
ungeklärter Orte oder niedriger Kategorie-Konfidenz einer Quelle gegenüber dem
vorigen Lauf um mindestens 15 Prozentpunkte, warnt `quality.source-regression`.
Dieselben Einträge stehen aus Kompatibilitätsgründen auch in `source_warnings`.

`quality_metrics.duplicate_candidates` listet höchstens 50 Paare aus
verschiedenen Quellen mit gleichem Datum, passendem Titel und gleichem Ort, die
die Deduplizierung getrennt ließ, mit dem Widerspruch (`time`, `venue`,
`title`). Das ist eine Prüfliste, keine Warnung: Ein geprüftes Paar wird durch
eine Quellenkorrektur oder einen Regressionstest aufgelöst.

Zwei Quellen mit gleichem normalisiertem Titel, Ort und Tag gelten bis 60 Minuten
Startabstand als ein Termin (Einlass vs. Beginn), außer eine Quelle listet den
Titel an dem Tag selbst mehrfach. Ein Einzeltag gleichen Titels im Zeitraum eines
Mehrtagestermins derselben Stadt geht in diesen auf; zwischen zwei
Erstquellen braucht das denselben Ort oder eine Quelle ohne Ortsangabe, und der
Einzeltag darf keine eigene Uhrzeit haben (eine datierte Führung bleibt buchbar).

Die kanonische Grenze repariert Veröffentlichungsfehler für alle Quellen und
vermerkt sie als `quality_warnings` am Event: Platzhalter-Uhrzeiten (`00:00`,
`05:00–04:59`) werden ganztägig (`publication.clock-sentinel`), unformatierte
Beträge über 300 € entfallen (`publication.admission-implausible`),
Listen-Teaser ohne eigenen Inhalt entfallen (`publication.description-teaser`),
abgeschnittene Texte (Ende auf „…“) werden nicht veröffentlicht, sondern dienen
nur als privates Material für eine KI-Zusammenfassung; das Event wird dadurch
KI-Ziel wie eine gesperrte Quelle (`publication.description-truncated`), und
Zusammenfassungssätze mit 23:59/04:59 entfernt
(`publication.summary-placeholder-clock`). Titel verlieren wiederholte
Eventdaten und bei abgesagten oder verschobenen Terminen das Statuswort. Der
ID-Abgleich vergleicht veröffentlichte Titel in derselben bereinigten Form, daher
behalten solche Termine ihre URL. Führt die Deduplizierung einen bereits
veröffentlichten Datensatz in den Gewinner einer anderen Quelle, landet dessen
ID in `previous_event_ids`; die Website leitet sie per 301 um.

Jeder Lauf veröffentlicht außerdem atomisch eine Manifest-Datei neben den
beiden JSON-Dateien. Sie enthält die gemeinsame
`run_id`, den Laufstatus und die zugehörigen Artefaktpfade; Hintergrund-Consumer
sollten nur Snapshots mit einem aktuellen Manifest lesen.

Direkter Python-Aufruf:

```bash
python3 scripts/nrw-events.py 5
```

## Anforderungen

- **Python 3.10+**
- Nur Standardbibliothek: `urllib`, `xml.etree`, `concurrent.futures`, usw.
- Kein `pip install`, keine Drittanbieter-Pakete.

## Tests

```bash
bash scripts/test.sh
```

Der Qualitätslauf bleibt vollständig offline und behandelt `ResourceWarning`
als Fehler, damit nicht geschlossene HTTP-Antworten reproduzierbar fehlschlagen.

## Fokusgebiet

Der Mittelpunkt ist Bonn. Die Standard-Suche nutzt einen Radius von ca. 42 km um
Bonn und bevorzugt Treffer, die für Menschen in Bonn praktisch interessant sind.
Typische Zielgebiete:

- Bonn: Innenstadt, Poppelsdorf, Endenich, Beuel, Bad Godesberg, Ippendorf,
  Dransdorf, Rheinaue
- Natur/Outdoor: Kottenforst, Siebengebirge, Königswinter, Drachenfels,
  Petersberg, Bad Honnef
- Nahbereich: Siegburg, Troisdorf, Bornheim, Meckenheim, Rheinbach
- Nahe Ausflugsregionen: Ahrweiler, Bad Neuenahr-Ahrweiler, Dernau, Mayschoss,
  Ahrtal

Der Name „NRW Events“ ist also etwas breiter, aber der praktische Fokus ist:
**Was lohnt sich für jemanden in oder bei Bonn?**

## Projektstruktur

Der Paketinhalt und alle Quellenmodule werden aus dem Dateisystem generiert;
die Schichtung und Verantwortlichkeiten beschreibt
[`docs/ARCHITECTURE.md`](ARCHITECTURE.md).

See the generated [modules inventory](modules.md).

Bei iCal-Quellen hat das eventbezogene `CATEGORIES`-Feld Vorrang vor dem
statischen `category_hint` des `SourceSpec`; der Hint bleibt der Fallback für
Events ohne eigene Kategorien. Die Signale werden bewusst nicht zusammengeklebt:
Das könnte eine künstlich breite Kategorie-Tüte erzeugen, die die Taxonomie als
unzuverlässig verwirft.

Alle Registry-Einträge liegen schema-validiert in
`sources/registry.json` und tragen ein `region`-Feld. Standard-iCal-, JSON-LD-
und einfache selektorbasierte HTML-Quellen benötigen normalerweise nur einen
neuen Registry-Eintrag plus Fixture-/Vertragstest. `SourceSpec` unterstützt
mehrere Endpoints/Paginierungs-URLs und gecachte Detailseiten. Proprietäre
Parser bleiben als explizit referenzierter Python-Adapter erhalten. Jedes
Quellenmodul stellt eine Funktion `fetch() -> list[dict]`
bereit. Fehler in
einer Quelle brechen den Gesamtlauf nicht ab; die Quelle liefert dann einfach
keine Treffer.

## API-Schlüssel, optional

Die Eventsuche nutzt deterministische öffentliche Quellen und benötigt keine
Such-API-Schlüssel. Online-Suchanbieter sind nicht registriert.

Schlüssel für die optionale redaktionelle KI-Anreicherung können als echte
Umgebungsvariablen gesetzt werden oder über eine lokale `.env`:

```bash
cp .env.example .env
$EDITOR .env
```

Ladereihenfolge: echte Env Vars → `NRW_EVENTS_ENV_FILE` → `.env` im Repo.
Eine `.env` im aktuellen Arbeitsverzeichnis wird aus Sicherheitsgründen nicht
geladen. Echte Umgebungsvariablen gewinnen immer.
**`.env` ist gitignored.**

## Konfiguration über Umgebungsvariablen

Die vollständig kommentierte [`.env.example`](../.env.example) ist die kanonische
Liste aller Einstellungen; `python3 scripts/check_env_docs.py` prüft sie lokal
gegen die Zugriffe im Python-Code.

Die Standardwerte bevorzugen **Vollständigkeit vor Kürze**. Ohne explizite
Begrenzung werden alle gefundenen, deduplizierten und relevanten Events gezeigt.
Die zuletzt beobachtete Zahl `99` war nur das Ergebnis eines konkreten Testlaufs,
kein Limit.

Die CLI kann den bestehenden Tageswert weiterhin positional lesen und bietet
zusätzlich maschinenlesbare, eng gefilterte Abfragen:

```bash
bash scripts/nrw-events.sh 7
bash scripts/nrw-events.sh heute --json
bash scripts/nrw-events.sh wochenende --umkreis 15km --kostenlos
bash scripts/nrw-events.sh heute-abend --kategorie markt,festival
bash scripts/nrw-events.sh --days 7 --json
```

Ein Verb (`heute`, `heute-abend`, `wochenende`) legt sein Zeitfenster selbst
fest; die Kombination mit `--days` wird abgelehnt statt still überschrieben.

`--json` schreibt ausschließlich die gefilterte Eventliste nach stdout und
verändert die Snapshot-Dateien nicht. Logs bleiben auf stderr. CLI-Flags
überschreiben die entsprechenden Umgebungsvariablen.

| Variable                      | Standard | Wirkung |
|-------------------------------|----------|---------|
| `NRW_EVENTS_MAX_PER_SECTION`  | `0`      | Optionale Begrenzung pro Kategorie. `0`/nicht gesetzt = alle Events anzeigen. |
| `NRW_EVENTS_REPORT_MAX_CHARS` | `0`      | Optionale Gesamtlänge des Markdown-Reports. `0`/nicht gesetzt = vollständige Ausgabe. |
| `NRW_EVENTS_DAYS_AHEAD`       | `3`      | Standard-Zeitfenster, wenn kein CLI-Argument gesetzt ist (1–90). |
| `NRW_EVENTS_SCORE_FLOOR`      | `0.4`    | Mindestscore. Niedriger = mehr Treffer und mehr Rauschen. |
| `NRW_EVENTS_RADIUS_KM`        | `42`     | Maximaler Umkreis ab Bonn; entspricht `--umkreis`. |
| `NRW_EVENTS_DESCRIPTION_MAX_CHARS` | `700` | Maximale Länge der normalisierten öffentlichen Kurzbeschreibung; `0` deaktiviert die Kürzung. |
| `NRW_EVENTS_CATEGORIES`       | nicht gesetzt | Kommagetrennte Kategorie-Keys; entspricht `--kategorie`. |
| `NRW_EVENTS_FREE_ONLY`        | `0`      | Nur explizit kostenlose Events; entspricht `--kostenlos`. |
| `NRW_EVENTS_JSON_STDOUT`      | `0`      | Eventliste als reines JSON auf stdout, ohne Snapshot-Publikation; entspricht `--json`. |
| `NRW_EVENTS_DESCRIPTION_MAX_CHARS` | `700` | Allgemeine Obergrenze für normalisierte Beschreibungstexte. |
| `NRW_EVENTS_HIGHLIGHTS_JSON_OUT` | State-Verzeichnis/`highlights.json` | Deterministisches Highlight-Artefakt derselben Snapshot-Generation. |
| `NRW_EVENTS_SERIES_LEDGER_JSON` | State-Verzeichnis/`series-ledger.json` | Dauerhafte Occurrence-Historie für Serien, Runs und Saisonalität. |
| `NRW_EVENTS_CATEGORY_FALLBACK_CACHE` | nicht gesetzt | Optionaler geprüfter Cache für unklare Serien (`source_id` + normalisierter Titel). Es erfolgt kein LLM- oder Netzwerkaufruf. |
| `OPENAI_API_KEY` | nicht gesetzt | OpenAI-Projektschlüssel für die zweistufige Faktenextraktion und neutrale Zusammenfassung der rechtlich eingeschränkten Quellen. Ohne Schlüssel bleiben deren Beschreibungen leer. |
| `OPENROUTER_API_KEY` | nicht gesetzt | OpenRouter-Schlüssel, wenn `NRW_EVENTS_AI_PROVIDER=openrouter` gewählt ist. Anfragen erzwingen ZDR, schließen sammelnde Provider aus und verwenden nur Endpunkte mit Structured Outputs. |
| `NRW_EVENTS_AI_PROVIDER` | `openai` | `openai` nutzt die Responses API; `openrouter` nutzt Chat Completions mit providergetrenntem Cache. |
| `NRW_EVENTS_GEOCODING` | `1` | Pinnt Events ohne Koordinaten über Nominatim mit persistentem Cache: punktgenaue Adresse, sonst Venue-Name und Ort (siehe „Geprüfte Venue-Koordinaten“). `0` schaltet den Schritt ab. |
| `NRW_EVENTS_GEOCODING_BUDGET_SECONDS` | `600` | Laufbudget für neue Nominatim-Abfragen pro Import (≤ 1 Anfrage/s). Übrige Events folgen im nächsten Lauf; früheste Termine zuerst. Für einen einmaligen Rückstand höher setzen. |
| `NRW_EVENTS_AI_ENRICHMENT` | `1` | Aktiviert die AI-Verarbeitung ausschließlich für `bonn-de-events`, `bonn-de-sports`, `marktcom` und `radio-bonn-rhein-sieg`. Die Quellprosa wird unabhängig davon nie veröffentlicht. Zusätzlich prüft Jev bei aktivem Schalter unbekannten Eintritt aller Quellen (siehe `docs/jev-decisions.md`). |
| `NRW_EVENTS_REVIEWED_AI_SUMMARIES_PATH` | nicht gesetzt | Optionales JSON-v1-Manifest mit lokal geprüften `content_reviewed`-Zusammenfassungen. Regeln müssen `source_id`, Titel, stabile `event_ids` und `start_dates` exakt absichern; optionale `links`/`times` werden ebenfalls exakt geprüft. Treffer werden nach finaler Deduplizierung und ID-Abgleich vor der AI angewendet und erzeugen keinen Cache- oder Provideraufruf. Ein gesetztes, fehlerhaftes Manifest bricht den Import ab. |
| `NRW_EVENTS_AI_MODEL` | providerabhängig | Standardmäßig `gpt-5.6-luna` für OpenAI und `deepseek/deepseek-v4-flash-0731` für OpenRouter. Beide Stufen verwenden dasselbe Modell. |
| `NRW_EVENTS_AI_FACTS_REASONING_EFFORT` | `none` | OpenRouter-Reasoning für die Faktenextraktion. DeepSeek V4 Flash unterstützt `none`, `low`, `high` und `max`; jede Kombination verwendet einen getrennten Cache. |
| `NRW_EVENTS_AI_SUMMARY_REASONING_EFFORT` | OpenRouter: `low`, sonst `none` | Reasoning für die neutrale Textstufe, unabhängig von der Faktenstufe. Der lokale DeepSeek-Vergleich zeigte bessere Texte mit `low`; Reasoning-Tokens werden als Output berechnet. |
| `NRW_EVENTS_AI_CACHE_DB` | Cache-Verzeichnis/`ai-enrichment.sqlite3` | Persistente SQLite-Datenbank. Für Dokploy auf ein dauerhaftes Volume legen; standardmäßig wird `NRW_EVENTS_CACHE_DIR` verwendet. |
| `NRW_EVENTS_AI_MAX_ATTEMPTS` | `2` | Höchstens zwei Versuche je AI-Stufe und Fehlerfenster. Eine erfolgreiche erste Stufe wird auch bei Fehlern der zweiten wiederverwendet. |
| `NRW_EVENTS_AI_NEGATIVE_CACHE_HOURS` | `168` | Sperrzeit nach ausgeschöpften Versuchen. `0` hält ein abgelehntes, unverändertes Event dauerhaft leer; neue Quelldaten oder eine neue Pipeline-Version erzeugen einen neuen Cache-Eintrag. Der Standard von einer Woche lässt eine abgelehnte Zusammenfassung erneut versuchen, statt die Seite dauerhaft ohne Text zu lassen. |
| `NRW_EVENTS_AI_TIMEOUT_SECONDS` | `180` | Hartes Gesamtzeitlimit pro AI-Aufruf; lässt DeepSeek Spielraum, verhindert aber endlos tröpfelnde HTTP-Antworten. |
| `NRW_EVENTS_AI_BATCH_TIMEOUT_SECONDS` | `600` | Gesamtbudget für die optionale AI-Anreicherung aller finalen, im Zeitfenster liegenden und global deduplizierten Zieltermine. Nach Ablauf werden Cache-Texte oder reine Stammdaten-Fallbacks verwendet. |
| `NRW_EVENTS_AI_WORKERS` | `8` | Parallel laufende, voneinander unabhängige AI-Cache-/Provider-Aufgaben für finale Zieltermine (1–16). |
| `NRW_EVENTS_AI_MAX_EVENTS` | `0` | Optionales Pilotlimit für den finalen deduplizierten AI-Batch; `0` verarbeitet alle Zielevents. |
| `NRW_EVENTS_AI_MAX_NEW_CACHE_ROWS_PER_DAY` | `150` | Kostenbremse für neue AI-Cache-Zeilen pro UTC-Tag; `0` hebt das Limit nur für bewusst überwachte Läufe auf. |
| `NRW_EVENTS_USER_AGENT`       | moderner Chrome UA | Optionaler Override für HTTP-Requests an öffentliche Quellen. |
| `NRW_EVENTS_HTTP_RETRY_ATTEMPTS` | `5` | Maximale Versuche für temporäre HTTP-/Netzwerkfehler (`429`, `5xx`, Timeouts). |
| `NRW_EVENTS_HTTP_RETRY_BASE_SECONDS` | `1.0` | Basis für exponentielles Retry-Backoff mit Jitter. |
| `NRW_EVENTS_HTTP_REQUEST_BUDGET_SECONDS` | `45.0` | Gemeinsames Zeitbudget für Request, Wiederholungen und Backoff; Socket-Timeouts werden an die Restzeit angepasst. |
| `NRW_EVENTS_HTTP_RETRY_MAX_DELAY_SECONDS` | `60.0` | Obergrenze für einzelne Retry-Wartezeiten. |
| `NRW_EVENTS_HTTP_MAX_RESPONSE_BYTES` | `10000000` | Antwortgrößen-Grenze pro HTTP-Request; `0` liest die vollständige Antwort. Der Standard lässt den aktuellen Bonn-Export vollständig durch, begrenzt aber weiterhin fehlerhafte oder unerwartet große Quellen. |
| `NRW_EVENTS_SOURCE_WORKERS` | `4` | Maximale parallele Quellen. Requests an denselben Host werden serialisiert; verschiedene Hosts laufen parallel. |
| `NRW_EVENTS_COMPONENT_WORKERS` | `3` | Gemeinsamer Pool für unabhängige Teilkalender. Maximal `4`; `0` oder `1` deaktiviert ihn. Host-Limits und Quellenfristen bleiben erhalten. |
| `NRW_EVENTS_SOURCE_TIMEOUT_SECONDS` | `600.0` | Zeitbudget für die Netzwerkphase einer Quelle; nachfolgende Requests und Retries werden auf die Restzeit begrenzt. |
| `NRW_EVENTS_SOURCE_PROCESSING_GRACE_SECONDS` | `180.0` | Zusätzliche Worker-Zeit für Validierung und Verarbeitung bereits geholter großer Quellergebnisse. |
| `NRW_EVENTS_SOURCE_BASELINE_MIN_COUNT` | `10` | Ab dieser vorherigen Trefferzahl wird ein neuer Nullstand als Telemetrie-Anomalie markiert. |
| `NRW_EVENTS_MINIMUM_SNAPSHOT_RATIO` | `0.5` | Mindestanteil der vorherigen Ereigniszahl; darunter bleibt der letzte gute Snapshot aktiv. |
| `NRW_EVENTS_MAX_FAILED_SOURCE_RATIO` | `0.5` | Maximaler Anteil fehlgeschlagener aktiver Quellen, bevor der Lauf als fehlgeschlagen gilt. |
| `NRW_EVENTS_BONN_DE_DELAY_SECONDS` | `1.0` | Mindestabstand zwischen serialisierten Requests an `bonn.de`; transiente MyraCDN/Backend-Fehler werden zusätzlich mit Backoff wiederholt. |
| `NRW_EVENTS_GATED_HOST_DELAY_SECONDS` | `1.0` | Mindestabstand zwischen serialisierten Requests je kdvz-Portal hinter dem Botgate (Brühl, Wesseling, Frechen, Hürth, Erftstadt, Zülpich); `bonn.de` nutzt `NRW_EVENTS_BONN_DE_DELAY_SECONDS`. |
| `NRW_EVENTS_GATED_RESPONSE_TTL_HOURS` | `20` | Tages-Cache für erfolgreiche Antworten der kdvz-Portale (`botgate.py`). kdvz sendet `no-store` ohne ETag/Last-Modified, daher wird jede URL höchstens einmal pro Tag gelesen; Wiederholungen und manuelle Läufe am selben Tag lesen lokal. Das Botgate-Cookie wird unter `NRW_EVENTS_CACHE_DIR` bis kurz vor Ablauf wiederverwendet und höchstens einmal pro Prozess neu gelöst. `0` deaktiviert den Antwort-Cache. |
| `NRW_EVENTS_BONN_CALENDAR_LISTINGS` | `0` | `1` crawlt zusätzlich die ~50 paginierten Bonn.de-Kalender- und Kostenlos-Listen. Standardmäßig aus: die RSS-Suche trägt alle Datensätze, bonn.de steht hinter dem kdvz-Botgate. Der citykey-JSON-Feed liefert seit 2.12.2026 404 und wird nicht mehr abgefragt. |
| `NRW_EVENTS_BONN_CALENDAR_MAX_PAGES` | `30` | Sicherheitsgrenze für paginierte Bonn.de-Kalenderseiten. |
| `NRW_EVENTS_BONN_RSS_MAX_PAGES` | `100` | Obergrenze der RSS-Suchseiten (30 Einträge je Seite) über das Importfenster. Seit dem 404 des citykey-JSON-Feeds (2.12.2026) trägt die RSS-Suche alle Datensätze (Dezember 2026: 473 auf 16 Seiten). Erreicht der Lauf die Grenze, meldet die Quelle `CoverageTruncated`. |
| `NRW_EVENTS_BONN_RSS_DETAIL_BUDGET_SECONDS` | leer | Optionale Obergrenze für iCal- und Detailabrufe des RSS-Fensters. Ohne Wert liest die Quelle bis 90 Sekunden vor ihrer Frist. Beide Abrufe liegen im Detail-Cache; was ein kalter Cache nicht schafft, meldet die Quelle als `CoverageTruncated` und holt es in späteren Läufen nach. |
| `BRIGHT_DATA_API_KEY` / `BRIGHT_DATA_ZONE` | nicht gesetzt | Bright-Data-Web-Unlocker-Zugang. vomFASS wird montags ausschließlich darüber aktualisiert; Hofflohmärkte Köln nutzt ihn nach direkten HTTP-429- oder Timeout-Fehlern als Fallback. Die fünf IONAS4-Regionalkalender nutzen ihn nur nach direkten Timeouts oder transienten HTTP-Fehlern. Alle Fallbacks bleiben auf die jeweils fest konfigurierten Quellhosts beschränkt. |
| `NRW_EVENTS_CACHE_DIR` | `~/.cache/nrw-events` | Persistenter Cache für sparsame Detail-Abfragen. |
| `NRW_EVENTS_DETAIL_CACHE_TTL_HOURS` | `1440` | Maximales Alter gecachter HTML-Detailseiten (60 Tage). Detailseiten werden einmal geladen und wiederverwendet, solange Events sie referenzieren; Datum, Zeit und Wegfall kommen aus Listen, Feeds und APIs, die bei jedem Import frisch geladen werden. Späte Änderungen auf einer Detailseite werden in Kauf genommen. Bonn.de cacht fehlgeschlagene Versuche negativ als leeren Body. `0` deaktiviert Speicher- und Platten-Cache. |
| `NRW_EVENTS_DETAIL_CACHE_IDLE_HOURS` | `336` | Detailseiten, die 14 Tage von keinem Event mehr abgerufen wurden, fallen aus dem Cache. Zugriffe werden höchstens täglich persistiert. |
| `NRW_EVENTS_DETAIL_NEGATIVE_CACHE_HOURS` | `24` | Lebensdauer leerer Platzhalter, die Quellen mit `cache_failures=True` (z. B. Bonn.de) nach einem fehlgeschlagenen Detailabruf speichern. Das Auslaufen des eigenen Request- oder Quellbudgets wird nie als Fehler gecacht. |
| `NRW_EVENTS_DETAIL_FAILURE_CACHE_HOURS` | `168` | Dauerhafte 4xx-Antworten (400/401/403/404/405/406/410/451) einer Detailseite werden eine Woche gemerkt und nicht erneut angefragt. Nach drei 401/403/429-Antworten eines Hosts stellt ein Lauf keine weiteren Detail-Requests an diesen Host. |
| `NRW_EVENTS_DETAIL_ENRICHMENT` | `1` | Gemeinsame, gecachte Anreicherung aus primären Detailseiten; `0` deaktiviert sie. |
| `NRW_EVENTS_DETAIL_BATCH_TIMEOUT_SECONDS` | `45`, Bonn.de-Adapter: kein separates Standardbudget | Gesamtbudget für optionale Detailseiten-Abrufe je Quelle; ein expliziter Wert begrenzt auch den Bonn.de-Adapter. Bonn.de liest standardmäßig alle benötigten eindeutigen Detail-URLs innerhalb der Request- und Quellenlimits. Nach Ablauf bleiben die vorhandenen Listendaten erhalten. |
| `XDG_CACHE_HOME` | `~/.cache` | Standardbasis für persistente Detail-Caches, wenn `NRW_EVENTS_CACHE_DIR` fehlt. |
| `NRW_EVENTS_BONN_DETAIL_DESCRIPTION_MAX_CHARS` | `0` | Optionale Obergrenze für den aus einer Bonn.de-Detailseite übernommenen Text. Standardmäßig werden alle erklärenden Absätze und Aufzählungen vollständig übernommen; Logistikblöcke werden weiterhin übersprungen. Ein positiver Wert aktiviert eine satz- bzw. wortnahe Kürzung. |
| `NRW_EVENTS_JSON_OUT`         | Benutzer-State-Verzeichnis | Zielpfad für die Eventliste als JSON-Array. |
| `NRW_EVENTS_META_JSON_OUT`    | Benutzer-State-Verzeichnis | Zielpfad für Metadaten, Quellenstatistik und Warnungen. |
| `NRW_EVENTS_LOG_LEVEL`        | `INFO` | Log-Level (`DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`). |
| `NRW_EVENTS_LOG_FILE`         | nicht gesetzt | Optionaler persistenter Text-Logpfad. |
| `NRW_EVENTS_JSON_LOG_FILE`    | nicht gesetzt | Optionaler JSON-Lines-Logpfad für Monitoring. |
| `NRW_EVENTS_PERFORMANCE` | nicht gesetzt | Als Shell-Variable auf `1` setzen: aggregierte Laufzeit- und CPU-Messung auf stderr. Keine Änderung am öffentlichen Snapshot. Wird vor der Env-Datei gelesen. |
| `NRW_EVENTS_TAXONOMY_CACHE` | `1` | Begrenzter Cache für identische Schlüsselwortprüfungen. `0` deaktiviert ihn vollständig. Regeln und geprüfte Korrekturen bleiben unverändert. |
| `NRW_EVENTS_NORMALIZATION_CACHE` | `1` | Begrenzter Cache für identische Textvergleichsschlüssel einschließlich Trennzeichen. `0` deaktiviert ihn unabhängig vom Taxonomie-Cache. |
| `NRW_EVENTS_ICAL_PRUNE` | `1` | Frühe Auswertung der unveränderten Qualitätsregeln für iCal. Verworfene Kandidaten benötigen keine vollständige Aufbereitung. `0` aktiviert den bisherigen Pfad. Alte Termine werden nicht pauschal entfernt. |
| `NRW_EVENTS_ENV_FILE`         | nicht gesetzt | Expliziter Pfad zu einer `.env`-Datei. |

Beispiel für eine absichtlich kurze, strenge Liste:

```bash
NRW_EVENTS_SCORE_FLOOR=0.7 NRW_EVENTS_MAX_PER_SECTION=5 bash scripts/nrw-events.sh
```

Für den normalen vollständigen Bericht nichts begrenzen:

```bash
unset NRW_EVENTS_MAX_PER_SECTION
bash scripts/nrw-events.sh 7
```

## Scoring

Jedes Event erhält grob:

```text
Distanzscore × Kategoriegewicht × Quellenvertrauen
```

- **Distanz:** Bonn-Zentrum = 1.0, linear fallend auf einer festen 75-km-Skala (`DISTANCE_SCORE_SCALE_KM`, unabhängig vom Radius).
- **Kategorie:** Gewichtungen in `config.CATEGORY_WEIGHT`, z.B. elektronische Musik,
  Architektur, Weinwanderungen, Konzerte, Ausstellungen, Märkte und Outdoor. Wenn
  mehrere Begriffe passen, werden die stärkste Aufwertung und die stärkste
  Abwertung multipliziert; damit wirken auch Gewichte unter 0,8 tatsächlich.
- **Quellenvertrauen:** strukturierte APIs und iCal/JSON-LD sind höher gewichtet
  als fragile HTML-Scrapes oder Suchtreffer.

Events mit Familien-/Kinder-Nebenangebot werden nicht pauschal abgewertet. Nur
wirklich reine Kinderveranstaltungen werden niedriger bewertet.

## Quellen

Strukturierte Quellen werden bevorzugt, danach HTML-Scraping, danach Suche. Alle
Treffer werden live ermittelt. HTTP-Requests verwenden standardmäßig einen
konsistenten, browserähnlichen Header-Satz mit deutscher `Accept-Language` statt
des auffälligen Python-Standard-User-Agents; Quellmodule können Header bei Bedarf
weiterhin gezielt überschreiben.

Die folgende vollständige Liste wird direkt aus `sources/registry.json`
generiert. Die nachfolgenden Absätze erläutern nur besondere Adapter- und
Redaktionsentscheidungen.

See the generated [sources inventory](sources.md).

- **Offizielle strukturierte Daten:** der primäre Bonn.de-Kalender (`bonn.py`) und
  der Veranstaltungskalender der Universität Bonn mit iCal-Feed und gecachten
  Detailseiten (`uni_bonn.py`).
- **Bonn.de-Ergänzungen:** Sportveranstaltungen sowie das jährliche
  „Veranstaltungsjahr“ mit Stadtteilfesten, Kirmes, Märkten und lokalen Terminen
  (`bonn.py`).
- **iCal / RFC 5545:** Harmonie Bonn, Hennef (kompletter MEC-Feed), Siegburg,
  Troisdorf und Wachtberg.
- **JSON-LD / schema.org:** Rheinauen-Flohmarkt, Kinderflohmarkt.com,
  VVS Siebengebirge und
  weitere seitennahe Eventdaten, wenn Quellen strukturierte Eventobjekte anbieten.
- **Direkte Marktveranstalter:** Grote & Hiller, Hofflohmärkte Köln und Cölln
  Konzept liefern Termine, Uhrzeiten, Orte und direkte Veranstaltungsseiten.
  **Rhein Antik** (`rhein_antik.py`) ist der Veranstalter der Antik-, Kunst- und
  Designmärkte auf dem Bonner Friedensplatz sowie in Siegburg, Königswinter und
  Bad Honnef; diese Termine kamen vorher nur zweiter Hand über einen Kölner
  Marktbetreiber und den Bonner Pressekalender herein.
  **Cölln Antik&Design** (`coelln_antik_design.py`) ist ein anderer Betreiber als
  das bereits integrierte Cölln Konzept und bespielt andere Orte: Kölner Flora,
  Gürzenich, Neumarkt, Maternusplatz Rodenkirchen und Rheinauhafen. Die Seite ist
  handgepflegt, entsprechend locker sind die Datumsangaben (Feiertagsnamen,
  mehrere Tage per `+` oder `und`, Monat nur einmal am Ende). Unplausible
  Jahreszahlen aus Tippfehlern werden als erwarteter Qualitätsausschluss
  verworfen, nicht repariert und degradieren keinen ansonsten gesunden Lauf.
- **Rüngsdorfer KulturBad:** komplettes Programm aus dem offiziellen
  Tribe-REST-Feed (`ruengsdorfer_kulturbad.py`) mit Preisen und Ausverkauft-Status.
- **Kuratierte Kino-Sonderformate:** Bonner Kinemathek,
  Rex-Lichtspieltheater/Neue Filmbühne, Internationale Stummfilmtage und
  Kurzfilmwanderung Bonn. Breite Kinoprogramme werden nur bei expliziten Festival-, Open-Air-,
  Preview-, Gesprächs-, Workshop- oder vergleichbaren Event-Markierungen
  übernommen (`cinema_specials.py`); reguläre Vorstellungen bleiben draußen.
- **Food & Genuss in Bonn:** Craftquelle, BFF Bonner Schifffahrt, vomFASS,
  Biertasting Bonn, Ludwig's, Redüttchen, Street Food Bonn, Street Food Festival
  „Das Original“ und Choco Dealer liefern kuratierte
  Primärtermine mit Detailseiten-Anreicherung (`bonn_food.py`).
  **Street Food Bonn** liest beide Landingpages desselben Veranstalters
  (WEvent UG): `street-food-bonn.de` und `streetfood-siegburg.de`. Beide bewerben
  teils dieselben Festivals in leicht abweichender Datumsschreibweise; ein
  gemeinsamer Parser plus die bestehende Entdopplung führt sie zusammen.
  **Street Food Festival „Das Original“** (`street-food-festival.de/bonn`) ist ein
  anderer Veranstalter. Seine `schema.org/FoodEvent`-Auszeichnung wird gepflegt
  nicht mehr: `startDate` zeigt auf eine vergangene Ausgabe und ist kein gültiges
  ISO 8601. Aus dem JSON-LD werden deshalb nur Name, Beschreibung und Ort
  übernommen; **das Datum stammt ausschließlich aus dem sichtbaren HTML**. Ohne
  lesbares Datum im Seitentext wird nichts veröffentlicht und die Quelle meldet
  einen leeren Parse.
  **Choco Dealer** (Bad Godesberg) betreibt eine eigene Buchungsplattform ohne
  JSON-LD; die Terminkarten der Events-Kategorie werden direkt aus dem HTML
  gelesen. Wenn der direkte Buchungspfad eine Tasting-Art ausweist, die
  Marketing-Überschrift aber nicht, ergänzt der Adapter diese sachliche
  Bezeichnung. So kann die allgemeine Titelähnlichkeitsprüfung beispielsweise
  ein parallel bei Radio Bonn/Rhein-Sieg gelistetes „Schokoladentasting“
  zusammenführen, ohne Eventnamen oder Termine hart zu codieren.
- **Kommunale und regionale Kalender:** Königswinter, Meckenheim, Much,
  Naturregion Sieg, IONAS4-Quellen, SiteKit-Kalender, Standard-Feeds,
  regionale HTML-Kalender, Tourismus-/Deskline-Kalender, regionale Venue-Kalender
  und explizit angefragte Bonn/Rhein-Sieg-Spielstätten.
- **Kabarett & Comedy:** Kabarett, Comedy, Impro, Poetry Slam und Kleinkunst
  bleiben wegen der derzeit kleinen Terminmenge Teil von „Theater & Bühne",
  statt eine dünn besetzte eigene Kategorie zu bilden. Pantheon und Haus der
  Springmaus geben passende Genre-Hinweise mit; der Brotfabrik-Feed nutzt sein
  eigenes `Gewerk`-Feld je Termin.
- **Bonner Stadtbezirke:** `make_event` löst ein bloßes „Bonn" zentral über die
  Postleitzahl im Veranstaltungsort auf (Bad Godesberg, Beuel, Hardtberg). Die
  zentralen Postleitzahlen bleiben „Bonn", weil der zentrale Stadtbezirk selbst
  so heißt.
- **Kultur, Nachtleben und NRW-weite Ergänzungen:** Bundeskunsthalle, Bonn.jetzt,
  Tanzschule Max7, AfterJobParty Bonn, RheinEvents und Salsa in Bonn.
- **Bonn.jetzt nur als Fallback:** Die Veranstalter hinter Bonn.jetzt-Karten
  (Studierendenwerk Bonn, VHS Bonn, Datenburg, bitcircus101, Käpt'n Book
  Lesefest) liest `bonn_community.py` direkt. `bonn_jetzt_fallbacks.py`
  verwirft eine Bonn.jetzt-Karte, sobald ein publizierbarer Nicht-Aggregator
  denselben Termin abdeckt; Bonn.jetzt erscheint nur noch ohne Primärquelle.
- **Stadtteilfeste und Bonner Großveranstaltungen:** Bürgerverein Vilich-Müldorf,
  Beuel.net, Bad Godesberg Stadtmarketing, Hardtberg Kultur, BSV Roleber und
  BV Holzlar (`bonn_districts.py`) decken die Vereins- und Ortsfeste ab; der
  Bonner Termin von Rhein in Flammen kommt über `bonn_venues.py`.
- **Literatur in Bonn:** Literaturhaus Bonn (iCal) und Parkbuchhandlung Bad
  Godesberg liefern Autorenlesungen, Buchpremieren und Literaturgespräche
  (`bonn_literature.py`). Stehende Lesekreise und Literaturkreise werden
  bewusst nicht veröffentlicht — sie sind feste Gruppentreffen, keine
  besuchbaren Termine. Kuratierte Reihen, die das besprochene Werk im Titel
  nennen, bleiben erhalten.
- **Theater und Bühne:** Theater Bonn, Junges Theater Bonn, Kleines Theater Bad
  Godesberg, Theater Marabu, Theater im Ballsaal und TiK Theater im Keller.
- **Kommunale MEC-Kalender:** Hennef und Sankt Augustin fahren WordPress mit
  Modern Events Calendar (`mec_municipal.py`). Hennef liefert unter
  `?mec-ical-feed=1` den kompletten Kalender in einer Datei; die öffentliche
  Kalenderseite rendert nur die nächsten zwölf Termine. Sankt Augustin wird über
  die `mec-events`-REST-Kategorie gelesen, die den Marktausläufer Monate voraus
  erreicht. Der REST-Payload enthält **kein** Eventdatum, deshalb kommt das Datum
  aus dem autoritativen Ein-Event-iCal (`?method=ical&id=`). Weil das einen Abruf
  pro Event bedeutet, werden Kandidaten zuerst per Titel auf Second-Hand- und
  Weihnachtsmarkt-Formate eingegrenzt und jeder Kalenderabruf läuft durch den
  persistenten TTL-Cache. MEC trägt bei Weihnachtsmärkten Platzhalterzeiten
  (08–18 Uhr) ein, die der eigenen Beschreibung widersprechen; diese Termine
  werden nur mit ihren Tagen übernommen.
- **Marktverzeichnis nach Format:** marktcom (`marktcom.py`) ist das einzige
  Verzeichnis, dessen Suche gleichzeitig über einen Radius um Koordinaten *und*
  über das Marktformat adressierbar ist. Angefragt werden nur Second-Hand-Formate
  (`WANTED_CATEGORIES`); `Wochenmarkt`, `Garten-/Pflanzenmarkt` und
  `Tiere und Zubehör` werden nie abgefragt, statt sie hinterher wieder
  herauszufiltern. Es werden ausschließlich Listenseiten geladen, keine
  Detailseiten, und die Paginierung endet bei der ersten Seite jenseits des
  Berichtsfensters — ein kurzes Fenster kostet also einen Request pro Format.
  Datensätze von Veranstaltern, die wir bereits direkt lesen, werden verworfen.
- **Keine Online-Suchanbieter:** Die Quellenregistrierung enthält ausschließlich
  konkrete Eventquellen; es gibt keinen Such-Fallback oder Such-API-Schlüssel.

### Quellenautorität bei Duplikaten

`report.source_authority` entscheidet, welcher Publisher den kanonischen Datensatz
besitzt, wenn zwei Quellen dieselbe Veranstaltung melden. Die Stufen sind:

| Stufe | Quellenart |
|-------|------------|
| `3`   | Direkte Veranstalter und kommunale Kalender (Standard) |
| `2`   | Civic-Aggregatoren (`bonn.de`) |
| `1`   | Aggregatoren und **fremde Marktverzeichnisse** |

Marktverzeichnisse listen die Termine der Veranstalter erneut und servieren dabei
auch Termine weiter, die der Veranstalter bereits abgesagt hat. Sie stehen deshalb
bewusst auf Stufe `1` und dürfen ein Dedup-Duell gegen den Veranstalter nie
gewinnen — unabhängig vom Score. Metadaten des Verzeichnisses ergänzen den
Gewinner-Datensatz trotzdem feldweise.

`krencky24.de`, `meine-flohmarkt-termine.de` und `meine-kunsthandwerker-termine.de`
gehören einem Betreiber (Kampagne Spezial GmbH) und liefern eine gemeinsame
Datenbank von einem Host. Sie listen sich gegenseitig; sinnvoll ist genau ein
Frontend als Quelle.

Das Ahrtal, z.B. Ahrweiler, Bad Neuenahr, Dernau und Mayschoss, ist trotz des
NRW-Namens im praktischen Suchraum, weil es von Bonn gut erreichbar ist und für
Wein, Wandern und Wochenendausflüge relevant sein kann.

## Eine neue Quelle hinzufügen

Viele deutsche Veranstaltungsseiten nutzen WordPress mit „The Events Calendar“.
Oft gibt es einen iCal-Feed unter `?post_type=tribe_events&ical=1`. iCal oder
JSON-LD ist stabiler als HTML-Scraping.

1. Quelle prüfen:
   ```bash
   curl -sL '<url>' | grep -c 'BEGIN:VEVENT'         # iCal
   curl -sL '<url>' | grep -c 'application/ld+json'  # JSON-LD
   ```
2. Standard-iCal/JSON-LD: einen `SourceSpec` in `sources/__init__.py` und einen
   Vertragstest in `tests/sources/parser_cases.py` ergänzen.
3. Nur für proprietäre Formate ein Modul mit `fetch()` schreiben und es in
   `CUSTOM_SOURCES` registrieren; dabei die gemeinsamen Parser verwenden.
4. Neue Orte in `config.VENUE_COORDS` ergänzen, damit die Distanzwertung stimmt.

## Ausgabe

- **Markdown auf stdout:** Kategorien, Eventname, Datum/Zeit, Ort, Distanz,
  Bewertung, Beschreibung und Link.
- **JSON im Benutzer-State-Verzeichnis:** vollständige deduplizierte und
  bewertete Eventliste als Top-Level-Array. Dieser Vertrag bleibt stabil für
  einfache Weiterverarbeitung.
- **Quellfakten `details`:** optionales Objekt je Event mit `performance`
  (`premiere`, `revival`, `final`), `age`, `language`, `performers`,
  `programme` und `video_url`. Adapter füllen es nur aus expliziten Quellfeldern
  oder beschrifteten Seitenelementen (Theater-Bonn-API und Programmkopf, Junges
  Theater, Theater Marabu, Beethovenfest-API, schema.org `performer` und
  `typicalAgeRange`), nie aus Fließtext oder KI. `event_details.canonical_details`
  verwirft unbekannte Schlüssel und unsichere URLs. `details` geht nicht in
  `content_hash` ein, damit geprüfte Texte stabil bleiben.
- **Metadaten-JSON daneben:** Zeitfenster,
  Radius, Score-Schwelle, Roh-Zählungen je Quelle, hart fehlgeschlagene Quellen,
  weiche Quellenwarnungen, eine kompakte analysierbare Problemliste
  (`import_issues`), den detaillierten Status jeder Quelle (`source_results`),
  stabile Kategorie-Taxonomie und einen `events_path` auf die Eventliste. Der Laufstatus ist
  `healthy`, `degraded` oder `failed`; einzelne fehlgeschlagene/degradierte
  Quellen werden als `degraded` veröffentlicht und beenden den Prozess mit Exit 0,
  solange der Lauf weiterhin Events erzeugt. Wenn `NRW_EVENTS_PREVIOUS_META_JSON`
  auf einen dauerhaften vorherigen Metadaten-Snapshot zeigt, behält ein degradierter
  Lauf außerdem nicht abgelaufene Events vorübergehend unerreichbarer Quellen bei.
  Planmäßig nur wöchentlich aktualisierte Quellen werden an den übrigen Tagen als
  `scheduled_skip` geführt und behalten ebenfalls nur ihre noch nicht abgelaufenen Events.
  Frische Quelldaten gewinnen bei der Deduplizierung; abgelaufene Cache-Events werden
  entfernt. `fresh_event_count`, `retained_event_count`,
  `expired_retained_event_count` und `retained_sources` dokumentieren die Entscheidung.
  Während eines nachgewiesenen Ausfalls von `bonn-de-events` gilt die normale
  Sieben-Tage-Grenze für diese Quelle nicht. Bereits veröffentlichte Termine bleiben
  bis zu ihrem Ende im Zeitfenster. Frische Daten und bestätigte Absagen haben Vorrang.
  Erfolgreiche leere Quellen ersetzen ihren bisherigen Snapshot; nur Fehler,
  Parser-Leerstände, planmäßige Auslassungen und auffällige Nullergebnisse lösen
  die Aufbewahrung aus. Ein bestätigter auditierter Radio-Fallback, dessen Lead
  in diesem Lauf fehlt oder ungültig geworden ist, wird ebenfalls aufbewahrt:
  der aus dem Manifest publizierte Datensatz hat keinen eigenen Runner, der
  seinen Ausfall melden könnte. Fenster- und Ablaufprüfung bleiben davon unberührt.
  `failed` bleibt für Läufe ohne veröffentlichbare Events oder
  Infrastruktur-/Konfigurationsfehler reserviert.

Der lokale Canary ruft die öffentlichen Quellen live ab und vergleicht ihre
Rohzählungen mit dem letzten gesunden Metadaten-Snapshot. Er schreibt bei
`degraded`, `failed`, `parser_empty` oder einer Baseline-Anomalie einen
Markdown-Bericht und beendet sich mit Status 1. GitHub Actions sind für dieses
Repository deaktiviert; der Canary wird daher bewusst lokal oder über einen
eigenen Scheduler ausgeführt:

```bash
bash scripts/run_canary.sh
# optionales persistentes Zustandsverzeichnis
bash scripts/run_canary.sh /pfad/zum/canary-state

# Beispiel: täglich um 06:15 Uhr über cron ausführen
15 6 * * * cd /pfad/zu/nrw-events && bash scripts/run_canary.sh
```

Der Canary ist der Operator-Vertrag für Teilabbrüche: Ein Rückgang einer Quelle
auf null oder auf weniger als die Hälfte ihrer letzten Rohzählung wird als
Baseline-Anomalie gemeldet. Retention schützt dabei die Veröffentlichung, ersetzt
aber nicht die Alarmierung.

Für reproduzierbare Offline-Auswertungen der KI-Anreicherung dient
`scripts/evaluate_ai_enrichment.py`. Geprüfte Ortsvorschläge werden mit
`scripts/enrich_verified_venue_locations.py` in einen Snapshot übernommen; beide
Werkzeuge ändern keine Live-Quelle. Der kanonische installierte Einstiegspunkt ist
`nrw-events`; `scripts/nrw-events.sh` bleibt der Repository-Wrapper für lokale Läufe.

Parser-Fixtures lassen sich ausschließlich für die in
`tests/fixtures/manifest.json` allowlisteten URLs aktualisieren:

```bash
python scripts/refresh_fixtures.py --source uni-bonn
python scripts/refresh_fixtures.py --source uni-bonn --dry-run
```

Standardmäßig wird die vollständige Liste ausgegeben. Gekürzt wird nur, wenn
`NRW_EVENTS_MAX_PER_SECTION` explizit gesetzt wird.

## Anpassung

Häufige Anpassungen:

- `config.CATEGORY_WEIGHT` — Ranking an eigene Interessen anpassen.
- `config.BONN_LAT`, `config.BONN_LON`, `MAX_RADIUS_KM` — Suchmittelpunkt/Radius ändern.
- `config.VENUE_COORDS` — Orte für genauere Distanzwerte ergänzen.
- `sources/__init__.py` — Quellen hinzufügen oder entfernen.

## Entwicklung und Qualitätssicherung

Reproduzierbare Offline-Messungen und den strengen Snapshot-Vergleich beschreibt
[`docs/performance.md`](performance.md).

Die Laufzeit selbst braucht keine Drittanbieter-Pakete. Der kanonische lokale
Testlauf ist:

```bash
bash scripts/test.sh

# einzelnes Modul
bash scripts/test.sh tests.test_report
```

Die optionalen Entwicklungswerkzeuge werden gemeinsam installiert und ebenfalls
lokal ausgeführt; GitHub Actions sind deaktiviert:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[dev]'
.venv/bin/ruff check .
.venv/bin/mypy
PATH="$PWD/.venv/bin:$PATH" NRW_EVENTS_COVERAGE=1 bash scripts/test.sh
.venv/bin/python scripts/check_env_docs.py
.venv/bin/python scripts/generate_docs.py --check
```

Schneller Smoke-Test ohne echte Ausgabedateien im Repo:

```bash
tmpdir=$(mktemp -d)
NRW_EVENTS_JSON_OUT="$tmpdir/events.json" \
NRW_EVENTS_META_JSON_OUT="$tmpdir/meta.json" \
python3 scripts/nrw-events.py 3 >/tmp/nrw-events-smoke.md
python3 - "$tmpdir/meta.json" <<'PY'
import json, sys
meta = json.load(open(sys.argv[1]))
print(meta["event_count"])
print(meta["source_counts_raw"])
print(meta.get("source_warnings", []))
print(meta.get("import_issues", []))
PY
```

Ein erfolgreicher Lauf ist nicht nur ein Exit-Code: Prüfe auch `event_count`,
wichtige Quellenzählungen, `source_warnings` und `import_issues`, weil einzelne
öffentliche Seiten degradiert sein können, ohne den Gesamtlauf zu stoppen.

### Geprüfte Venue-Koordinaten

Die geprüfte Venue-Registry bleibt die Primärquelle. Danach pinnt
`geocoding.geocode_missing` beim Import nur noch Events ohne Koordinaten über
Nominatim (ein Thread, ≥ 1,1 s Abstand, identifizierender User-Agent,
SQLite-Cache `geocoding-v1.sqlite3` im Cache-Verzeichnis, 120 s Laufbudget über
`NRW_EVENTS_GEOCODING_BUDGET_SECONDS`, früheste Termine zuerst, Abbruch bei
Fehlern oder Rate-Limit). Einmal gefundene Pins bleiben: Treffer
verfallen im Cache nie, nur Fehlschläge werden nach 90 Tagen erneut gefragt.
Dauerhaft versioniert liegen Pins in
`scripts/nrw_events/geocoded_addresses.json` (Query → Koordinate); sie gehen
auch bei verlorenem Cache nicht verloren und werden vor jedem Lookup genutzt. Akzeptiert wird nur ein
punktgenauer Treffer: PLZ, Ort, Straße und Hausnummer stimmen überein. Ohne
Hausnummer gilt das nur für eine Straße oder einen Platz, der selbst der
Veranstaltungsort ist und dessen PLZ passt (`Merler Winkel`, 53340). Solche Events tragen
`location_source="geocoded_address"`.

Pinnt die Adresse nicht (keine, nur PLZ und Ort, oder kein punktgenauer
Treffer), folgt die Suche nach `Venue-Name, Ort, Deutschland` – dasselbe
Query-Format wie der Recherche-Cache, der deshalb als Seed taugt. Der Treffer
muss die Bewertung der Venue-Recherche bestehen (`candidate_score` ≥ 9 mit
Namens- und Ortsübereinstimmung, ohne PLZ-, Hausnummern- oder Straßenkonflikt),
darf keine Fläche (Ort, Stadtteil, Weiler) und ohne straßenartigen Venue-Namen
keine Haltestelle, kein Parkplatz und keine Wohnstraße sein. Generische
Einzelwörter (`Dorfplatz`, `Parkplatz`) und Online-Angaben werden nicht gesucht.
Solche Events tragen `location_source="geocoded_venue"`, ihre versionierten Pins
`"method": "venue"`. Falsche Namenstreffer kommen mit Begründung in
`rejectedVenues` derselben Datei und werden danach nie mehr per Name gesucht.
`NRW_EVENTS_GEOCODING=0` schaltet den Schritt ab; die Offline-Tests tun das immer.

Backfill oder Nachpflege der versionierten Pins aus einem Feed- oder
Archiv-Snapshot, optional mit dem Recherche-Cache als Seed (ohne Laufbudget,
weiterhin ≤ 1 Anfrage/s):

```bash
cd scripts && NRW_EVENTS_GEOCODING=1 python3 -m nrw_events.geocoding \
  /path/to/events-archive.json --seed ../.cache/venue-geocoding/nominatim.json
```

Neue Venues mit Namen und Aliasen kommen weiterhin über den reproduzierbaren,
redaktionell geprüften Offline-Workflow in die Registry:

```bash
# 1. Noch nicht aufgelöste Venue-Gruppen aus einem Feed-Snapshot erfassen
make venue-audit VENUE_FEED=/path/to/events-with-metadata.json \
  VENUE_AUDIT=/tmp/venue-audit.json

# 2. Kandidaten mit persistenten Caches recherchieren
python3 scripts/research_venue_geocoding.py /tmp/venue-audit.json \
  --cache /path/to/nominatim-cache.json \
  --photon-cache /path/to/photon-cache.json \
  --output /tmp/venue-proposals.json

# 3. Reviewte Vorschläge bauen; manuelle/rejected Entscheidungen stehen in
#    scripts/venue_geocoding_decisions.json
python3 scripts/build_verified_venue_locations.py /tmp/venue-proposals.json \
  --registry scripts/nrw_events/verified_venue_locations.json \
  --decisions /tmp/venue-decisions.json

# CI-Reproduzierbarkeitsprüfung gegen den versionierten Vorschlagsstand
make venue-registry-check
```

`checkedAt` bleibt für unveränderte Einträge stabil und ändert sich nur, wenn
sich Koordinaten, Adresse, Aliase oder Evidenz ändern.

## Lizenz

MIT — siehe [LICENSE](../LICENSE).

## Disclaimer

Dieses Tool aggregiert öffentlich verfügbare Eventinformationen von Drittseiten.
Bitte Datum, Uhrzeit, Ort, Preis und Tickets immer auf der offiziellen Eventseite
prüfen, bevor du losgehst. Respektiere die Nutzungsbedingungen und Rate Limits der
jeweiligen Quellen.

Dieses Projekt ist unabhängig von den genannten Datenquellen. Es ist keine
offizielle Eventdatenbank und keine Zusicherung, dass eine Veranstaltung wirklich
stattfindet, vollständig beschrieben oder noch verfügbar ist.

## Import-Checkpoints für Consumer-Releases

`python -m nrw_events.checkpoint` speichert und prüft transportierbare Importausgaben.
Der Consumer liefert eine Identität aus Importer-Code, Konfiguration und vorherigem
Snapshot. Events, Metadaten, Highlights und Serien-Ledger werden gemeinsam mit
Prüfsummen gespeichert; fehlgeschlagene Importe und beschädigte oder mehr als
36 Stunden alte Checkpoints werden abgewiesen.

```sh
PYTHONPATH=scripts python3 -m nrw_events.checkpoint capture /path/to/checkpoint \
  --identity <input-hash> --events /path/to/events.json \
  --metadata /path/to/metadata.json --highlights /path/to/highlights.json \
  --series /path/to/series-ledger.json
PYTHONPATH=scripts python3 -m nrw_events.checkpoint inspect /path/to/checkpoint --identity <input-hash>
```

`restore` verwendet dieselben Ausgabeparameter wie `capture`. Es validiert den
vollständigen Checkpoint vor dem Schreiben. So kann eine nachgelagerte Website
nach einem Buildfehler fortsetzen, ohne die Quellen erneut abzurufen. Der
Website-Release-Befehl übernimmt Identitäten und Wiederanlauf automatisch;
siehe dort `docs/release-workflow.md`.

### Content continuity after calendar failover

A reconciled occurrence that switches sources retains missing permitted source prose only when its title, city, dates, times and scheduled status are unchanged and duplicate identity is confirmed. Fresh prose remains authoritative; restricted calendar copy is never restored.

AI transport failures and incomplete responses retry after one hour. Rejected summary drafts retry after six hours using their cached facts. Legacy week-long negative-cache entries for those drafts use the same shorter window. Other refusals retain the configured negative-cache policy. Summary checks accept times documented in programme/accessibility facts and distinguish book readings from booking requirements.

## Optional Jev decisions

`JEV_OPENROUTER_API_KEY` selects a dedicated Decisions API key (blank/unset
falls back to `OPENROUTER_API_KEY`). `JEV_OPENROUTER_MODEL` defaults to
`typesafe/jev-1.13`. These server-side settings configure the decision client and enrichment routing. See [Jev usage](jev-decisions.md).

`NRW_EVENTS_AI_JEV_ENABLED` defaults to true; set false for legacy extraction.
On cache misses the importer uses Jev for fact coverage and category decisions,
with generative extraction as fallback. Existing successful caches remain valid.
