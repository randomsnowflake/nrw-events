"""Owning implementation of deduplication; core is a compatibility facade."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import replace
from typing import Any

from . import common
from . import dedup_index as _impl_dedup_index
from . import dedup_merge as _impl_dedup_merge
from . import dedup_rules as _impl_dedup_rules
from . import duplicate_identity as _impl_duplicate_identity
from .models import CanonicalEvent, normalize_source_id
from .normalization import comparison_text


def _series_place_key(event: Any) -> str:
    venue_id = str(event.get("venue_id") or "").strip()
    if venue_id:
        return f"venue:{venue_id}"
    venue = comparison_text(str(event.get("venue") or ""))
    city = comparison_text(str(event.get("city") or ""))
    return f"label:{city}\n{venue}" if venue else ""


_TICKET_BUNDLE_TITLE = re.compile(
    r"\b(?:\d+|zwei|drei|vier|fuenf|funf) tages (?:karte|ticket|pass)\b"
    r"|\b(?:festival|kombi|wochenend) ?(?:pass|ticket|karte)\b"
)


def _suppress_covered_ticket_bundles(events: list[CanonicalEvent]) -> list[CanonicalEvent]:
    """Drop a multi-day pass whose nights the same source also lists one by one.

    A venue sells "4-Tages-Karte" next to every festival night. The pass is a
    ticket product, not another occurrence; it stays only when no single-day
    record of the same source and place falls inside its date range.
    """
    nights: defaultdict[tuple[str, str], list[str]] = defaultdict(list)
    bundles: list[CanonicalEvent] = []
    for event in events:
        start_date = str(event.get("start_date") or "")
        end_date = str(event.get("end_date") or start_date)
        if _TICKET_BUNDLE_TITLE.search(comparison_text(str(event.get("title") or ""))) and end_date > start_date:
            bundles.append(event)
        elif start_date and start_date == end_date and event.get("status") == "scheduled":
            nights[(normalize_source_id(event.get("source_id") or event.get("source")), _series_place_key(event))].append(start_date)
    covered = {
        id(bundle) for bundle in bundles
        if _series_place_key(bundle) and any(
            str(bundle.get("start_date")) <= night <= str(bundle.get("end_date"))
            for night in nights.get(
                (normalize_source_id(bundle.get("source_id") or bundle.get("source")), _series_place_key(bundle)), (),
            )
        )
    }
    return [event for event in events if id(event) not in covered] if covered else events


def suppress_redundant_series_umbrellas(
    events: list[CanonicalEvent],
) -> list[CanonicalEvent]:
    """Drop a covered lower-authority umbrella when first-party programme rows exist.

    This is deliberately narrower than duplicate matching: one generic calendar
    row can represent several concrete programme items, so it cannot be merged
    into an arbitrary child.  Only a single-day umbrella whose exact title is a
    higher-authority event's explicit ``series_title`` is removed.  Uncovered
    dates, different venues, peers, and multi-day fallbacks remain publishable.
    Covered multi-day ticket bundles are dropped first.
    """
    events = _suppress_covered_ticket_bundles(events)
    programme_rows = defaultdict(list)
    for event in events:
        series_title = comparison_text(str(event.get("series_title") or ""))
        title = comparison_text(str(event.get("title") or ""))
        place = _series_place_key(event)
        authority = _impl_dedup_rules.source_authority(str(event.get("source") or ""))
        if (
            series_title
            and title != series_title
            and place
            and event.get("status") == "scheduled"
            and authority == 3
        ):
            start_date = str(event.get("start_date") or "")
            end_date = str(event.get("end_date") or start_date)
            if start_date:
                programme_rows[(series_title, place)].append((
                    start_date,
                    end_date,
                    authority,
                ))

    result = []
    for event in events:
        title = comparison_text(str(event.get("title") or ""))
        start_date = str(event.get("start_date") or "")
        end_date = str(event.get("end_date") or start_date)
        place = _series_place_key(event)
        authority = _impl_dedup_rules.source_authority(str(event.get("source") or ""))
        covered = bool(
            title
            and place
            and start_date
            and start_date == end_date
            and any(
                programme_start <= start_date <= programme_end
                and programme_authority > authority
                for programme_start, programme_end, programme_authority
                in programme_rows.get((title, place), ())
            )
        )
        if not covered:
            result.append(event)
    return result


def _merge_close_start_copies(rows: list, events: list, merge: Any) -> list:
    """Fold two sources' listings of one occurrence whose clocks differ slightly.

    This needs the whole import, not a pair: a source listing the title twice
    that day proves separate shows. Three remaining rows are ambiguous too.
    shortcut: two single listings of real shows under an hour apart still merge;
    no feed shows that today, reconsider if one does.
    """
    starts: defaultdict[tuple, defaultdict[str, set]] = defaultdict(lambda: defaultdict(set))
    for event in events:
        key = _impl_duplicate_identity._close_start_key(event)
        if key:
            starts[key][str(event.get("source") or "")].add(_impl_duplicate_identity._explicit_start(event))
    groups: defaultdict[tuple, list[int]] = defaultdict(list)
    for index, row in enumerate(rows):
        key = _impl_duplicate_identity._close_start_key(row)
        if key:
            groups[key].append(index)
    dropped: set[int] = set()
    for key, indexes in groups.items():
        if len(indexes) != 2 or any(len(clocks) > 1 for clocks in starts[key].values()):
            continue
        left, right = indexes
        if _impl_duplicate_identity._close_start_copy_matches(rows[left], rows[right]):
            rows[left] = merge(rows[left], rows[right])
            dropped.add(right)
    return [row for index, row in enumerate(rows) if index not in dropped]


def deduplicate(
    events: list[CanonicalEvent],
    *,
    cancellations: list[dict] | None = None,
) -> list[CanonicalEvent]:
    """Collapse duplicates and apply authoritative cancellation tombstones."""
    link_identity_counts = _impl_dedup_index._link_identity_counts(events)

    def merge_preferred(current: CanonicalEvent, candidate: CanonicalEvent) -> CanonicalEvent:
        current_walk_priority = _impl_duplicate_identity._medical_history_walk_priority(current)
        candidate_walk_priority = _impl_duplicate_identity._medical_history_walk_priority(candidate)
        reviewed_owner_pair = (
            _impl_duplicate_identity._reviewed_occurrence_alias_matches(current, candidate)
            and {current.get("source"), candidate.get("source")}
            == {"Bonn district festivals", "Bonn.de Events"}
        )
        reviewed_family = _impl_duplicate_identity._reviewed_occurrence_alias_family(current)
        confirmed_source = _impl_dedup_rules._REVIEWED_SOURCE_CONFLICT_FAMILIES.get(reviewed_family, "")
        if current_walk_priority and candidate_walk_priority:
            winner, duplicate = (
                (candidate, current) if candidate_walk_priority > current_walk_priority else (current, candidate)
            )
        elif reviewed_owner_pair:
            winner, duplicate = (
                (current, candidate)
                if current.get("source") == "Bonn.de Events"
                else (candidate, current)
            )
        elif confirmed_source and _impl_duplicate_identity._reviewed_source_conflict_matches(
            current, candidate
        ):
            current_preferred = current.get("source_id") == confirmed_source
            if reviewed_family == "alfter-winterwerkstatt-tours-2026-27":
                current_tour_rank = (len(_impl_duplicate_identity._alfter_tour_days(current)), current_preferred)
                candidate_tour_rank = (
                    len(_impl_duplicate_identity._alfter_tour_days(candidate)),
                    candidate.get("source_id") == confirmed_source,
                )
                current_preferred = current_tour_rank >= candidate_tour_rank
            winner, duplicate = (current, candidate) if current_preferred else (candidate, current)
        elif current.get("source") != candidate.get("source") and (
            _impl_dedup_rules.source_authority(current.get("source", ""))
            == _impl_dedup_rules.source_authority(candidate.get("source", ""))
        ) and (
            _impl_duplicate_identity._single_day_inside_run(current, candidate)
            or _impl_duplicate_identity._single_day_inside_run(candidate, current)
        ):
            # Among equals the run survives: a score lead must not shrink three days to one.
            winner, duplicate = (
                (candidate, current)
                if _impl_duplicate_identity._single_day_inside_run(current, candidate)
                else (current, candidate)
            )
        else:
            current_rank = (
                # A performer's own calendar outranks every listing of its appearance.
                str(current.get("source_id") or "") in _impl_duplicate_identity._PERFORMER_SOURCE_TITLE_MARKERS,
                _impl_dedup_rules.source_authority(current.get("source", "")),
                str(current.get("source") or "").casefold() not in _impl_dedup_rules._TIE_LOSING_CALENDARS,
                current["score"],
                _impl_duplicate_identity._duration_days(current),
            )
            candidate_rank = (
                str(candidate.get("source_id") or "") in _impl_duplicate_identity._PERFORMER_SOURCE_TITLE_MARKERS,
                _impl_dedup_rules.source_authority(candidate.get("source", "")),
                str(candidate.get("source") or "").casefold() not in _impl_dedup_rules._TIE_LOSING_CALENDARS,
                candidate["score"],
                _impl_duplicate_identity._duration_days(candidate),
            )
            current_tiebreaker = (
                str(current.get("source_id") or ""),
                str(current.get("link") or ""),
            )
            candidate_tiebreaker = (
                str(candidate.get("source_id") or ""),
                str(candidate.get("link") or ""),
            )
            candidate_wins = candidate_rank > current_rank or (
                candidate_rank == current_rank and candidate_tiebreaker < current_tiebreaker
            )
            winner, duplicate = (
                (candidate, current)
                if candidate_wins else (current, candidate)
            )
        # The theatre confirms the start only. Do not import an unconfirmed end.
        protect_authoritative_schedule = (
            confirmed_source == "brotfabrik-bonn"
        ) or (
            reviewed_family == "alfter-winterwerkstatt-tours-2026-27"
            and bool(winner.get("daily_schedule"))
        ) or bool(current_walk_priority and candidate_walk_priority) or (
            _impl_duplicate_identity._secondary_calendar_schedule_matches(winner, duplicate)
        ) or (
            _impl_duplicate_identity._reviewed_telekom_market_occurrence_matches(winner, duplicate)
        ) or (
            # A daily calendar slot must not stamp its clock onto the whole run.
            _impl_duplicate_identity._single_day_inside_run(duplicate, winner)
            and (
                _impl_duplicate_identity._secondary_copy_matches(winner, duplicate)
                or (
                    winner.get("source") != duplicate.get("source")
                    and _impl_dedup_rules.source_authority(winner.get("source", ""))
                    == _impl_dedup_rules.source_authority(duplicate.get("source", ""))
                )
            )
        ) or (
            _impl_duplicate_identity._venue_qualified_aggregator_title_matches(winner, duplicate)
            and _impl_dedup_rules.source_authority(winner.get("source", ""))
            > _impl_dedup_rules.source_authority(duplicate.get("source", ""))
        )
        return _impl_dedup_merge._merge_duplicate_metadata(
            winner,
            duplicate,
            link_identity_counts=link_identity_counts,
            adopt_schedule=not protect_authoritative_schedule,
        )

    authoritative_cancellations = [
        event
        for event in (cancellations or [])
        if event.get("status") in {"cancelled", "postponed"}
        and _impl_dedup_rules.source_authority(event.get("source", "")) >= 2
    ]
    result: list = []
    blocking_frequencies = Counter(
        key
        for event in events
        if event.get("status") not in {"cancelled", "postponed"}
        for key in _impl_dedup_index._dedup_blocking_keys(event)
    )
    candidate_index: dict[tuple[str, ...], set[int]] = {}
    for ev in events:
        if ev.get("status") in {"cancelled", "postponed"}:
            continue
        match_index = next(
            (
                index for index in _impl_dedup_index._blocking_candidates(ev, candidate_index, blocking_frequencies)
                if _impl_duplicate_identity.events_are_duplicates(result[index], ev)
            ),
            None,
        )
        if match_index is None:
            result.append(ev)
            _impl_dedup_index._index_blocking_keys(ev, len(result) - 1, candidate_index)
            continue

        current = result[match_index]
        result[match_index] = merge_preferred(current, ev)
        _impl_dedup_index._index_blocking_keys(result[match_index], match_index, candidate_index)

    # Replace the scheduled record with its authoritative schedule change. By
    # keeping the scheduled record's identity fields, the public event ID stays
    # stable when an occurrence changes from scheduled to cancelled.
    for cancellation in authoritative_cancellations:
        match_index = next(
            (
                index for index, scheduled in enumerate(result)
                if _impl_dedup_rules.source_authority(cancellation.get("source", ""))
                >= _impl_dedup_rules.source_authority(scheduled.get("source", ""))
                and _impl_duplicate_identity.events_are_duplicates(cancellation, scheduled)
            ),
            None,
        )
        updates = {
            "status": cancellation.get("status", "cancelled"),
            "cancellation_source": cancellation.get("source", ""),
            "replacement_start_date": cancellation.get("replacement_start_date", ""),
            "score": 0.0,
        }
        if match_index is None:
            # A tombstone only means something for an occurrence a visitor could
            # still be looking at. ``cancelled_events`` is filled inside
            # ``make_event``, before the report window is applied, so a source
            # that keeps a months-old "verschoben" entry in its calendar would
            # otherwise publish that past date as a standalone event — listed
            # everywhere, with no detail page, because the site builds pages for
            # current events only.
            if not common.event_in_window(cancellation):
                continue
            if isinstance(cancellation, CanonicalEvent):
                result.append(replace(cancellation, **updates))
            else:
                result.append({**cancellation, **updates})
        elif isinstance(result[match_index], CanonicalEvent):
            result[match_index] = replace(result[match_index], **updates)
        else:
            result[match_index] = {**result[match_index], **updates}

    result = _merge_close_start_copies(result, events, merge_preferred)

    # Metadata enrichment can make a winner comparable to an earlier result
    # that neither of its inputs matched on its own. Collapse those transitive
    # pairs until the exported set is closed under ``events_are_duplicates``.
    transitive_index: dict[tuple[str, ...], set[int]] = {}
    if result:
        _impl_dedup_index._index_blocking_keys(result[0], 0, transitive_index)
    right_index = 1
    while right_index < len(result):
        left_index = next(
            (
                index for index in _impl_dedup_index._blocking_candidates(
                    result[right_index], transitive_index, blocking_frequencies,
                )
                if _impl_duplicate_identity.events_are_duplicates(result[index], result[right_index])
            ),
            None,
        )
        if left_index is None:
            _impl_dedup_index._index_blocking_keys(result[right_index], right_index, transitive_index)
            right_index += 1
            continue
        result[left_index] = merge_preferred(result[left_index], result[right_index])
        del result[right_index]
        # Enrichment may make the merged winner comparable to an earlier row.
        right_index = max(1, left_index)
        transitive_index = {}
        for index in range(right_index):
            _impl_dedup_index._index_blocking_keys(result[index], index, transitive_index)

    # A recurring series is not a duplicate: each date is a separately usable
    # occurrence. Cross-source authority is therefore resolved only inside the
    # same overlapping date interval by the loop above.
    classified: list[Any] = []
    for event in result:
        link = event.get("link", "")
        link_kind = ""
        if link:
            identity_count = link_identity_counts.get(_impl_duplicate_identity._normalized_link_key(link), 0)
            link_kind = (
                "overview"
                if identity_count >= _impl_dedup_rules._REUSED_OVERVIEW_LINK_THRESHOLD
                else "detail"
            )
        if isinstance(event, CanonicalEvent):
            classified.append(replace(event, link_kind=link_kind))
        else:
            classified.append({**event, "link_kind": link_kind})
    return classified
