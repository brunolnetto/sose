"""Trip records, their validation and the derived trip intervals (#766).

A trip is one movement of one vehicle from a departure to an arrival, under one
assignment (specification, sections 3 and 4.6). It is a ``fleet_trip`` entity of
its own aggregate whose lifecycle is ``statecharts.TripChart``; this module holds
the typed entity, its validation and the read side. Changes go through
``trip_lifecycle``, never through this module.

The transitions write the trip's event times (``trip-lifecycle.md``, section 3):
``departed_at`` (``start``), ``arrived_at`` (``complete`` or ``abort``) and one
``[interrupted_at, resumed_at)`` pair per interruption. From them, and from
nothing else, derive:

- the trip interval ``[departed_at, arrived_at)``, open while the trip is open;
- the activity intervals: the trip interval minus its interruptions;
- the correlation of a vehicle's observation with a trip (specification 6.4): the
  observation falls into the trip whose interval contains its instant. Nothing is
  stored on the observation.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, fields
from datetime import datetime
from typing import Any, ClassVar

from sose.core.entity_reads import entity_reads_of
from sose.domain.entity import Entity

from . import identity
from .assignment import Interval, parse_instant
from .entities import _OWNED, Check, FleetEntity, FleetEntityError, _check_attributes, _identifier
from .statecharts import TRIP_OPEN_STATES, TRIP_STATES

TRIP_TYPE = "fleet_trip"
# States with a departure, and states with an arrival.
DEPARTED_STATES = frozenset(TRIP_STATES) - {"planned", "cancelled"}
ARRIVED_STATES = frozenset({"completed", "aborted"})


class FleetTripError(FleetEntityError):
    """A trip is invalid, breaks a precondition, or cannot change now."""


def _open_or_instant(value: object) -> bool:
    return value is None or parse_instant(value) is not None


def _interruptions(value: object) -> bool:
    return isinstance(value, list) and all(
        isinstance(pair, list | tuple) and len(pair) == 2 and parse_instant(pair[0]) is not None
        and _open_or_instant(pair[1]) for pair in value
    )


def _instant(value: str | None) -> datetime | None:
    return None if value is None else datetime.fromisoformat(value)


@dataclass(slots=True)
class FleetTrip(FleetEntity):
    """One trip of one vehicle under one assignment (specification 4.6).

    ``ordinal`` is the 0-based ordinal of the trip over its vehicle, the natural key.
    The driver is the assignment's: the trip does not store it.
    """

    entity_type: str = TRIP_TYPE
    SCHEMA: ClassVar[Mapping[str, Check]] = {
        **_OWNED, "vehicle_id": _identifier, "assignment_id": _identifier,
        "origin_label": _identifier, "destination_label": _identifier,
        "departed_at": _open_or_instant, "arrived_at": _open_or_instant,
        "interruptions": _interruptions,
    }

    @property
    def vehicle_id(self) -> str:
        return self.attributes["vehicle_id"]

    @property
    def assignment_id(self) -> str:
        return self.attributes["assignment_id"]

    @property
    def departed_at(self) -> datetime | None:
        return _instant(self.attributes["departed_at"])

    @property
    def arrived_at(self) -> datetime | None:
        return _instant(self.attributes["arrived_at"])

    @property
    def interval(self) -> Interval | None:
        """``[departed_at, arrived_at)``; ``None`` for a trip that never departed."""
        start = self.departed_at
        return None if start is None else Interval(start, self.arrived_at)

    @property
    def interruptions(self) -> tuple[Interval, ...]:
        """Each interruption ``[interrupted_at, resumed_at)``. One that was never
        resumed ends at the arrival (an aborted trip) or is open (an interrupted one)."""
        arrival = self.arrived_at
        return tuple(
            Interval(_instant(start), _instant(end) if end is not None else arrival)
            for start, end in self.attributes["interruptions"]
        )

    @property
    def activity_intervals(self) -> tuple[Interval, ...]:
        """The intervals in which the trip was moving: its interval minus its
        interruptions. Empty intervals (an instant) are left out."""
        interval = self.interval
        if interval is None:
            return ()
        moving, start = [], interval.start
        for pause in self.interruptions:
            moving.append(Interval(start, pause.start))
            start = pause.end
        if start is not None:
            moving.append(Interval(start, interval.end))
        return tuple(item for item in moving if item.end is None or item.start < item.end)

    def moving_at(self, at: datetime) -> bool:
        return any(item.contains(at) for item in self.activity_intervals)


def as_trip(entity: Entity) -> FleetTrip:
    """The typed trip of ``entity``, as stored by any persistence adapter."""
    if entity.entity_type != TRIP_TYPE:
        raise FleetTripError(f"{entity.entity_type!r} is not {TRIP_TYPE}")
    if type(entity) is FleetTrip:
        return entity
    return FleetTrip(**{field.name: getattr(entity, field.name) for field in fields(Entity)})


def validate_trip(entity: Entity) -> FleetTrip:
    """Check attributes, state, identity and the event times of one trip; return it typed."""
    typed = as_trip(entity)
    try:
        _check_attributes(typed)
    except FleetEntityError as exc:
        raise FleetTripError(str(exc)) from exc
    name = f"{TRIP_TYPE} {typed.id}"
    if typed.state not in TRIP_STATES:
        raise FleetTripError(f"{name}: {typed.state!r} is not a trip state")
    if typed.id != identity.trip_id(typed.vehicle_id, typed.ordinal):
        raise FleetTripError(f"{name}: id does not recompute from its vehicle and ordinal")
    if (typed.departed_at is not None) != (typed.state in DEPARTED_STATES):
        raise FleetTripError(f"{name}: departed_at is set exactly when the trip departed")
    if (typed.arrived_at is not None) != (typed.state in ARRIVED_STATES):
        raise FleetTripError(f"{name}: arrived_at is set exactly when the trip arrived")
    _check_event_times(typed, name)
    return typed


def _check_event_times(trip: FleetTrip, name: str) -> None:
    pairs = trip.attributes["interruptions"]
    if pairs and trip.departed_at is None:
        raise FleetTripError(f"{name}: a trip that never departed has no interruption")
    unresumed = [pair for pair in pairs if pair[1] is None]
    paused = trip.state in {"interrupted", "aborted"}
    if unresumed not in ([], pairs[-1:]) or bool(unresumed) != paused:
        raise FleetTripError(f"{name}: only the last interruption of an interrupted or "
                             f"aborted trip is not resumed")
    if not _in_order([trip.attributes["departed_at"], *(v for pair in pairs for v in pair),
                      trip.attributes["arrived_at"]]):
        raise FleetTripError(f"{name}: event times go backwards (FLEET-T2)")


def _in_order(values: list[str | None]) -> bool:
    known = [datetime.fromisoformat(value) for value in values if value is not None]
    return known == sorted(known)


# --- read side ----------------------------------------------------------------------


def trips(persistence: Any, tenant: str, *, vehicle_id: str | None = None,
          assignment_id: str | None = None) -> tuple[FleetTrip, ...]:
    """The current records of a tenant's trips, by ``(vehicle_id, ordinal)``."""
    persistence = entity_reads_of(persistence)
    found = (as_trip(entity) for entity in persistence.entities()
             if entity.entity_type == TRIP_TYPE and entity.attributes.get("tenant_id") == tenant)
    return tuple(sorted(
        (item for item in found if vehicle_id in (None, item.vehicle_id)
         and assignment_id in (None, item.assignment_id)),
        key=lambda item: (item.vehicle_id, item.ordinal),
    ))


def open_trips(persistence: Any, vehicle: Entity) -> tuple[FleetTrip, ...]:
    """The trips of ``vehicle`` in progress or interrupted (at most one, FLEET-X3)."""
    return tuple(item for item in trips(persistence, vehicle.attributes["tenant_id"],
                                        vehicle_id=vehicle.id)
                 if item.state in TRIP_OPEN_STATES)


def trip_at(persistence: Any, tenant: str, vehicle_id: str, at: datetime) -> FleetTrip | None:
    """The trip of ``vehicle_id`` whose interval contains ``at``, if any.

    The derived correlation of specification 6.4 for an observation (telemetry, a
    toll) of the vehicle at ``at``. An interrupted part of the trip still belongs to
    it; ``FleetTrip.moving_at`` tells whether the vehicle was moving then.
    """
    for item in trips(persistence, tenant, vehicle_id=vehicle_id):
        if item.interval is not None and item.interval.contains(at):
            return item
    return None
