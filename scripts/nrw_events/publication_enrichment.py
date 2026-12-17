"""Owning implementation of import orchestration; core is a compatibility facade."""

from __future__ import annotations

import re
import sqlite3
import time
from collections import Counter
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace

from . import (
    ai_decisions,
    ai_enrichment,
    ai_transport,
    event_types,
    geocoding,
    performance,
    title_kind,
)
from . import retention_policy as _impl_retention_policy
from . import series as series_entities
from .health import (
    SourceResult,
    SourceStatus,
    diagnostic_warning,
    sanitized_warning,
)
from .identity import content_hash, event_id
from .import_phases import PublicationEnrichment, PublicationSelection, SourceBatch
from .models import CanonicalEvent
from .observability import log
from .runtime import RunContext
from .validation import EventValidationError, validate_event


def _publication_ai_input(
    event: CanonicalEvent, results: dict[str, SourceResult],
) -> dict[str, object]:
    """Reattach one dedup winner's private prose without serializing it."""
    raw: dict[str, object] = event.to_dict()
    if ai_enrichment.is_thin_free_copy(raw):
        # Free copy is public and is the AI material itself; keeping it also
        # preserves the fallback for events retained through a source outage.
        return raw
    raw["description"] = ""
    raw["description_html"] = ""
    # After AI enrichment filled time/venue/city, only the preserved ID still
    # equals the key the private material was stored under.
    keys = {event_id(replace(event, preserved_event_id="")), event.preserved_event_id} - {""}
    matches = [
        item
        for result in results.values()
        for item in result._ai_source_material
        if item.get("event_id") in keys
        and item.get("source_id") == event.source_id
        and item.get("title") == event.title
        and item.get("start_date") == event.start_date
    ]
    # Same-source duplicates can share a stable occurrence ID. The winner's
    # score survives field-wise metadata enrichment, so use it only to narrow
    # such collisions without depending on mutable time or link fields.
    score_matches = [item for item in matches if item.get("score") == event.score]
    if score_matches:
        matches = score_matches
    materials = {str(item["material"]) for item in matches}
    # Conflicting exact records are ambiguous. Structured master data remains a
    # safe AI input, but no arbitrary duplicate's private prose is selected.
    if len(materials) == 1:
        raw["description"] = materials.pop()
    return raw


def _resolve_unknown_admission(events: list[CanonicalEvent], results: dict[str, SourceResult]) -> Counter[str]:
    """Resolve unknown admission from the event's own source text with a confident Jev answer."""
    outcomes: Counter[str] = Counter()
    settings = ai_enrichment.settings_from_env()
    # Jev classification is independent of NRW_EVENTS_AI_ENRICHMENT, which only switches importer prose.
    if not (settings.jev_enabled and settings.jev_api_key):
        return outcomes
    # Run budget: unanswered events stay unknown until a later run. Answers are
    # cached, so only new source text costs time.
    deadline = time.monotonic() + 180
    settings.cache_db.parent.mkdir(parents=True, exist_ok=True)

    def ask(index: int) -> str | None:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return "out_of_time"
        event = events[index]
        raw = _publication_ai_input(event, results) if ai_enrichment.is_target_event(event) else event.to_dict()
        # SQLite connections are per thread; evaluate_cached locks per cache key.
        with closing(sqlite3.connect(settings.cache_db, timeout=30)) as connection:
            return ai_decisions.resolve_admission(
                connection, raw, ai_enrichment._source_material(raw),
                model=settings.jev_model, api_key=settings.jev_api_key,
                timeout_seconds=min(15.0, remaining),
            )

    unknown = [
        index for index, event in enumerate(events)
        if not (event.price.strip() or event.admission_basis or event.admission["isFree"] is not None
                or event.admission["amount"] is not None)
    ]
    with ThreadPoolExecutor(8) as pool:
        answers = list(zip(unknown, pool.map(ask, unknown), strict=True))
    for index, choice in answers:
        event = events[index]
        outcomes[choice or "unanswered"] += 1
        if choice is None or choice == "out_of_time":
            continue
        price = ai_decisions.ADMISSION_PRICES.get(choice)
        # A confident "source states no single visitor price" is a finished review, not a gap.
        update: dict[str, object] = (
            {"price": price, "admission_basis": "explicit"} if price else {"admission_checked": True}
        )
        try:
            events[index] = validate_event({**event.to_dict(), **update})
        except EventValidationError:
            outcomes["rejected"] += 1
    return outcomes


OCCURRENCE_FIELDS = ("start_date", "date", "end_date", "time", "time_note")


def _date_free_input(event: CanonicalEvent, results: dict[str, SourceResult]) -> tuple[dict[str, object], str]:
    raw = _publication_ai_input(event, results) if ai_enrichment.is_target_event(event) else event.to_dict()
    # Without prose the label-bound fallback would carry occurrence dates into
    # the cache key; recurring dates must share one answer.
    return raw, ai_enrichment._source_material({**raw, **dict.fromkeys(OCCURRENCE_FIELDS, "")})


def _resolve_audience(events: list[CanonicalEvent], results: dict[str, SourceResult]) -> Counter[str]:
    """Add a confident Jev audience (children, family, adults) as an additive event type."""
    outcomes: Counter[str] = Counter()
    settings = ai_enrichment.settings_from_env()
    if not (settings.jev_enabled and settings.jev_api_key):
        return outcomes
    # Same run budget as admission; answers are cached by date-free source text.
    deadline = time.monotonic() + 180
    settings.cache_db.parent.mkdir(parents=True, exist_ok=True)

    def ask(index: int) -> str | None:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return "out_of_time"
        raw, material = _date_free_input(events[index], results)
        with closing(sqlite3.connect(settings.cache_db, timeout=30)) as connection:
            return ai_decisions.resolve_audience(
                connection, raw, material,
                model=settings.jev_model, api_key=settings.jev_api_key,
                timeout_seconds=min(15.0, remaining),
            )

    with ThreadPoolExecutor(8) as pool:
        answers = list(pool.map(ask, range(len(events))))
    for index, choice in enumerate(answers):
        outcomes[choice or "failed"] += 1
        if choice is None or choice == "out_of_time":
            # A retained event keeps its previous audience until a later run answers.
            continue
        event = events[index]
        kept = set(event.event_types) - event_types.AUDIENCE_EVENT_TYPES
        audience = ai_decisions.AUDIENCE_TYPES.get(choice)
        updated = sorted(kept | ({audience} if audience else set()))
        if updated == event.event_types:
            continue
        try:
            events[index] = validate_event({**event.to_dict(), "event_types": updated})
        except EventValidationError:
            outcomes["rejected"] += 1
    return outcomes


_STATED_MIN_AGE = re.compile(r"\d{1,2}")


def age_eligible(event: CanonicalEvent) -> bool:
    """Children's programmes worth an age range; Martinszüge and adult events never are."""
    types = set(event.event_types)
    if types & {"adults", "st-martin"}:
        return False
    stated = _STATED_MIN_AGE.search(str(event.details.get("age") or ""))
    return (event.category_key == "kids" or bool(types & {"children", "family"})
            or (stated is not None and int(stated[0]) <= 12))


def _resolve_age_ranges(events: list[CanonicalEvent], results: dict[str, SourceResult]) -> Counter[str]:
    """Set age_min/age_max of children's events from a confident Jev answer."""
    outcomes: Counter[str] = Counter()
    settings = ai_enrichment.settings_from_env()
    if not (settings.jev_enabled and settings.jev_api_key):
        return outcomes
    deadline = time.monotonic() + 180
    settings.cache_db.parent.mkdir(parents=True, exist_ok=True)
    eligible = [index for index, event in enumerate(events) if age_eligible(event)]

    def ask(index: int) -> tuple[int | None, int | None] | str | None:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return "out_of_time"
        raw, material = _date_free_input(events[index], results)
        with closing(sqlite3.connect(settings.cache_db, timeout=30)) as connection:
            return ai_decisions.resolve_age_range(
                connection, raw, material,
                model=settings.jev_model, api_key=settings.jev_api_key,
                timeout_seconds=min(15.0, remaining),
            )

    with ThreadPoolExecutor(8) as pool:
        answers = dict(zip(eligible, pool.map(ask, eligible), strict=True))
    for index, event in enumerate(events):
        if index not in answers:
            ages: tuple[int | None, int | None] | str | None = (None, None)  # no longer a children's event
        else:
            ages = answers[index]
            outcomes["failed" if ages is None else "out_of_time" if ages == "out_of_time"
                     else "assigned" if ages[0] is not None else "uncertain"] += 1
        if not isinstance(ages, tuple):
            # A retained event keeps its previous ages until a later run answers.
            continue
        if ages == (event.age_min, event.age_max):
            continue
        try:
            events[index] = validate_event({**event.to_dict(), "age_min": ages[0], "age_max": ages[1]})
        except EventValidationError:
            outcomes["rejected"] += 1
    return outcomes

JEV_UNANSWERED = frozenset({"unanswered", "failed", "out_of_time", "rejected"})


def jev_outage_warning(settings: ai_enrichment.AISettings, event_count: int, outcomes: Sequence[Counter[str]]) -> dict[str, str] | None:
    """A snapshot warning when enabled Jev answered nothing, whatever the cause.

    From 3 to 17 December 2026 a gate on the prose switch skipped Jev silently and the
    feed lost every audience type and age. Persisted warnings reach the refresh alert.
    """
    if not settings.jev_enabled or not event_count:
        return None
    if not settings.jev_api_key:
        reason = "Jev is enabled but no key is set"
    elif not any(count for outcome in outcomes for key, count in outcome.items() if key not in JEV_UNANSWERED):
        reason = f"no Jev answer for {event_count} events ({dict(sum(outcomes, Counter()))})"
    else:
        return None
    return diagnostic_warning(
        "ai-enrichment", "JevDecisionsMissing",
        f"Jev admission, audience and age decisions are missing: {reason}; ages and audience types will be empty",
    )


def _resolve_title_kinds(events: list[CanonicalEvent], results: dict[str, SourceResult]) -> Counter[str]:
    """Name what an opaque title is ("NAHT" -> "Gruppenausstellung") from the event's own text."""
    outcomes: Counter[str] = Counter()
    settings = ai_enrichment.settings_from_env()
    if not (settings.enabled and settings.api_key):
        return outcomes
    indexes = [index for index, event in enumerate(events) if title_kind.needs_kind(event.title)]
    if not indexes:
        return outcomes
    client = (
        ai_transport.OpenRouterClient(settings) if settings.provider == "openrouter"
        else ai_transport.ResponsesClient(settings)
    )
    # Run budget: unanswered titles keep their kind until a later run; answers are cached.
    deadline = time.monotonic() + 120
    settings.cache_db.parent.mkdir(parents=True, exist_ok=True)

    def ask(index: int) -> tuple[str, str]:
        if time.monotonic() > deadline:
            return "out_of_time", ""
        event = events[index]
        raw = _publication_ai_input(event, results) if ai_enrichment.is_target_event(event) else event.to_dict()
        # Prose only: the label-bound fallback would ground a kind in the category alone.
        prose = ai_enrichment._source_material(
            {"description": raw.get("description"), "description_html": raw.get("description_html")}
        )
        material = "\n\n".join(part for part in (prose, event.ai_summary.strip()) if part)
        if not material:
            return "no_text", ""
        try:
            with closing(sqlite3.connect(settings.cache_db, timeout=30)) as connection:
                kind = title_kind.resolve(
                    connection, client, model=settings.model, title=event.title,
                    category=event.category_label or event.category, venue=event.venue,
                    city=event.city, material=material,
                )
        except Exception:  # optional enrichment: a provider or cache error keeps the previous kind
            return "failed", ""
        return ("named" if kind else "none"), kind

    with ThreadPoolExecutor(8) as pool:
        answers = list(zip(indexes, pool.map(ask, indexes), strict=True))
    for index, (outcome, kind) in answers:
        outcomes[outcome] += 1
        event = events[index]
        if outcome in {"out_of_time", "failed"} or kind == event.title_kind:
            continue
        try:
            events[index] = validate_event({**event.to_dict(), "title_kind": kind})
        except EventValidationError:
            outcomes["rejected"] += 1
    return outcomes


def _record_publication_ai_metrics(
    events: Sequence[CanonicalEvent],
    source_results: dict[str, SourceResult],
    stats_by_source: dict[str, dict[str, int]],
    duration_ms: int,
    enriched_events: Sequence[CanonicalEvent] = (),
) -> None:
    candidates = Counter(
        event.source_id for event in events if ai_enrichment.is_target_event(event)
    )
    candidate_events = {
        event.source_id: event
        for event in events
        if ai_enrichment.is_target_event(event)
    }
    enriched = Counter(event.source_id for event in enriched_events)
    total = sum(candidates.values())
    for source_id, count in candidates.items():
        result = _impl_retention_policy._source_result_for_identity(source_id, "", source_results)
        if result is None:
            continue
        result.ai_candidate_event_count += count
        result.ai_enriched_event_count += enriched[source_id]
        result.ai_duration_ms += round(duration_ms * count / total) if total else 0
        source_stats = stats_by_source.get(source_id, {})
        result.ai_skipped_event_count += sum(
            value for key, value in source_stats.items()
            if key.endswith("_skipped_event_count")
        )
        result.ai_skipped_without_summary_event_count += sum(
            value for key, value in source_stats.items()
            if key.endswith("_skipped_without_summary_event_count")
        )
        budget_without_summary = sum(
            value for key, value in source_stats.items()
            if key.startswith(("ai_deadline_", "ai_cap_", "ai_cache_budget_"))
            and key.endswith("_skipped_without_summary_event_count")
        )
        failed = int(source_stats.get("ai_failed_event_count", 0))
        if failed / count > 0.5:
            operational_result = (
                _impl_retention_policy._operational_source_result_for_event(
                    candidate_events[source_id],
                    source_results,
                )
                or result
            )
            operational_result.warning(
                candidate_events[source_id].source,
                "AIEnrichmentFailureWarning",
                f"AI enrichment failed for {failed}/{count} final target events",
                source_id=source_id,
            )
            if operational_result.status in {
                SourceStatus.HEALTHY,
                SourceStatus.HEALTHY_EMPTY,
            }:
                operational_result.status = SourceStatus.DEGRADED
        if budget_without_summary:
            operational_result = _impl_retention_policy._operational_source_result_for_event(
                candidate_events[source_id], source_results,
            ) or result
            operational_result.warning(
                candidate_events[source_id].source,
                "AIEnrichmentBudgetWarning",
                f"AI enrichment skipped {budget_without_summary}/"
                f"{count} final target events without a cached summary; those events "
                "publish with master data only",
                source_id=source_id,
            )
            if operational_result.status in {
                SourceStatus.HEALTHY, SourceStatus.HEALTHY_EMPTY,
            }:
                operational_result.status = SourceStatus.DEGRADED


class EnrichmentAlignmentError(ValueError):
    """The optional stage returned rows for a different input batch."""


def require_aligned_rows(inputs: Sequence[dict], outputs: Sequence[dict]) -> None:
    """Optional enrichment must return one corresponding row per input."""
    if len(inputs) != len(outputs):
        raise EnrichmentAlignmentError("enrichment changed row count")
    for original, output in zip(inputs, outputs, strict=True):
        if not isinstance(output, dict) or event_id(original) != event_id(output):
            raise EnrichmentAlignmentError("enrichment changed row identity or order")
        if any(original.get(field) != output.get(field) for field in ("title", "source_id", "start_date")):
            raise EnrichmentAlignmentError("enrichment changed occurrence ownership")


def enrich_publication(context: RunContext, batch: SourceBatch, selected: PublicationSelection,
                       previous_snapshot_warnings: list[dict[str, str]]) -> PublicationEnrichment:
    settings, logger, run_id = context.settings, context.logger, context.run_id
    deduped = list(selected.events)
    source_results, cache_warnings = batch.results, batch.cache_warnings
    generated_at = selected.generated_at
    reviewed_warnings = selected.reviewed_warnings
    publication_boundary_warnings = selected.boundary_warnings
    ai_started = time.monotonic()
    ai_stats_by_source: dict[str, dict[str, int]] = {}
    ai_validation_warnings: list[dict[str, str]] = []
    ai_enriched_candidates: list[CanonicalEvent] = []
    target_indexes = [
        index for index, event in enumerate(deduped)
        if ai_enrichment.is_target_event(event) and not event.ai_summary.strip()
    ]
    ai_candidates = [deduped[index] for index in target_indexes]
    if target_indexes:
        ai_inputs = [
            _publication_ai_input(deduped[index], source_results)
            for index in target_indexes
        ]
        ai_settings = ai_enrichment.settings_from_env()
        try:
            with performance.span("summaries.ai"):
                ai_outputs = ai_enrichment.enrich_events(
                    ai_inputs,
                    settings=ai_settings,
                    stats_by_source=ai_stats_by_source,
                )
            require_aligned_rows(ai_inputs, ai_outputs)
        except Exception as exc:
            if isinstance(exc, EnrichmentAlignmentError):
                ai_validation_warnings.append(diagnostic_warning(
                    "ai-enrichment", "AIEnrichmentValidationWarning", str(exc),
                ))
            for event in ai_candidates:
                source_stats = ai_stats_by_source.setdefault(event.source_id, {})
                source_stats["ai_batch_skipped_event_count"] = (
                    source_stats.get("ai_batch_skipped_event_count", 0) + 1
                )
                source_stats["ai_batch_skipped_without_summary_event_count"] = (
                    source_stats.get("ai_batch_skipped_without_summary_event_count", 0) + 1
                )
            candidates_by_source = {
                event.source_id: event for event in ai_candidates
            }
            for source_id, event in candidates_by_source.items():
                result = _impl_retention_policy._operational_source_result_for_event(event, source_results)
                if result is not None:
                    result.warning(
                        result.source,
                        "AIEnrichmentBatchWarning",
                        f"publication AI batch failed: {type(exc).__name__}",
                        source_id=source_id,
                    )
                    if result.status in {SourceStatus.HEALTHY, SourceStatus.HEALTHY_EMPTY}:
                        result.status = SourceStatus.DEGRADED
            log(
                logger, 40, f"publication AI batch failed: {type(exc).__name__}",
                run_id=run_id, source="ai-enrichment", error_type=type(exc).__name__,
            )
        else:
            for index, candidate, raw_event in zip(
                target_indexes, ai_candidates, ai_outputs, strict=True,
            ):
                try:
                    validated_output = validate_event(raw_event)
                except EventValidationError as exc:  # noqa: PERF203 - each AI result validates independently
                    event = deduped[index]
                    ai_validation_warnings.append(diagnostic_warning(
                        event.source,
                        "AIEnrichmentValidationWarning",
                        f"AI output was ignored for {event_id(event)}: {exc}",
                        source_id=event.source_id,
                    ))
                else:
                    deduped[index] = validated_output
                    if validated_output.ai_summary.strip():
                        ai_enriched_candidates.append(candidate)
    ai_processing_duration_ms = round((time.monotonic() - ai_started) * 1000)
    _record_publication_ai_metrics(
        ai_candidates, source_results, ai_stats_by_source, ai_processing_duration_ms,
        ai_enriched_candidates,
    )
    admission_outcomes: Counter[str] = Counter()
    audience_outcomes: Counter[str] = Counter()
    age_outcomes: Counter[str] = Counter()
    try:
        with performance.span("admission.jev"):
            admission_outcomes = _resolve_unknown_admission(deduped, source_results)
        if admission_outcomes:
            log(logger, 20, f"Jev admission: {dict(sorted(admission_outcomes.items()))}",
                run_id=run_id, source="ai-enrichment")
    except (sqlite3.Error, OSError) as exc:
        # Optional enrichment: resolved events are kept, the rest stay unknown.
        log(logger, 30, f"Jev admission skipped: {type(exc).__name__}",
            run_id=run_id, source="ai-enrichment", error_type=type(exc).__name__)
    try:
        with performance.span("audience.jev"):
            audience_outcomes = _resolve_audience(deduped, source_results)
        if audience_outcomes:
            log(logger, 20, f"Jev audience: {dict(sorted(audience_outcomes.items()))}",
                run_id=run_id, source="ai-enrichment")
    except (sqlite3.Error, OSError) as exc:
        # Optional enrichment: events without an answer simply carry no audience type.
        log(logger, 30, f"Jev audience skipped: {type(exc).__name__}",
            run_id=run_id, source="ai-enrichment", error_type=type(exc).__name__)
    try:
        # After audience: its children/family types feed the age prefilter.
        with performance.span("age.jev"):
            age_outcomes = _resolve_age_ranges(deduped, source_results)
        if age_outcomes:
            log(logger, 20, f"Jev age ranges: {dict(sorted(age_outcomes.items()))}",
                run_id=run_id, source="ai-enrichment")
    except (sqlite3.Error, OSError) as exc:
        # Optional enrichment: events without an answer simply carry no ages.
        log(logger, 30, f"Jev age ranges skipped: {type(exc).__name__}",
            run_id=run_id, source="ai-enrichment", error_type=type(exc).__name__)
    outage = jev_outage_warning(ai_enrichment.settings_from_env(), len(deduped),
                                (admission_outcomes, audience_outcomes, age_outcomes))
    if outage:
        log(logger, 40, outage["error"], run_id=run_id, source="ai-enrichment")
        ai_validation_warnings.append(outage)
    try:
        with performance.span("title_kind.ai"):
            title_kind_outcomes = _resolve_title_kinds(deduped, source_results)
        if title_kind_outcomes:
            log(logger, 20, f"Title kind: {dict(sorted(title_kind_outcomes.items()))}",
                run_id=run_id, source="ai-enrichment")
    except (sqlite3.Error, OSError) as exc:
        # Optional enrichment: titles keep the kind they had.
        log(logger, 30, f"Title kind skipped: {type(exc).__name__}",
            run_id=run_id, source="ai-enrichment", error_type=type(exc).__name__)
    try:
        with performance.span("geocoding.nominatim"):
            geocoding_outcomes = geocoding.geocode_missing(deduped, budget_seconds=geocoding.run_budget_seconds())
        if geocoding_outcomes:
            log(logger, 20, f"Geocoding: {dict(sorted(geocoding_outcomes.items()))}",
                run_id=run_id, source="geocoding")
    except (sqlite3.Error, OSError) as exc:
        # Optional enrichment: events keep their town-level location.
        log(logger, 30, f"Address geocoding skipped: {type(exc).__name__}",
            run_id=run_id, source="geocoding", error_type=type(exc).__name__)
    for result in source_results.values():
        result._ai_source_material.clear()
    loaded_series_ledger = series_entities.load_ledger(settings.series_ledger_json)
    import_warnings: tuple[dict[str, str], ...] = tuple(
        sanitized_warning(warning)
        for warning in (*previous_snapshot_warnings,
            *cache_warnings, *reviewed_warnings, *ai_validation_warnings,
            *publication_boundary_warnings,
        )
    )
    try:
        series_rows, series_metadata, series_ledger = series_entities.enrich_events(
            (event.to_dict() for event in deduped),
            loaded_series_ledger,
            today=context.window.start.date(),
            generated_at=generated_at,
            announced_events=(
                event
                for result in source_results.values()
                for event in result.announced_events
            ),
        )
        require_aligned_rows([event.to_dict() for event in deduped], series_rows)
    except Exception as exc:
        warning = diagnostic_warning(
            "series",
            type(exc).__name__,
            f"series enrichment failed: {exc}",
        )
        import_warnings = (*import_warnings, warning)
        log(
            logger, 40, warning["error"],
            run_id=run_id, source="series", error_type=type(exc).__name__,
        )
        series_rows = [event.to_dict() for event in deduped]
        series_metadata = []
        series_ledger = loaded_series_ledger
    deduped = [
        replace(
            event,
            series_id=row.get("series_id", ""),
            series_title=row.get("series_title", ""),
            run_id=row.get("run_id", ""),
        )
        for event, row in zip(deduped, series_rows, strict=True)
    ]
    boundary_warning_count = len(publication_boundary_warnings)
    deduped = _impl_retention_policy._enforce_restricted_publication_boundary(deduped,
        publication_boundary_warnings,
    )
    import_warnings = (
        *import_warnings,
        *(sanitized_warning(warning) for warning in publication_boundary_warnings[boundary_warning_count:]),
    )
    deduped = [
        replace(event, content_hash=content_hash(replace(event, content_hash="")))
        for event in deduped
    ]

    return PublicationEnrichment(deduped, series_metadata, series_ledger, import_warnings, ai_processing_duration_ms)
