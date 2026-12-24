"""Plan, start, advance and cancel trips through the ``Engine`` (#766).

Every state change is a real ``TripChart`` or ``VehicleChart`` transition run by
``Engine.dispatch(command, once=True)`` and recorded as an
``entity.state_transition`` event; nothing here assigns ``entity.state``. Planning
saves a new record in the chart's initial state, as assignments are recorded.

A trip and its vehicle are separate aggregates, so a step that moves the vehicle is
two transactions. The trip goes first, because it is the cause: the vehicle
``depart`` follows the trip ``start``, and the vehicle ``arrive`` follows the trip's
``complete`` or ``abort``. The preconditions of the vehicle step are checked before
the trip step, and calling a step again completes an interrupted one.

The two stochastic branches (``TRIP_PROGRESS``, ``TRIP_INTERRUPTION``) are chosen by
``Engine.choose_transition`` (the #761 contract) with the scope
``("fleet.trip", point, version)`` and executed as an at-most-once command keyed by
the trip and the version it was decided at. Every command of a trip carries the trip
id as its correlation id, so every event a trip causes is correlated to it.
"""

from __future__ import annotations

from typing import Any

from sose.core.entity_reads import entity_reads_of
from sose.domain.entity import Entity
from sose.probability.model import TransitionDecision

from . import identity
from .assignment import ASSIGNMENT_TYPE, as_assignment, assignment_open
from .lifecycle import lifecycle_kwargs
from .statecharts import TRIP_INTERRUPTION, TRIP_OPEN_STATES, TRIP_PROGRESS
from .trip import ARRIVED_STATES, TRIP_TYPE, FleetTrip, FleetTripError, as_trip, validate_trip

TRIP_SCOPE = "fleet.trip"
# The decision point of each state in which a trip moves on by a sampled branch.
DECISION_POINTS = {"in_progress": TRIP_PROGRESS, "interrupted": TRIP_INTERRUPTION}
_CONFIGURED = ("vehicle_id", "assignment_id", "origin_label", "destination_label")


def plan_trip(engine: Any, assignment: Entity, *, ordinal: int, origin: str,
              destination: str) -> FleetTrip:
    """Record a ``planned`` trip under ``assignment``, at the engine's logical ``now``.

    The trip's vehicle is the assignment's (FLEET-R4) and so is its tenant (FLEET-R1).
    Idempotent: the identity is the vehicle and ``ordinal``, so planning the same trip
    again returns the stored one; reusing the ordinal for another trip is refused, and
    so is an assignment that ended or was cancelled.
    """
    current = _assignment(engine.persistence, assignment.id)
    now = engine.context.clock.now
    attributes: dict[str, object] = {
        "tenant_id": current.tenant_id, "ordinal": ordinal, "vehicle_id": current.vehicle_id,
        "assignment_id": current.id, "origin_label": origin, "destination_label": destination,
        "departed_at": None, "arrived_at": None, "interruptions": [],
    }
    candidate = FleetTrip(id=identity.trip_id(current.vehicle_id, ordinal), state="planned",
                          attributes=attributes, created_at=now, updated_at=now)
    stored = engine.persistence.entity(TRIP_TYPE, candidate.id)
    if stored is not None:
        return _replayed(as_trip(stored), candidate)
    if current.state not in {"scheduled", "active"}:
        raise FleetTripError(f"assignment {current.id} is {current.state}: no trip under it")
    validate_trip(candidate)
    with engine.persistence.transaction() as uow:
        uow.save_entity(candidate)
    return candidate


def start_trip(engine: Any, trip: Entity, *, caused_by: Any = None) -> FleetTrip:
    """Start a ``planned`` trip at the engine's ``now``; the vehicle departs.

    Preconditions, checked before anything is written: the trip's assignment is
    active (so ``now`` is inside its interval, FLEET-T2) and the vehicle is
    ``assigned``: not on another trip (FLEET-X3), not out of service (FLEET-X4), not
    retired (FLEET-T3). Replaying a start, also after the trip ended, does nothing.
    """
    current = _load(engine, trip)
    if current.state == "cancelled":
        raise FleetTripError(f"trip {current.id} was cancelled")
    if current.state == "planned":
        _check_startable(engine.persistence, current)
        _trip_step(engine, current, "start", key="start", caused_by=caused_by,
                   assignment_active=True)
        current = _load(engine, current)
    _depart_vehicle(engine, current)
    return current


def choose_trip_outcome(engine: Any, trip: Entity) -> TransitionDecision:
    """Sample the next branch of an open trip without executing it."""
    current = _load(engine, trip)
    point = DECISION_POINTS.get(current.state)
    if point is None:
        raise FleetTripError(f"trip {current.id} is {current.state}, not in progress")
    return engine.choose_transition(current, event_kwargs=_at(engine),
                                    scope=(TRIP_SCOPE, point.name, current.version))


def advance_trip(engine: Any, trip: Entity, *, caused_by: Any = None) -> FleetTrip:
    """Take the sampled branch of ``trip`` as read at its version, then reconcile the
    vehicle: an arrived trip releases it from ``in_operation``.

    ``in_progress`` either completes or is interrupted; ``interrupted`` either resumes
    or is aborted. A trip already past the version it was read at has taken this
    branch: the call only completes the vehicle step, so a replay adds nothing.
    """
    current = _load(engine, trip)
    if current.version == trip.version:
        decision = choose_trip_outcome(engine, current)
        _depart_vehicle(engine, current)  # completes a start interrupted before the vehicle
        _trip_step(engine, current, decision.event, key=("decision", current.version),
                   caused_by=caused_by)
        current = _load(engine, current)
    _arrive_vehicle(engine, current)
    return current


def cancel_trip(engine: Any, trip: Entity, *, caused_by: Any = None) -> FleetTrip:
    """Withdraw a ``planned`` trip. A started trip cannot be cancelled: the chart
    refuses it, and a trip that departed ends by arriving or by an abort."""
    current = _load(engine, trip)
    _trip_step(engine, current, "cancel", key="cancel", caused_by=caused_by)
    return _load(engine, current)


# --- steps ---------------------------------------------------------------------------


def _at(engine: Any) -> dict[str, str]:
    return {"at": engine.context.clock.now.isoformat()}


def _trip_step(engine: Any, trip: FleetTrip, event: str, *, key: object, caused_by: Any,
               **payload: object) -> None:
    command = engine.context.commands.create(
        event, target=trip, caused_by=caused_by, correlation_id=trip.id,
        payload={**_at(engine), **payload}, key=(TRIP_SCOPE, trip.id, key),
    )
    engine.dispatch(command, once=True)


def _vehicle_step(engine: Any, trip: FleetTrip, vehicle: Entity, event: str) -> None:
    command = engine.context.commands.create(
        event, target=vehicle, correlation_id=trip.id,
        payload=lifecycle_kwargs(assignment_open=assignment_open(engine.persistence, vehicle),
                                 trip_in_progress=event == "depart"),
        key=(TRIP_SCOPE, trip.id, "vehicle", event),
    )
    engine.dispatch(command, once=True)


def _depart_vehicle(engine: Any, trip: FleetTrip) -> None:
    vehicle = _vehicle(engine.persistence, trip)
    if trip.state in TRIP_OPEN_STATES and vehicle.state == "assigned":
        _vehicle_step(engine, trip, vehicle, "depart")


def _arrive_vehicle(engine: Any, trip: FleetTrip) -> None:
    vehicle = _vehicle(engine.persistence, trip)
    if trip.state in ARRIVED_STATES and vehicle.state == "in_operation":
        _vehicle_step(engine, trip, vehicle, "arrive")


# --- checks --------------------------------------------------------------------------


def _check_startable(persistence: Any, trip: FleetTrip) -> None:
    current = _assignment(persistence, trip.assignment_id)
    if current.state != "active":
        raise FleetTripError(f"assignment {current.id} is {current.state}, not active (FLEET-T2)")
    vehicle = _vehicle(persistence, trip)
    if vehicle.state != "assigned":
        raise FleetTripError(f"vehicle {vehicle.id} is {vehicle.state}, not assigned "
                             f"(FLEET-X3, FLEET-X4)")


def _replayed(stored: FleetTrip, candidate: FleetTrip) -> FleetTrip:
    if any(stored.attributes[name] != candidate.attributes[name] for name in _CONFIGURED):
        raise FleetTripError(f"ordinal {candidate.ordinal} of vehicle {candidate.vehicle_id} "
                             f"is another trip")
    return stored


def _assignment(persistence: Any, assignment_id: str) -> Any:
    persistence = entity_reads_of(persistence)
    stored = persistence.entity(ASSIGNMENT_TYPE, assignment_id)
    if stored is None:
        raise FleetTripError(f"assignment {assignment_id} is not recorded")
    return as_assignment(stored)


def _load(engine: Any, trip: Entity) -> FleetTrip:
    stored = engine.persistence.entity(TRIP_TYPE, trip.id)
    if stored is None:
        raise FleetTripError(f"trip {trip.id} is not recorded")
    return as_trip(stored)


def _vehicle(persistence: Any, trip: FleetTrip) -> Entity:
    persistence = entity_reads_of(persistence)
    return persistence.entity("fleet_vehicle", trip.vehicle_id)
