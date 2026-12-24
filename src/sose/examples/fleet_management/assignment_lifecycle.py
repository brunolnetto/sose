"""Create, activate, end, cancel and transfer assignments through the ``Engine`` (#764).

Every state change is a real ``AssignmentChart`` or ``VehicleChart`` transition run
by ``Engine.dispatch(command, once=True)`` and recorded as an
``entity.state_transition`` event; nothing here assigns ``entity.state``. Creation
saves a new record in the chart's initial state, as the population saves vehicles.

An assignment and its vehicle are separate aggregates, so one step is two
transactions (specification, section 4). Their order is chosen so that a retry
completes an interrupted step and a replay changes nothing:

- **activate:** vehicle ``assign`` (the chart refuses a vehicle that is not
  ``available``, VEH-4), then assignment ``activate``;
- **end:** assignment ``end`` (which sets ``valid_to`` once), then vehicle
  ``release`` when the vehicle is ``assigned`` and keeps no active assignment.

Each command id is keyed by the assignment and the step, never by an entity
version, so each step commits at most once (``engine.command_consumed``, #811).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sose.core.entity_reads import entity_reads_of
from sose.domain.entity import Entity

from . import identity
from .assignment import (
    ASSIGNMENT_TYPE,
    FleetAssignment,
    FleetAssignmentError,
    as_assignment,
    assignment_open,
    conflicts,
    validate_assignment,
)
from .factories import tenant_entity
from .lifecycle import FleetLifecycleError, dispatch_event, dispatch_triage, lifecycle_kwargs

ASSIGNMENT_SCOPE = "fleet.assignment"
# Vehicle events only the assignment lifecycle may dispatch.
ASSIGNMENT_VEHICLE_EVENTS = frozenset({"assign", "release"})


def create_assignment(engine: Any, *, tenant: str, ordinal: int, vehicle_id: str,
                      driver_id: str, valid_from: datetime,
                      transferred_from: str | None = None) -> FleetAssignment:
    """Record a ``scheduled`` assignment, recorded at the engine's logical ``now``.

    Idempotent: the identity is the tenant and ``ordinal``, so recording the same
    assignment again returns the stored one; reusing the ordinal for a different
    assignment is refused. Refused, before anything is written: a vehicle or driver
    of another tenant (FLEET-R1, FLEET-R3), a retired vehicle or a start before the
    vehicle or driver exists (FLEET-T3), an overlap with a standing assignment of the
    same vehicle (FLEET-X1) or driver (FLEET-X2), and a bad transfer predecessor.
    """
    persistence = engine.persistence
    candidate = _candidate(engine, tenant, ordinal, vehicle_id, driver_id, valid_from,
                           transferred_from)
    stored = persistence.entity(ASSIGNMENT_TYPE, candidate.id)
    if stored is not None:
        return _replayed(as_assignment(stored), candidate)
    validate_assignment(candidate)
    _check_parties(persistence, candidate)
    _check_predecessor(persistence, candidate)
    clashes = conflicts(persistence, candidate)
    if clashes:
        raise FleetAssignmentError(
            f"assignment {candidate.id} overlaps {[item.id for item in clashes]}")
    with persistence.transaction() as uow:
        uow.save_entity(candidate)
    return candidate


def activate_assignment(engine: Any, assignment: Entity, *, caused_by: Any = None
                        ) -> FleetAssignment:
    """Put a ``scheduled`` assignment in force and assign its vehicle.

    Legal once the engine's ``now`` has reached ``valid_from``. A handover (a transfer
    that keeps the vehicle) leaves the vehicle as it is: it never stopped being
    assigned. Replaying an activation, also after the end, does nothing.
    """
    current = _load(engine, assignment)
    if current.state in {"active", "ended"}:  # already took effect: a replay
        return current
    if current.state != "scheduled":
        raise FleetAssignmentError(f"assignment {current.id} is {current.state}, not scheduled")
    if engine.context.clock.now < current.valid_from:
        raise FleetAssignmentError(f"assignment {current.id} starts at {current.valid_from}")
    if not _is_handover(engine.persistence, current):
        _vehicle_step(engine, current, "assign", assignment_open=True, caused_by=caused_by)
    _assignment_step(engine, current, "activate", caused_by=caused_by)
    return _load(engine, current)


def end_assignment(engine: Any, assignment: Entity, valid_to: datetime, *,
                   caused_by: Any = None, handover: bool = False) -> FleetAssignment:
    """End an ``active`` assignment at effective instant ``valid_to``.

    ``valid_to`` is after ``valid_from`` (FLEET-T1, the chart's guard) and not after
    the engine's ``now``: an end is recorded when it happens or later. A vehicle on a
    trip cannot lose its assignment (FLEET-T2). Then the vehicle is released, unless
    it is out of service (its next event carries ``assignment_open=false``) or
    ``handover`` keeps it assigned. Replaying the same end only completes the release.
    """
    current = _load(engine, assignment)
    instant = valid_to.isoformat()
    if current.state == "ended":
        if current.attributes["valid_to"] != instant:
            raise FleetAssignmentError(f"assignment {current.id} already ended at "
                                       f"{current.attributes['valid_to']}")
    else:
        _check_endable(engine, current, valid_to)
        _assignment_step(engine, current, "end", caused_by=caused_by, valid_to=instant)
    if not handover:
        _release_vehicle(engine, current, caused_by)
    return _load(engine, current)


def cancel_assignment(engine: Any, assignment: Entity, *, caused_by: Any = None
                      ) -> FleetAssignment:
    """Cancel a ``scheduled`` assignment. An active one is ended instead: the chart
    refuses ``cancel`` there, so a period in force is never erased."""
    current = _load(engine, assignment)
    _assignment_step(engine, current, "cancel", caused_by=caused_by)
    return _load(engine, current)


def transfer_assignment(engine: Any, assignment: Entity, *, at: datetime, ordinal: int,
                        vehicle_id: str | None = None, driver_id: str | None = None,
                        caused_by: Any = None) -> FleetAssignment:
    """Hand an active assignment over at instant ``at`` to another vehicle or driver.

    The predecessor ends at ``at`` and keeps every earlier record; the successor is a
    new assignment ``[at, null)`` of the same tenant (the owner never changes, FLEET-R1)
    with ``transferred_from`` naming the predecessor. Retrying with the same
    arguments completes an interrupted transfer.
    """
    current = _load(engine, assignment)
    target_vehicle = vehicle_id or current.vehicle_id
    target_driver = driver_id or current.driver_id
    if (target_vehicle, target_driver) == (current.vehicle_id, current.driver_id):
        raise FleetAssignmentError("a transfer changes the vehicle or the driver")
    handover = target_vehicle == current.vehicle_id
    if not handover and current.state != "ended":
        _require_available(engine.persistence, current.tenant_id, target_vehicle)
    end_assignment(engine, current, at, caused_by=caused_by, handover=handover)
    successor = create_assignment(
        engine, tenant=current.tenant_id, ordinal=ordinal, vehicle_id=target_vehicle,
        driver_id=target_driver, valid_from=at, transferred_from=current.id,
    )
    return activate_assignment(engine, successor, caused_by=caused_by)


def dispatch_vehicle_event(engine: Any, vehicle: Entity, event: str, *,
                           trip_in_progress: bool = False, caused_by: Any = None) -> None:
    """Dispatch a vehicle event with ``assignment_open`` read from the assignments.

    ``assign`` and ``release`` are refused: only the assignment lifecycle sends them.
    """
    if event in ASSIGNMENT_VEHICLE_EVENTS:
        raise FleetLifecycleError(f"{event!r} is dispatched by the assignment lifecycle")
    dispatch_event(engine, vehicle, event, caused_by=caused_by,
                   assignment_open=assignment_open(engine.persistence, vehicle),
                   trip_in_progress=trip_in_progress)


def dispatch_vehicle_triage(engine: Any, vehicle: Entity, *, visit: int = 0,
                            caused_by: Any = None) -> Any:
    """Run a vehicle's fault triage with ``assignment_open`` read from the assignments."""
    return dispatch_triage(engine, vehicle, visit=visit, caused_by=caused_by,
                           assignment_open=assignment_open(engine.persistence, vehicle))


# --- steps ---------------------------------------------------------------------------


def _assignment_step(engine: Any, assignment: FleetAssignment, event: str, *,
                     caused_by: Any, **payload: object) -> None:
    command = engine.context.commands.create(
        event, target=assignment, caused_by=caused_by, payload=payload,
        key=(ASSIGNMENT_SCOPE, assignment.id, event),
    )
    engine.dispatch(command, once=True)


def _vehicle_step(engine: Any, assignment: FleetAssignment, event: str, *,
                  assignment_open: bool, caused_by: Any) -> None:
    vehicle = _vehicle(engine.persistence, assignment)
    command = engine.context.commands.create(
        event, target=vehicle, caused_by=caused_by,
        payload=lifecycle_kwargs(assignment_open=assignment_open),
        key=(ASSIGNMENT_SCOPE, assignment.id, "vehicle", event),
    )
    engine.dispatch(command, once=True)


def _release_vehicle(engine: Any, assignment: FleetAssignment, caused_by: Any) -> None:
    vehicle = _vehicle(engine.persistence, assignment)
    if vehicle.state == "assigned" and not assignment_open(engine.persistence, vehicle):
        _vehicle_step(engine, assignment, "release", assignment_open=False, caused_by=caused_by)


# --- checks --------------------------------------------------------------------------


def _candidate(engine: Any, tenant: str, ordinal: int, vehicle_id: str, driver_id: str,
               valid_from: datetime, transferred_from: str | None) -> FleetAssignment:
    attributes: dict[str, object] = {
        "tenant_id": tenant, "ordinal": ordinal, "vehicle_id": vehicle_id,
        "driver_id": driver_id, "valid_from": valid_from.isoformat(), "valid_to": None,
    }
    if transferred_from is not None:
        attributes["transferred_from"] = transferred_from
    now = engine.context.clock.now
    return FleetAssignment(id=identity.assignment_id(tenant, ordinal), state="scheduled",
                           attributes=attributes, created_at=now, updated_at=now)


def _replayed(stored: FleetAssignment, candidate: FleetAssignment) -> FleetAssignment:
    configured = ("vehicle_id", "driver_id", "valid_from", "transferred_from")
    if any(stored.attributes.get(name) != candidate.attributes.get(name) for name in configured):
        raise FleetAssignmentError(
            f"ordinal {candidate.ordinal} of tenant {candidate.tenant_id} is another assignment")
    return stored


def _check_parties(persistence: Any, candidate: FleetAssignment) -> None:
    for entity_type, entity_id in (("fleet_vehicle", candidate.vehicle_id),
                                   ("fleet_driver", candidate.driver_id)):
        party = tenant_entity(persistence, candidate.tenant_id, entity_type, entity_id)
        if party is None:
            raise FleetAssignmentError(
                f"{entity_type} {entity_id} is not an entity of tenant {candidate.tenant_id}")
        if party.state == "retired":
            raise FleetAssignmentError(f"vehicle {entity_id} is retired (FLEET-T3)")
        if party.created_at is not None and candidate.valid_from < party.created_at:
            raise FleetAssignmentError(f"{entity_type} {entity_id} does not exist yet (FLEET-T3)")


def _check_predecessor(persistence: Any, candidate: FleetAssignment) -> None:
    persistence = entity_reads_of(persistence)
    if candidate.transferred_from is None:
        return
    stored = persistence.entity(ASSIGNMENT_TYPE, candidate.transferred_from)
    predecessor = None if stored is None else as_assignment(stored)
    if predecessor is None or predecessor.tenant_id != candidate.tenant_id:
        raise FleetAssignmentError(f"transfer source {candidate.transferred_from} is unknown")
    if predecessor.state != "ended" or predecessor.valid_to != candidate.valid_from:
        raise FleetAssignmentError("a transfer starts when its source ended")
    if candidate.vehicle_id != predecessor.vehicle_id and candidate.driver_id != predecessor.driver_id:
        raise FleetAssignmentError("a transfer keeps the vehicle or the driver of its source")


def _check_endable(engine: Any, assignment: FleetAssignment, valid_to: datetime) -> None:
    if valid_to > engine.context.clock.now:
        raise FleetAssignmentError(f"assignment {assignment.id} cannot end in the future")
    if _vehicle(engine.persistence, assignment).state == "in_operation":
        raise FleetAssignmentError(f"vehicle {assignment.vehicle_id} is on a trip (FLEET-T2)")


def _require_available(persistence: Any, tenant: str, vehicle_id: str) -> None:
    vehicle = tenant_entity(persistence, tenant, "fleet_vehicle", vehicle_id)
    if vehicle is None or vehicle.state != "available":
        raise FleetAssignmentError(f"vehicle {vehicle_id} is not available (VEH-4)")


def _is_handover(persistence: Any, assignment: FleetAssignment) -> bool:
    persistence = entity_reads_of(persistence)
    if assignment.transferred_from is None:
        return False
    predecessor = persistence.entity(ASSIGNMENT_TYPE, assignment.transferred_from)
    return predecessor.attributes["vehicle_id"] == assignment.vehicle_id


def _load(engine: Any, assignment: Entity) -> FleetAssignment:
    stored = engine.persistence.entity(ASSIGNMENT_TYPE, assignment.id)
    if stored is None:
        raise FleetAssignmentError(f"assignment {assignment.id} is not recorded")
    return as_assignment(stored)


def _vehicle(persistence: Any, assignment: FleetAssignment) -> Entity:
    persistence = entity_reads_of(persistence)
    return persistence.entity("fleet_vehicle", assignment.vehicle_id)
