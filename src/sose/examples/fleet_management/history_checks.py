"""Check a stored Fleet history against the hard invariants and causal rules (#769).

``check_history`` reads only what the store holds (records and events) and returns
every violation it finds; an empty result means the history keeps the rules below.
It is how the integrated scenarios show that their lifecycles agree with each other,
on every adapter, without trusting the code that wrote the history.

- **FLEET-T1, FLEET-X1, FLEET-X2:** every assignment that took effect has
  ``valid_from < valid_to``, and no two of one vehicle or one driver overlap.
- **FLEET-R4, FLEET-T2:** every trip that departed runs under an assignment of its
  vehicle and lies within the assignment's interval.
- **FLEET-T3:** every trip lies within its vehicle's existence (creation to
  retirement).
- **FLEET-X3, FLEET-X4:** no two trips of one vehicle overlap, and no trip overlaps a
  maintenance window of its vehicle.
- **FLEET-T4:** every fuel or toll record was reported at or after it occurred.
- **CAUSE-1:** an event whose cause is a stored event is recorded after it, and does
  not occur before it.
- **CAUSE-2:** every effect a reaction declared was recorded exactly once, at the
  reaction's instant and with its correlation, and every record it declared exists.

CAUSE-1 reads every event of the store; the other rules read one tenant. A trip whose
vehicle is not recorded is left to the reference rules of ``validation`` (#775): the
vehicle rules read through that reference and are not evaluated for it.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from itertools import combinations
from typing import Any

from sose.core.entity_reads import entity_reads_of

from .assignment import Interval, assignments
from .causality import (
    TRANSITION_EVENT,
    VEHICLE_TYPE,
    effects_of,
    last_transition,
    reactions,
    records_of,
)
from .maintenance import windows
from .transactions import TRANSACTION_TYPES, transactions
from .trip import trips


@dataclass(frozen=True, slots=True)
class Violation:
    """One broken rule: the rule's identifier, the record or event, and why."""

    rule: str
    subject: str
    detail: str


def check_history(persistence: Any, tenant: str) -> tuple[Violation, ...]:
    """Every violation of the rules in the module docstring; empty when none."""
    return (*_assignment_rules(persistence, tenant), *_trip_rules(persistence, tenant),
            *_transaction_rules(persistence, tenant), *_event_order(persistence),
            *_reaction_rules(persistence, tenant))


def _overlaps(items: Sequence[Any], key: str, rule: str) -> Iterable[Violation]:
    for first, second in combinations(items, 2):
        if getattr(first, key) == getattr(second, key) and first.interval.overlaps(second.interval):
            yield Violation(rule, second.id, f"overlaps {first.id} on {key} {getattr(first, key)}")


def _assignment_rules(persistence: Any, tenant: str) -> Iterable[Violation]:
    effective = [item for item in assignments(persistence, tenant)
                 if item.state in {"active", "ended"}]
    for item in effective:
        if item.valid_to is not None and not item.valid_from < item.valid_to:
            yield Violation("FLEET-T1", item.id, "valid_from is not before valid_to")
    yield from _overlaps(effective, "vehicle_id", "FLEET-X1")
    yield from _overlaps(effective, "driver_id", "FLEET-X2")


def within(inner: Interval, outer: Interval) -> bool:
    """Whether the half-open ``inner`` lies in the half-open ``outer``."""
    if inner.start < outer.start:
        return False
    return outer.end is None or (inner.end is not None and inner.end <= outer.end)


def _trip_rules(persistence: Any, tenant: str) -> Iterable[Violation]:
    by_id = {item.id: item for item in assignments(persistence, tenant)}
    departed = [item for item in trips(persistence, tenant) if item.interval is not None]
    for trip in departed:
        assignment = by_id.get(trip.assignment_id)
        if assignment is None or assignment.vehicle_id != trip.vehicle_id:
            yield Violation("FLEET-R4", trip.id, "not under an assignment of its vehicle")
        elif not within(trip.interval, assignment.interval):
            yield Violation("FLEET-T2", trip.id, f"outside assignment {assignment.id}")
        yield from _vehicle_rules(persistence, trip)
    yield from _overlaps(departed, "vehicle_id", "FLEET-X3")


def vehicle_life(persistence: Any, vehicle: Any) -> Interval:
    """The existence of ``vehicle``: its creation to its retirement (FLEET-T3)."""
    retired = last_transition(persistence, VEHICLE_TYPE, vehicle.id, to_state="retired")
    return Interval(vehicle.created_at, None if retired is None else retired.occurred_at)


def _vehicle_rules(persistence: Any, trip: Any) -> Iterable[Violation]:
    persistence = entity_reads_of(persistence)
    vehicle = persistence.entity(VEHICLE_TYPE, trip.vehicle_id)
    if vehicle is None:
        return
    if not within(trip.interval, vehicle_life(persistence, vehicle)):
        yield Violation("FLEET-T3", trip.id, f"outside the existence of vehicle {vehicle.id}")
    for window in windows(persistence, vehicle):
        if Interval(window.start, window.end).overlaps(trip.interval):
            yield Violation("FLEET-X4", trip.id, f"overlaps maintenance window {window.index}")


def _transaction_rules(persistence: Any, tenant: str) -> Iterable[Violation]:
    for entity_type in TRANSACTION_TYPES:
        for record in transactions(persistence, tenant, entity_type):
            if record.reported_at < record.occurred_at:
                yield Violation("FLEET-T4", record.id, "reported before it occurred")


def _event_order(persistence: Any) -> Iterable[Violation]:
    events = persistence.events()
    position = {event.event_id: index for index, event in enumerate(events)}
    for index, event in enumerate(events):
        cause = position.get(event.causation_id)
        if cause is None:
            continue
        if cause > index or events[cause].occurred_at > event.occurred_at:
            yield Violation("CAUSE-1", event.event_id,
                            f"recorded or occurring before its cause {event.causation_id}")


def _reaction_rules(persistence: Any, tenant: str) -> Iterable[Violation]:
    persistence = entity_reads_of(persistence)
    recorded = [event for event in persistence.events() if event.name == TRANSITION_EVENT]
    for reaction in reactions(persistence):
        owner = persistence.entity(reaction.entity_type, reaction.entity_id)
        if owner is not None and owner.attributes.get("tenant_id") == tenant:
            yield from _reaction_effects(reaction, recorded)
            yield from _reaction_records(persistence, reaction)


def _reaction_effects(reaction: Any, recorded: Sequence[Any]) -> Iterable[Violation]:
    for kind, entity, trigger in effects_of(reaction):
        found = [event for event in recorded
                 if (event.entity_type, event.entity_id, event.payload["trigger"])
                 == (kind, entity, trigger) and event.occurred_at == reaction.occurred_at
                 and event.correlation_id == reaction.correlation_id]
        if len(found) != 1:
            yield Violation("CAUSE-2", reaction.event_id,
                            f"effect {trigger} of {kind} {entity} recorded {len(found)} times")


def _reaction_records(persistence: Any, reaction: Any) -> Iterable[Violation]:
    persistence = entity_reads_of(persistence)
    for kind, entity in records_of(reaction):
        if persistence.entity(kind, entity) is None:
            yield Violation("CAUSE-2", reaction.event_id, f"record {kind} {entity} is missing")
