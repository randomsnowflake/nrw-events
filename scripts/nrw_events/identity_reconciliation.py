"""Owning implementation of identity reconciliation; core is a compatibility facade."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import replace

from . import (
    performance,
    report,
)
from . import retention_policy as _impl_retention_policy
from .dates import parse_iso_date
from .dedup_rules import source_authority
from .duplicate_identity import events_are_duplicates
from .exhibition_runs import shares_timed_sessions
from .identity import event_id
from .models import CanonicalEvent, normalize_source_id
from .normalization import comparison_text, resolve_venue
from .reconciliation_rules import occurrence_clock
from .title_normalization import normalize_event_title, strip_status_markers
from .validation import EventValidationError, validate_event


def _title_key(event: CanonicalEvent | dict) -> str:
    """Compare titles as the current canonicalization would publish them.

    A published "ABGESAGT: Konzert" or "Konzert am 12.09.2026" is now emitted
    as "Konzert"; matching on the canonical form keeps its public URL.
    """
    title = normalize_event_title(
        str(event.get("title") or ""),
        start=parse_iso_date(str(event.get("start_date") or event.get("date") or "")),
        end=parse_iso_date(str(event.get("end_date") or "")),
        source=str(event.get("source") or ""),
        venue=str(event.get("venue") or ""),
        city=str(event.get("city") or ""),
    )
    return comparison_text(strip_status_markers(title, str(event.get("status") or "")))


def _detail_links(event: CanonicalEvent | dict) -> set[str]:
    links = {
        report._normalized_link_key(str(value))
        for value in (event.get("source_links") or [])
        if str(value or "").strip()
    }
    if event.get("link_kind") == "detail" and event.get("link"):
        links.add(report._normalized_link_key(str(event.get("link"))))
    return links


def _cross_run_match_score(current: CanonicalEvent | dict, prior: dict) -> int:
    """Score corroborating fields for a same-title/date cross-run match."""
    score = 0
    if _detail_links(current) & _detail_links(prior):
        score += 8
    if current.get("source_id") and current.get("source_id") == _impl_retention_policy._event_source_id(prior):
        score += 4
    current_time = occurrence_clock(current.get("time"), current.get("start_at"))
    prior_time = occurrence_clock(prior.get("time"), prior.get("start_at"))
    if current_time and prior_time and current_time != prior_time:
        return -1
    if current_time and prior_time and current_time == prior_time:
        score += 3
    if current.get("venue_id") and current.get("venue_id") == str(prior.get("venue_id") or ""):
        score += 3
    elif (
        current.get("venue")
        and prior.get("venue")
        and comparison_text(str(current.get("venue"))) == comparison_text(str(prior["venue"]))
    ):
        score += 2
    if (
        current.get("city")
        and prior.get("city")
        and comparison_text(str(current.get("city"))) == comparison_text(str(prior["city"]))
    ):
        score += 2
    return score


def _uniquely_disambiguates_occurrence(
    current: CanonicalEvent | dict,
    prior: dict,
    current_group: Sequence[CanonicalEvent | dict],
    prior_group: Sequence[dict],
) -> bool:
    """Require a pair-specific signal when title/date groups are ambiguous."""
    def start_time(event: CanonicalEvent | dict) -> str:
        return occurrence_clock(event.get("time"), event.get("start_at"))

    def normalized_link(event: CanonicalEvent | dict) -> str:
        return str(event.get("link") or "").rstrip("/")

    def normalized_venue(event: CanonicalEvent | dict) -> str:
        return str(event.get("venue_id") or "") or comparison_text(str(event.get("venue") or ""))

    for getter in (start_time, normalized_link, normalized_venue):
        value = getter(current)
        if not value or value != getter(prior):
            continue
        if (
            sum(getter(event) == value for event in current_group) == 1
            and sum(getter(event) == value for event in prior_group) == 1
        ):
            return True
    shared_source_links = _detail_links(current) & _detail_links(prior)
    return bool(shared_source_links and any(sum(link in _detail_links(event) for event in prior_group) == 1 for link in shared_source_links))


def _uniquely_matches_renamed_occurrence(
    current: CanonicalEvent | dict, prior: dict, link_counts: Counter[str] | None = None,
) -> bool:
    """Match an upstream retitle of a published record from the same source.

    Either the source keeps the occurrence's detail page (Bundeskunsthalle
    renamed "Wednesday Late Art – Nie Wieder!" under the same URL), or the
    title is a conservative expansion at the same venue. A link that other
    current or published records share is an overview page and identifies
    nothing.
    """
    same_source = normalize_source_id(current.get("source_id") or current.get("source")) == _impl_retention_policy._event_source_id(prior)
    shared_links = _detail_links(current) & _detail_links(prior)
    if same_source and shared_links and all((link_counts or Counter())[link] == 1 for link in shared_links):
        return True
    current_title = _title_key(current)
    prior_title = _title_key(prior)
    current_display_title = " ".join(str(current.get("title") or "").casefold().split())
    prior_display_title = " ".join(str(prior.get("title") or "").casefold().split())
    explicit_short_expansion = bool(
        len(prior_display_title.split()) == 1
        and re.match(
            rf"^{re.escape(prior_display_title)}\s*[-–—:]\s+\S",
            current_display_title,
        )
    )
    if (
        not explicit_short_expansion
        and (
            min(len(current_title.replace(" ", "")), len(prior_title.replace(" ", ""))) < 12
            or (current_title not in prior_title and prior_title not in current_title)
        )
    ):
        return False
    current_venue = comparison_text(str(current.get("venue") or ""))
    prior_venue = comparison_text(str(prior.get("venue") or ""))
    return bool(
        min(len(current_venue.replace(" ", "")), len(prior_venue.replace(" ", ""))) >= 8
        and (current_venue in prior_venue or prior_venue in current_venue)
        and same_source
    )


@performance.measured("identity.reconcile")
def _reconcile_published_ids(
    events: Sequence[CanonicalEvent | dict], previous: dict,
) -> list[CanonicalEvent | dict]:
    """Carry a published URL across safe metadata and source-winner changes.

    Identity fields can improve between healthy refreshes, so retained-source
    handling alone is insufficient. Candidate pairs must share title and start
    date, then at least one strong or two independent occurrence signals. A
    greedy one-to-one assignment avoids giving one historical URL to multiple
    same-day performances.
    """
    prior_groups: dict[tuple[str, str], list[dict]] = {}
    prior_date_source_groups: dict[tuple[str, str], list[dict]] = {}
    for prior in previous.get("events") or []:
        if not isinstance(prior, dict) or not str(prior.get("event_id") or "").strip():
            continue
        key = (_title_key(prior), str(prior.get("start_date") or prior.get("date") or ""))
        prior_groups.setdefault(key, []).append(prior)
        prior_date_source_groups.setdefault((key[1], _impl_retention_policy._event_source_id(prior)), []).append(prior)

    reconciled = list(events)
    current_groups: dict[tuple[str, str], list[CanonicalEvent | dict]] = {}
    for current in reconciled:
        key = (_title_key(current), str(current.get("start_date") or current.get("date") or ""))
        current_groups.setdefault(key, []).append(current)
    # Max of both snapshots: a link shared in either one is an overview page.
    link_counts = Counter(link for current in reconciled for link in _detail_links(current)) | Counter(
        link for prior in previous.get("events") or [] if isinstance(prior, dict) for link in _detail_links(prior)
    )
    candidate_pairs: list[tuple[int, int, dict]] = []
    fallback_pairs: list[tuple[int, int, dict]] = []
    for index, current in enumerate(reconciled):
        key = (_title_key(current), str(current.get("start_date") or current.get("date") or ""))
        current_group = current_groups[key]
        prior_group = prior_groups.get(key, [])
        for prior in prior_group:
            score = _cross_run_match_score(current, prior)
            unambiguous_group = len(current_group) == len(prior_group) == 1
            if score >= 4 and (
                unambiguous_group
                or _uniquely_disambiguates_occurrence(current, prior, current_group, prior_group)
            ):
                candidate_pairs.append((score, index, prior))
        if prior_group:
            continue
        date_source_key = (
            key[1],
            normalize_source_id(current.get("source_id") or current.get("source")),
        )
        for prior in prior_date_source_groups.get(date_source_key, []):
            score = _cross_run_match_score(current, prior)
            if score >= 4 and _uniquely_matches_renamed_occurrence(current, prior, link_counts):
                fallback_pairs.append((score, index, prior))

    fallback_current_counts = Counter(index for _score, index, _prior in fallback_pairs)
    fallback_prior_counts = Counter(id(prior) for _score, _index, prior in fallback_pairs)
    candidate_pairs.extend(
        pair for pair in fallback_pairs
        if fallback_current_counts[pair[1]] == 1 and fallback_prior_counts[id(pair[2])] == 1
    )

    used_current: set[int] = set()
    used_prior_ids: set[str] = set()
    candidates_by_current: dict[int, list[tuple[int, dict]]] = {}
    for score, index, prior in candidate_pairs:
        candidates_by_current.setdefault(index, []).append((score, prior))
    for index, candidates in sorted(candidates_by_current.items()):
        current = reconciled[index]
        natural_id = event_id(current)
        candidates.sort(
            key=lambda item: (item[0], str(item[1].get("event_id")) == natural_id),
            reverse=True,
        )
        _score, prior = candidates[0]
        prior_id = str(prior["event_id"])
        if index in used_current or prior_id in used_prior_ids:
            continue
        inherited_ids = list(dict.fromkeys([
            *(current.get("previous_event_ids") or []),
            *(
                str(candidate.get("event_id") or "").strip()
                for _candidate_score, candidate in candidates
                if str(candidate.get("event_id") or "").strip() != prior_id
            ),
            *(prior.get("previous_event_ids") or []),
        ]))
        updates = {
            "preserved_event_id": prior_id,
            "previous_event_ids": inherited_ids,
        }
        reconciled[index] = (
            {**current, **updates}
            if isinstance(current, dict)
            else replace(current, preserved_event_id=prior_id, previous_event_ids=inherited_ids)
        )
        used_current.add(index)
        used_prior_ids.add(prior_id)
    return _keep_published_aliases(
        _adopt_orphaned_ids(_cancel_published_runs(reconciled, previous), previous), previous,
    )


def _cancel_published_runs(
    events: list[CanonicalEvent | dict], previous: dict,
) -> list[CanonicalEvent | dict]:
    """Show a cancelled last date on the run page that absorbed its URL.

    A date folded into a published run ("25.10. bis 1.11.") starts on another
    day, so title/date matching misses its cancellation: the tombstone lands on
    the alias, which redirects to a run still advertising the date. Only a run
    whose single remaining date is the cancelled one qualifies; a date cancelled
    inside a longer run must not close the run.
    """
    runs_by_alias: dict[str, list[dict]] = {}
    for prior in previous.get("events") or []:
        if not isinstance(prior, dict) or not str(prior.get("event_id") or "").strip():
            continue
        if prior.get("status", "scheduled") == "scheduled":
            for alias in prior.get("previous_event_ids") or []:
                runs_by_alias.setdefault(alias, []).append(prior)
    occupied = {event_id(event) for event in events}
    resolved = list(events)
    for index, current in enumerate(events):
        if current.get("status") not in {"cancelled", "postponed"} or current.get("preserved_event_id"):
            continue
        runs = runs_by_alias.get(event_id(current), [])
        day = str(current.get("start_date") or "")
        if len(runs) != 1 or str(current.get("end_date") or day) != day:
            continue
        run = runs[0]
        if (
            run["event_id"] in occupied
            or str(run.get("end_date") or "") != day
            or [entry.get("date") for entry in run.get("daily_schedule") or []] != [day]
            or normalize_source_id(current.get("source_id") or current.get("source"))
            != _impl_retention_policy._event_source_id(run)
        ):
            continue
        inherited = list(dict.fromkeys([*(current.get("previous_event_ids") or []), *run["previous_event_ids"]]))
        occupied.add(run["event_id"])
        resolved[index] = (
            {**current, "preserved_event_id": run["event_id"], "previous_event_ids": inherited}
            if isinstance(current, dict)
            else replace(current, preserved_event_id=run["event_id"], previous_event_ids=inherited)
        )
    return resolved


def _alias_stem(event_identifier: str) -> str:
    return re.sub(r"-[0-9a-f]{10}$", "", event_identifier)


def _venue_key(event: CanonicalEvent | dict) -> str:
    return str(event.get("venue_id") or "").strip() or comparison_text(str(event.get("venue") or ""))


def _with_aliases(event: CanonicalEvent | dict, aliases: list[str]) -> CanonicalEvent | dict:
    if aliases == list(event.get("previous_event_ids") or []):
        return event
    if isinstance(event, dict):
        return {**event, "previous_event_ids": aliases}
    return replace(event, previous_event_ids=aliases)


def _keep_published_aliases(
    events: list[CanonicalEvent | dict], previous: dict,
) -> list[CanonicalEvent | dict]:
    """Keep an event's redirects from the last snapshot.

    Sources only name an alias in the run that creates it. Without this the 301
    disappears one import later and the old URL returns as a second page.
    """
    prior_aliases = {
        str(prior.get("event_id") or "").strip(): prior.get("previous_event_ids") or []
        for prior in previous.get("events") or []
        if isinstance(prior, dict)
    }
    current_ids = {event_id(event) for event in events}
    # A wrong merge once left another show's day URL on a record of this venue.
    # The URL belongs to that show, and a run is the page that outlives the day.
    shows: dict[tuple[str, str], list[int]] = {}
    for index, event in enumerate(events):
        if event.get("category_key") == "exhibition":
            shows.setdefault((_venue_key(event), _alias_stem(event_id(event))), []).append(index)
    fresh_owner = {
        alias: event_id(event)
        for event in events
        for alias in event.get("previous_event_ids") or []
        if alias not in prior_aliases.get(event_id(event), [])
    }
    kept = list(events)
    moved: dict[int, list[str]] = {}
    for index, current in enumerate(events):
        own_id = event_id(current)
        aliases = []
        for alias in dict.fromkeys([
            *(current.get("previous_event_ids") or []),
            *(alias for alias in prior_aliases.get(own_id, []) if alias not in current_ids),
        ]):
            if fresh_owner.get(alias, own_id) != own_id:
                continue
            owners = shows.get((_venue_key(current), _alias_stem(alias)), [])
            if not owners or _alias_stem(alias) == _alias_stem(own_id):
                aliases.append(alias)
                continue
            runs = [
                owner for owner in owners
                if str(events[owner].get("end_date") or "") > str(events[owner].get("start_date") or "")
            ]
            if len(runs) == 1:
                moved.setdefault(runs[0], []).append(alias)
        kept[index] = _with_aliases(current, aliases)
    for index, aliases in moved.items():
        kept[index] = _with_aliases(
            kept[index], list(dict.fromkeys([*(kept[index].get("previous_event_ids") or []), *aliases])),
        )
    return kept


def _adopt_orphaned_ids(
    events: list[CanonicalEvent | dict], previous: dict,
) -> list[CanonicalEvent | dict]:
    """Point a published URL whose record was merged away at its successor.

    Deduplication can fold one source's published record into another
    source's winner ("Rachel Joyce liest aus »Sommerhaus«" into "Rachel Joyce
    »Sommerhaus«"). The winner keeps its own id; the folded id becomes a
    ``previous_event_ids`` alias, which the website serves as a 301. A unique
    same-day match or a higher-ranked run covering the copy's timed sessions
    qualifies. A record that disappeared keeps the website's archive handling.
    """
    referenced = {
        identifier
        for event in events
        for identifier in (event_id(event), *(event.get("previous_event_ids") or []))
    }
    by_date: dict[str, list[int]] = {}
    runs_by_title: dict[str, list[tuple[int, CanonicalEvent]]] = {}
    for index, event in enumerate(events):
        by_date.setdefault(str(event.get("start_date") or event.get("date") or ""), []).append(index)
        if isinstance(event, CanonicalEvent) and event.daily_schedule and event.status == "scheduled":
            runs_by_title.setdefault(comparison_text(event.title), []).append((index, event))
    aliases: dict[int, list[str]] = {}
    for prior in previous.get("events") or []:
        prior_id = str(prior.get("event_id") or "").strip() if isinstance(prior, dict) else ""
        if not prior_id or prior_id in referenced or prior.get("status", "scheduled") != "scheduled":
            continue
        # Old snapshots predate newly reviewed venue aliases; compare with today's registry.
        venue = resolve_venue(
            ", ".join(str(prior.get(field) or "") for field in ("venue", "venue_address") if prior.get(field)),
            str(prior.get("city") or ""), explicit_id=str(prior.get("venue_id") or ""),
            title=str(prior.get("title") or ""),
        )
        normalized_prior = {**prior, "venue": venue.venue, "venue_id": venue.venue_id}
        successors = [
            index for index in by_date.get(str(prior.get("start_date") or prior.get("date") or ""), [])
            if events_are_duplicates(normalized_prior, events[index])
        ]
        if not successors and prior.get("daily_schedule"):
            runs = runs_by_title.get(comparison_text(str(prior.get("title") or "")), [])
            if runs:
                try:
                    copy = validate_event(normalized_prior)
                except EventValidationError:
                    continue
                successors = [
                    index for index, run in runs
                    if source_authority(run.source) > source_authority(copy.source)
                    and shares_timed_sessions(run, copy)
                ]
        if len(successors) == 1:
            aliases.setdefault(successors[0], []).extend([prior_id, *(prior.get("previous_event_ids") or [])])
    if not aliases:
        return events
    adopted = list(events)
    for index, identifiers in aliases.items():
        current = adopted[index]
        inherited = list(dict.fromkeys([*(current.get("previous_event_ids") or []), *identifiers]))
        adopted[index] = (
            {**current, "previous_event_ids": inherited}
            if isinstance(current, dict)
            else replace(current, previous_event_ids=inherited)
        )
    return adopted
