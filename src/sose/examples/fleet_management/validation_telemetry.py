"""Telemetry rules of the Fleet validator (#775), over one delivered batch.

A batch is what one partition of the feed delivered (``generate_telemetry`` over a
window ``[start, end)``), in any order: delivery order is ingestion order and is never
read as event order. The rules:

- **FLEET-R1:** the record is of the partition's tenant, and so are its vehicle and
  trip.
- **REF-VEHICLE, REF-TRIP:** ``vehicle_id`` and ``trip_id`` name recorded entities.
- **TEL-CORRELATION:** the derived correlation of specification 6.4 holds: the trip is
  a trip of the vehicle, its interval ``[departed_at, arrived_at)`` contains
  ``observed_at`` (end exclusive) and ``assignment_id`` is the trip's assignment.
- **TEL-INGESTION:** ``ingested_at`` is not before ``observed_at``.
- **TEL-WINDOW:** ``observed_at`` lies in the batch's window ``[start, end)``.
- **FLEET-T5:** per vehicle and channel, first deliveries (``delivery == 0``) ordered
  by sample ordinal have strictly increasing ``observed_at``. A redelivery
  (``delivery > 0``) repeats an observation and is left out.

Each diagnostic carries the record's ``flags``, so an anomaly profile can declare
them (``diagnostics.Allowance``).
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from itertools import pairwise
from typing import Any

from .assignment import Interval
from .diagnostics import TELEMETRY, Diagnostic
from .telemetry import TelemetryObservation
from .trip import TRIP_TYPE, FleetTrip, as_trip

VEHICLE = "fleet_vehicle"


def _finding(rule: str, record: TelemetryObservation, detail: str) -> Diagnostic:
    if record.delivery:
        detail = f"delivery {record.delivery}: {detail}"
    return Diagnostic(rule, TELEMETRY, record.observation_id, detail, flags=record.flags)


class _Lookup:
    """Entities read once per identity: a batch names few vehicles and trips."""

    def __init__(self, persistence: Any) -> None:
        self.persistence, self.cache = persistence, {}

    def __call__(self, entity_type: str, entity_id: str) -> Any:
        key = (entity_type, entity_id)
        if key not in self.cache:
            self.cache[key] = self.persistence.entity(entity_type, entity_id)
        return self.cache[key]


def _owned(lookup: _Lookup, record: TelemetryObservation, entity_type: str, entity_id: str,
           rule: str) -> tuple[Any, Diagnostic | None]:
    entity = lookup(entity_type, entity_id)
    if entity is None:
        return None, _finding(rule, record, f"no {entity_type} {entity_id} is recorded")
    owner = entity.attributes.get("tenant_id")
    if owner != record.tenant_id:
        return None, _finding("FLEET-R1", record, f"{entity_type} {entity_id} belongs to "
                                                  f"tenant {owner}, not {record.tenant_id}")
    return entity, None


def _correlation(trip: FleetTrip, record: TelemetryObservation) -> str | None:
    if trip.vehicle_id != record.vehicle_id:
        return f"trip {trip.id} is a trip of vehicle {trip.vehicle_id}"
    if trip.assignment_id != record.assignment_id:
        return f"assignment {record.assignment_id} is not the assignment of trip {trip.id}"
    interval = trip.interval
    if interval is None or not interval.contains(record.observed_at):
        return (f"observed at {record.observed_at.isoformat()}, outside the interval of "
                f"trip {trip.id}")
    return None


def _record_rules(lookup: _Lookup, record: TelemetryObservation, window: Interval | None
                  ) -> Iterator[Diagnostic]:
    if window is not None and not window.contains(record.observed_at):
        yield _finding("TEL-WINDOW", record, f"observed at {record.observed_at.isoformat()}, "
                                             f"outside the batch window")
    if record.ingested_at < record.observed_at:
        yield _finding("TEL-INGESTION", record, "ingested before it was observed")
    _, broken = _owned(lookup, record, VEHICLE, record.vehicle_id, "REF-VEHICLE")
    if broken is not None:
        yield broken
        return
    trip, broken = _owned(lookup, record, TRIP_TYPE, record.trip_id, "REF-TRIP")
    if broken is not None:
        yield broken
        return
    detail = _correlation(as_trip(trip), record)
    if detail is not None:
        yield _finding("TEL-CORRELATION", record, detail)


def _order_rule(first: dict[tuple[str, str], list[TelemetryObservation]]
                ) -> Iterator[Diagnostic]:
    for records in first.values():
        ordered = sorted(records, key=lambda record: (record.ordinal, record.observed_at))
        for before, after in pairwise(ordered):
            if after.observed_at <= before.observed_at:
                yield _finding("FLEET-T5", after, f"ordinal {after.ordinal} observed at "
                                                  f"{after.observed_at.isoformat()}, not after "
                                                  f"ordinal {before.ordinal}")


def telemetry_rules(persistence: Any, tenant: str, batch: Iterable[TelemetryObservation],
                    window: Interval | None = None) -> Iterator[Diagnostic]:
    """Every finding of the module docstring's rules on ``batch``; reads, never writes."""
    lookup = _Lookup(persistence)
    first: dict[tuple[str, str], list[TelemetryObservation]] = {}
    for record in batch:
        if record.tenant_id != tenant:
            yield _finding("FLEET-R1", record, f"a record of tenant {record.tenant_id} in the "
                                               f"partition of tenant {tenant}")
            continue
        yield from _record_rules(lookup, record, window)
        if record.delivery == 0:
            first.setdefault((record.vehicle_id, record.channel), []).append(record)
    yield from _order_rule(first)
