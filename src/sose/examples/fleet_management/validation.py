"""Batch validator of a Fleet partition: referential and temporal consistency (#775).

A partition is one tenant of a store, plus optionally one telemetry batch delivered
for it (a generation window). ``validate_partition`` composes the existing checks
with the rules they leave out and returns a ``ValidationReport`` whose diagnostics
name the subject and the rule:

1. **Records** (``validation_rules.record_rules``): each record against its type's
   validator.
2. **References** (``validation_rules.reference_rules``): tenant, fleet, vehicle,
   driver, assignment, trip, transaction and work-order references resolve, inside
   the tenant (FLEET-R1).
3. **History** (``history_checks.check_history``, #769): assignment, trip, maintenance,
   transaction and causal rules (FLEET-T1, T2, T3, T4, R4, X1 to X4, CAUSE-1,
   CAUSE-2). CAUSE-1 is reported in the partition of the tenant that owns the event.
4. **Existence, maintenance, unresolved** (``validation_rules``): FLEET-T3 for
   assignments and transactions, MNT-WINDOW, and the ``unresolved`` associations.
5. **Telemetry** (``validation_telemetry``): the batch against the stored trips.

Precedence keeps one fault to one diagnostic: a record whose reference is broken is
reported by the reference rule only, since every later rule reads through that
reference; a transaction outside its vehicle's existence is not also reported as
unresolved; and when a record is malformed (step 1), steps 3 to 5 are not evaluated
(``complete`` is false), because they read typed values. Nothing is repaired,
dropped or written: the validator only reads the store and the batch.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Any

from sose.core.entity_reads import entity_reads_of

from .assignment import Interval
from .diagnostics import (
    EVENT,
    FLAGGED,
    UNRESOLVED,
    VIOLATION,
    Allowance,
    Diagnostic,
    Provenance,
    classify,
)
from .history_checks import check_history
from .maintenance import MAINTENANCE_TYPE, PART_DEMAND_TYPE, WORK_ORDER_TYPE
from .telemetry import TelemetryObservation
from .validation_rules import (
    RECORD_TYPES,
    existence_rules,
    maintenance_rules,
    record_rules,
    reference_rules,
    tenant_records,
    unresolved_rules,
)
from .validation_telemetry import telemetry_rules

__all__ = ["Allowance", "Diagnostic", "Snapshot", "ValidationReport", "partitions",
           "validate_partition", "validate_store"]


class Snapshot:
    """One read of a store: its entities and events, read once and served to every rule.

    The rules read the store many times (``check_history`` reads every event per
    vehicle); a snapshot makes that one read, and every rule of a partition sees the
    same consistent state. It offers only the reads the rules use.
    """

    def __init__(self, persistence: Any) -> None:
        persistence = entity_reads_of(persistence)
        self._entities = tuple(persistence.entities())
        self._events = tuple(persistence.events())
        self._index = {(entity.entity_type, entity.id): entity for entity in self._entities}

    @classmethod
    def of(cls, persistence: Any) -> Snapshot:
        return persistence if isinstance(persistence, Snapshot) else cls(persistence)

    def entities(self) -> tuple[Any, ...]:
        return self._entities

    def events(self) -> tuple[Any, ...]:
        return self._events

    def entity(self, entity_type: str, entity_id: str) -> Any:
        return self._index.get((entity_type, entity_id))


@dataclass(frozen=True, slots=True)
class ValidationReport:
    """The diagnostics of one partition, in deterministic order.

    ``complete`` is false when malformed records stopped the history, existence,
    maintenance and telemetry rules (module docstring, precedence).
    """

    tenant: str
    diagnostics: tuple[Diagnostic, ...]
    complete: bool = True

    def of(self, verdict: str) -> tuple[Diagnostic, ...]:
        return tuple(item for item in self.diagnostics if item.verdict == verdict)

    @property
    def violations(self) -> tuple[Diagnostic, ...]:
        return self.of(VIOLATION)

    @property
    def unresolved(self) -> tuple[Diagnostic, ...]:
        return self.of(UNRESOLVED)

    @property
    def flagged(self) -> tuple[Diagnostic, ...]:
        return self.of(FLAGGED)

    @property
    def ok(self) -> bool:
        """No violation: unresolved and flagged diagnostics are allowed."""
        return self.complete and not self.violations

    def rules(self, verdict: str = VIOLATION) -> frozenset[str]:
        return frozenset(item.rule for item in self.of(verdict))


def partitions(persistence: Any) -> tuple[str, ...]:
    """Every tenant of the store: recorded tenants and tenants named by records."""
    persistence = entity_reads_of(persistence)
    return tuple(sorted({entity.attributes["tenant_id"] for entity in persistence.entities()
                         if entity.entity_type in RECORD_TYPES
                         and isinstance(entity.attributes.get("tenant_id"), str)}))


def _mro_owners(persistence: Any) -> dict[str, str]:
    persistence = entity_reads_of(persistence)
    owners = {}
    for entity in persistence.entities():
        if entity.entity_type == MAINTENANCE_TYPE:
            for name in ("work_order_id", "part_demand_id"):
                if entity.attributes.get(name) is not None:
                    owners[entity.attributes[name]] = entity.attributes["tenant_id"]
    return owners


def _event_tenant(persistence: Any, event: Any, mro: dict[str, str]) -> str | None:
    persistence = entity_reads_of(persistence)
    if event.entity_type in {WORK_ORDER_TYPE, PART_DEMAND_TYPE}:
        return mro.get(event.entity_id)
    entity = persistence.entity(event.entity_type, event.entity_id)
    return None if entity is None else entity.attributes.get("tenant_id")


def _history(persistence: Any, tenant: str, records: Iterable[Any]) -> Iterator[Diagnostic]:
    """``check_history`` as diagnostics; CAUSE-1 only for the tenant's events."""
    types = {record.id: record.entity_type for record in records}
    events, mro = None, None
    for violation in check_history(persistence, tenant):
        if violation.subject in types:
            yield Diagnostic(violation.rule, types[violation.subject], violation.subject,
                             violation.detail)
            continue
        if violation.rule == "CAUSE-1":
            if events is None:
                events = {event.event_id: event for event in persistence.events()}
                mro = _mro_owners(persistence)
            if _event_tenant(persistence, events[violation.subject], mro) != tenant:
                continue
        yield Diagnostic(violation.rule, EVENT, violation.subject, violation.detail)


def _subjects(findings: Iterable[Diagnostic]) -> set[tuple[str, str]]:
    return {(item.subject_type, item.subject_id) for item in findings}


def validate_partition(persistence: Any, tenant: str, *,
                       telemetry: Iterable[TelemetryObservation] = (),
                       window: Interval | None = None, allowances: Iterable[Allowance] = (),
                       provenance: Provenance | None = None) -> ValidationReport:
    """Validate the records of ``tenant`` and one telemetry batch observed in ``window``.

    ``allowances`` and ``provenance`` classify intentional anomalies
    (``diagnostics.classify``); without them every broken rule is a violation.
    """
    records = tenant_records(persistence, tenant)
    malformed = list(record_rules(records))
    references = list(reference_rules(persistence, tenant, records))
    findings = [*malformed, *references]
    if not malformed:
        broken = _subjects(references)
        sound = [record for record in records if (record.entity_type, record.id) not in broken]
        findings += [item for item in _history(persistence, tenant, records)
                     if (item.subject_type, item.subject_id) not in broken]
        existence = list(existence_rules(persistence, sound))
        outside = _subjects(existence)
        findings += [*existence, *maintenance_rules(persistence, sound),
                     *unresolved_rules(persistence, [record for record in sound
                                                     if (record.entity_type, record.id)
                                                     not in outside]),
                     *telemetry_rules(persistence, tenant, telemetry, window)]
    return ValidationReport(tenant, classify(findings, allowances, provenance), not malformed)


def validate_store(persistence: Any, *, allowances: Iterable[Allowance] = (),
                   provenance: Provenance | None = None) -> tuple[ValidationReport, ...]:
    """One report per tenant partition of the store (``partitions``), without telemetry."""
    allowances, persistence = tuple(allowances), Snapshot.of(persistence)
    return tuple(validate_partition(persistence, tenant, allowances=allowances,
                                    provenance=provenance)
                 for tenant in partitions(persistence))
