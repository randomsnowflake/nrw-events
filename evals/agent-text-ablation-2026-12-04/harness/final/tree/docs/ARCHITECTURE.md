# Architecture

`nrw-events` is a standard-library event importer with a declarative source
registry and dedicated adapters for proprietary pages. It publishes one
validated snapshot plus metadata, highlights, and a recurring-series ledger.

## Runtime flow

```text
CLI / runner
  -> validated SourceSpec registry
  -> declarative adapters or sources/*.py
  -> RawEvent dictionaries
  -> validation and canonical event contracts
  -> deduplication, ranking, series, and highlights
  -> atomic snapshot publication
```

`runner.py` exposes the public import API through a compatibility facade.
`import_cli.py` owns configuration, `source_execution.py` source fan-out and
health, `import_orchestration.py` pipeline composition, and
`snapshot_publication.py` snapshot assembly and atomic publication. A source failure is data
in the run result; one adapter must not terminate unrelated adapters.

## Import and detail boundaries

`import_orchestration.py` composes `source_batch.py` (worker deadlines and
collection), `publication_selection.py` (retention, dedupe, identity and reviewed
summaries), and `publication_enrichment.py` (optional AI and series). Frozen
results in `import_phases.py` carry rows, warnings and metrics. Optional outputs
must preserve cardinality and occurrence ownership; a violation keeps original
events and records a warning rather than truncating or failing the whole import.

`detail_enrichment.py` owns networking, deadlines, cache and field application.
`detail_parsing.py` and `detail_extractors/` parse supplied HTML without effects.
The ordered `DetailSpec` registry groups dispatch, shared-URL and fallback policy;
`DetailContext` distinguishes no match (`None`) from a matched but empty result
that blocks generic fallback. Missing or empty facts never erase existing fields.

Admission and reconciliation vectors in `tests/data/` are also consumed by the
website contract generator. `reconciliation_rules.py` contains the identical
occurrence-clock rule copied into the consumer, whose runtime does not require
this checkout. Producer `source_links` matching remains an intentional difference
from legacy consumer matching; the vectors record separate expectations.

## Layers and dependency direction

1. **Contracts and runtime state** — `models.py`, `runtime.py`, `health.py`,
   `source_types.py`, and `config.py` define typed values and validated settings.
2. **Domain policy** — `category_taxonomy.py`, `dates.py`, `identity.py`,
   `location.py`, `normalization.py`, `quality.py`, `richtext.py`, `scoring.py`,
   `series.py`, `title_normalization.py`, and `validation.py` implement reusable
   decisions without source-specific event data.
3. **Shared ingestion implementation** — `http.py`, `text.py`, `event_builder.py`,
   `ical.py`, `jsonld.py`, `listing_parsers.py` and `detail_cache.py` own their
   implementations. `run_state.py` owns compatibility runtime state. `core.py`
   is a lazy compatibility facade; it routes legacy names to the owning modules.
4. **Compatibility facade** — `common.py` exposes legacy names and mutable window
   compatibility while adapters migrate to focused modules and `RunContext`.
   It must not acquire new source-specific policy.
5. **Sources** — `source_specs.py` loads `sources/registry.json`. Standard iCal,
   JSON-LD, and selector-based HTML integrations are declarative. Files under
   `sources/` exist for proprietary parsing or an explicitly grouped adapter and
   return raw event records; they do not publish files.
6. **Post-processing and output** — `deduplication.py`, `dedup_merge.py`,
   `ranking.py`, `highlights.py`, and `series.py` consume canonical records.
   `report.py` is the compatibility API for reporting/deduplication;
   `import_orchestration.py` coordinates durable publication.

Dependencies point from orchestration and sources toward contracts and shared
domain modules (import rules: `tests/test_module_boundaries.py`). Source adapters
must not mutate another adapter's state.

## Source identity and health

Every registry row has a normalized stable `id`, display name, region, adapter,
and endpoint or callable contract. Aggregators with independently failing child
calendars also expose machine-readable child identities. Health is recorded per
endpoint and logical source before report-window filtering, so an empty parser,
scheduled skip, transport failure, and healthy zero-event result stay distinct.
