"""Causality between Fleet lifecycles (#769): explicit reactions and their provenance.

The lifecycles of #764 to #768 each own one aggregate. What one of them records can
make another act: an aborted trip is a breakdown of its vehicle, a reported fault is
triaged, a triage that sends the vehicle to the workshop raises an MRO work order,
MRO's ``complete`` returns the vehicle to service, and a vehicle that goes to the
workshop can hand its driver's assignment over to another vehicle. This module makes
each of those a **reaction**: an explicit rule that reads the cause from the store
and acts on another aggregate through the lifecycle that owns it. Nothing here
assigns ``entity.state``.

Each reaction first appends one ``fleet.reaction`` event, then runs its effect:

- the event's id is keyed by the cause's event id and the reaction, its
  ``causation_id`` is the cause, its ``correlation_id`` the cause's correlation;
- its payload lists the effects (``entity_type``, ``entity_id``, ``trigger``) and the
  records the reaction creates, and holds a sampled decision once it is taken;
- every effect command is caused by the reaction event, so its transitions carry the
  reaction's correlation, and the commands this module builds are keyed by the
  reaction event and dispatched at most once (#811).

A crash between the reaction event and its effect leaves the event; calling the
reaction again reuses it (and its recorded decision) and completes the effect. A
replay finds the effect consumed and writes nothing. ``provenance`` walks from any
event back to its root cause through stored events only, on every adapter.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import datetime
from typing import Any

from sose.core.entity_reads import entity_reads_of
from sose.core.events import DomainEvent
from sose.domain.entity import Entity

from . import identity
from .assignment import ASSIGNMENT_TYPE, as_assignment, assignment_open
from .assignment_lifecycle import transfer_assignment
from .factories import tenant_entities
from .lifecycle import choose_triage, lifecycle_kwargs
from .maintenance import (
    DONE_STATES,
    MAINTENANCE_STATE,
    MAINTENANCE_TYPE,
    completion_event,
    maintenance_links,
    window_count,
    work_order_state,
)
from .maintenance_lifecycle import raise_work_order, reconcile_maintenance
from .trip import TRIP_TYPE, as_trip, trips

REACTION_EVENT = "fleet.reaction"
REACTION_SCOPE = "fleet.reaction"
TRANSITION_EVENT = "entity.state_transition"
VEHICLE_TYPE = "fleet_vehicle"
# The reactions, in causal order.
BREAKDOWN = "breakdown"                  # trip aborted -> vehicle report_fault
FAULT_TRIAGE = "fault_triage"            # fault reported -> sampled triage
FAULT_MAINTENANCE = "fault_maintenance"  # request_maintenance -> MRO work order
RETURN_TO_SERVICE = "return_to_service"  # MRO complete -> maintenance_completed
TRANSFER = "transfer"                    # vehicle to the workshop -> assignment transfer
REACTIONS = (BREAKDOWN, FAULT_TRIAGE, FAULT_MAINTENANCE, RETURN_TO_SERVICE, TRANSFER)

Effect = tuple[str, str, str]


class FleetCausalityError(ValueError):
    """A reaction was asked for without its cause, or would break an invariant."""


# --- reading the store ---------------------------------------------------------------


def transitions(persistence: Any, entity_type: str, entity_id: str) -> list[DomainEvent]:
    """The recorded ``entity.state_transition`` events of one entity, in order."""
    return [event for event in persistence.events()
            if event.name == TRANSITION_EVENT and event.entity_type == entity_type
            and event.entity_id == entity_id]


def last_transition(persistence: Any, entity_type: str, entity_id: str, *,
                    to_state: str, until: datetime | None = None) -> DomainEvent | None:
    """The last transition of an entity into ``to_state`` (at or before ``until``)."""
    found = [event for event in transitions(persistence, entity_type, entity_id)
             if event.payload["to_state"] == to_state
             and (until is None or event.occurred_at <= until)]
    return found[-1] if found else None


def reactions(persistence: Any) -> tuple[DomainEvent, ...]:
    """Every recorded reaction event, in the order they were recorded."""
    return tuple(event for event in persistence.events() if event.name == REACTION_EVENT)


def effects_of(reaction: DomainEvent) -> tuple[Effect, ...]:
    """The effects a reaction declared, as ``(entity_type, entity_id, trigger)``."""
    return tuple((str(kind), str(entity), str(trigger))
                 for kind, entity, trigger in reaction.payload["effects"])


def records_of(reaction: DomainEvent) -> tuple[tuple[str, str], ...]:
    """The records a reaction declared it creates, as ``(entity_type, entity_id)``."""
    return tuple((str(kind), str(entity)) for kind, entity in reaction.payload.get("records", ()))


def provenance(persistence: Any, event: DomainEvent) -> tuple[DomainEvent, ...]:
    """The causes of ``event``, nearest first, up to its root, read from the store.

    A cause is the stored event named by ``causation_id``; for a transition caused by
    a command, the reaction that declared it as an effect; for a vehicle step of a
    trip (``trip_lifecycle``, TRIP-3), the trip transition at the same instant.
    """
    stored = {item.event_id: item for item in persistence.events()}
    index = _effect_index(persistence)
    chain: list[DomainEvent] = []
    current = _cause(persistence, stored, index, event)
    while current is not None and current not in chain:
        chain.append(current)
        current = _cause(persistence, stored, index, current)
    return tuple(chain)


def _effect_index(persistence: Any) -> dict[tuple[object, ...], DomainEvent]:
    return {(*effect, reaction.occurred_at, reaction.correlation_id): reaction
            for reaction in reactions(persistence) for effect in effects_of(reaction)}


def _cause(persistence: Any, stored: dict[str, DomainEvent],
           index: dict[tuple[object, ...], DomainEvent], event: DomainEvent
           ) -> DomainEvent | None:
    if event.causation_id in stored:
        return stored[event.causation_id]
    if event.name != TRANSITION_EVENT:
        return None
    declared = index.get((event.entity_type, event.entity_id, event.payload["trigger"],
                          event.occurred_at, event.correlation_id))
    if declared is not None or event.entity_type != VEHICLE_TYPE:
        return declared
    return next((other for other in transitions(persistence, TRIP_TYPE, event.correlation_id)
                 if other.occurred_at == event.occurred_at), None)


# --- the reaction mechanism ----------------------------------------------------------


def _record(engine: Any, cause: DomainEvent, reaction: str, entity: Entity,
            build: Callable[[], tuple[Iterable[Effect], dict[str, object]]]) -> DomainEvent:
    """The reaction event of ``cause``: the stored one, or a new one ``build`` describes."""
    stored = _stored(engine, cause, reaction, entity)
    if stored is not None:
        return stored
    effects, payload = build()
    event = engine.context.events.create(
        REACTION_EVENT, entity=entity, caused_by=cause,
        key=(REACTION_SCOPE, cause.event_id, reaction), reaction=reaction,
        cause=cause.event_id, effects=[list(effect) for effect in effects], **payload)
    with engine.persistence.transaction() as uow:
        uow.append_event(event)
    return event


def _stored(engine: Any, cause: DomainEvent, reaction: str, entity: Entity
            ) -> DomainEvent | None:
    """The reaction event of ``cause`` if it was recorded (its id is deterministic)."""
    probe = engine.context.events.create(REACTION_EVENT, entity=entity,
                                         key=(REACTION_SCOPE, cause.event_id, reaction))
    with engine.persistence.transaction() as uow:
        return uow.get_event(probe.event_id)


def _earlier(engine: Any, cause: DomainEvent) -> bool:
    """A reaction follows its cause: it reacts only to an event of an earlier instant."""
    return cause.occurred_at < engine.context.clock.now


def _dispatch(engine: Any, reaction: DomainEvent, vehicle: Entity, event: str) -> None:
    command = engine.context.commands.create(
        event, target=vehicle, caused_by=reaction,
        payload=lifecycle_kwargs(assignment_open=assignment_open(engine.persistence, vehicle)),
        key=(REACTION_SCOPE, reaction.event_id, event),
    )
    engine.dispatch(command, once=True)


def _vehicle(persistence: Any, vehicle_id: str) -> Entity:
    persistence = entity_reads_of(persistence)
    stored = persistence.entity(VEHICLE_TYPE, vehicle_id)
    if stored is None:
        raise FleetCausalityError(f"vehicle {vehicle_id} is not recorded")
    return stored


# --- reactions -----------------------------------------------------------------------


def react_to_breakdown(engine: Any, trip: Entity) -> DomainEvent | None:
    """An ``aborted`` trip reports a fault on its vehicle, caused by the ``abort``.

    The fault is reported once the trip released the vehicle (``report_fault`` is
    illegal ``in_operation``, VEH-3); until then nothing happens.
    """
    persistence = engine.persistence
    current = as_trip(persistence.entity(TRIP_TYPE, trip.id))
    vehicle = _vehicle(persistence, current.vehicle_id)
    if current.state != "aborted" or vehicle.state == "in_operation":
        return None
    cause = last_transition(persistence, TRIP_TYPE, current.id, to_state="aborted")
    if not _earlier(engine, cause):
        return None
    reaction = _record(engine, cause, BREAKDOWN, vehicle,
                       lambda: ([(VEHICLE_TYPE, vehicle.id, "report_fault")], {}))
    _dispatch(engine, reaction, vehicle, "report_fault")
    return reaction


def triage_fault(engine: Any, vehicle: Entity) -> DomainEvent | None:
    """Triage an ``unavailable`` vehicle, caused by the fault that made it so.

    The decision is ``FAULT_TRIAGE`` sampled by ``Engine.choose_transition`` (#761)
    with the scope of the vehicle's ``visit``-th triage, recorded in the reaction
    event before it is executed, so a retry executes the same decision.
    """
    persistence = engine.persistence
    current = _vehicle(persistence, vehicle.id)
    if current.state != "unavailable":
        return None
    cause = last_transition(persistence, VEHICLE_TYPE, current.id, to_state="unavailable")
    if not _earlier(engine, cause):
        return None
    visit = sum(1 for event in transitions(persistence, VEHICLE_TYPE, current.id)
                if event.payload["from_state"] == "unavailable")

    def build() -> tuple[list[Effect], dict[str, object]]:
        decision = choose_triage(engine, current, visit=visit,
                                 assignment_open=assignment_open(persistence, current))
        return ([(VEHICLE_TYPE, current.id, decision.event)],
                {"decision": decision.event, "probability": decision.probability,
                 "visit": visit})

    reaction = _record(engine, cause, FAULT_TRIAGE, current, build)
    _dispatch(engine, reaction, current, str(reaction.payload["decision"]))
    return reaction


def maintain_after_fault(engine: Any, vehicle: Entity, *, priority: str = "HIGH"
                         ) -> DomainEvent | None:
    """Raise an MRO work order for a vehicle the triage sent to the workshop.

    Caused by the ``request_maintenance`` transition. The association is the
    vehicle's next ordinal, fixed in the reaction event, with ``reason = fault``.
    """
    persistence = engine.persistence
    current = _vehicle(persistence, vehicle.id)
    if current.state != MAINTENANCE_STATE:
        return None
    cause = last_transition(persistence, VEHICLE_TYPE, current.id, to_state=MAINTENANCE_STATE)
    if cause.payload["trigger"] != "request_maintenance" or not _earlier(engine, cause):
        return None
    reaction = _stored(engine, cause, FAULT_MAINTENANCE, current)
    if reaction is None:
        links = maintenance_links(persistence, current)
        if any(link.window == window_count(persistence, current) - 1 for link in links):
            return None  # another actor already associated a work order with the window
        ordinal = len(links)
        link_id = identity.maintenance_id(current.id, ordinal)
        reaction = _record(engine, cause, FAULT_MAINTENANCE, current, lambda: (
            [], {"ordinal": ordinal, "records": [[MAINTENANCE_TYPE, link_id]]}))
    raise_work_order(engine, current, ordinal=int(reaction.payload["ordinal"]), reason="fault",
                     priority=priority, caused_by=reaction)
    return reaction


def return_to_service(engine: Any, vehicle: Entity) -> DomainEvent | None:
    """Return a vehicle whose current work order MRO completed, caused by ``complete``."""
    persistence = engine.persistence
    current = _vehicle(persistence, vehicle.id)
    if current.state != MAINTENANCE_STATE:
        return None
    window = window_count(persistence, current) - 1
    links = [link for link in maintenance_links(persistence, current) if link.window == window]
    if not links or work_order_state(persistence, links[-1]) not in DONE_STATES:
        return None
    cause = completion_event(persistence, links[-1])
    if not _earlier(engine, cause):
        return None
    reaction = _record(engine, cause, RETURN_TO_SERVICE, current,
                       lambda: ([(VEHICLE_TYPE, current.id, "maintenance_completed")], {}))
    reconcile_maintenance(engine, current, caused_by=reaction)
    return reaction


def transfer_on_maintenance(engine: Any, assignment: Entity, *, vehicle_id: str,
                            ordinal: int) -> DomainEvent:
    """Hand an assignment whose vehicle went to the workshop over to ``vehicle_id``.

    Caused by the vehicle's entry into ``under_maintenance``. The transfer runs
    through ``assignment_lifecycle.transfer_assignment`` at the reaction's instant:
    the predecessor ends, the successor ``ordinal`` starts on ``vehicle_id``.
    """
    persistence = engine.persistence
    stored = persistence.entity(ASSIGNMENT_TYPE, assignment.id)
    if stored is None:
        raise FleetCausalityError(f"assignment {assignment.id} is not recorded")
    current = as_assignment(stored)
    cause = last_transition(persistence, VEHICLE_TYPE, current.vehicle_id,
                            to_state=MAINTENANCE_STATE, until=current.valid_to)
    if cause is None or not _earlier(engine, cause) or vehicle_id == current.vehicle_id or (
            current.state == "active"
            and _vehicle(persistence, current.vehicle_id).state != MAINTENANCE_STATE):
        raise FleetCausalityError(
            f"assignment {current.id}: its vehicle is not under maintenance, or the "
            f"transfer does not change the vehicle")
    successor = identity.assignment_id(current.tenant_id, ordinal)
    reaction = _record(engine, cause, TRANSFER, current, lambda: (
        [(ASSIGNMENT_TYPE, current.id, "end"), (VEHICLE_TYPE, vehicle_id, "assign"),
         (ASSIGNMENT_TYPE, successor, "activate")],
        {"records": [[ASSIGNMENT_TYPE, successor]]}))
    transfer_assignment(engine, current, at=reaction.occurred_at, ordinal=ordinal,
                        vehicle_id=vehicle_id, caused_by=reaction)
    return reaction


def reconcile_fleet(engine: Any, tenant: str) -> tuple[DomainEvent, ...]:
    """Run every automatic reaction of ``tenant`` once; return the reactions touched.

    A reaction reacts only to a cause recorded at an earlier instant, so one call
    moves each causal chain at most one step, and calling it again at the same instant
    (a replay, or the retry of a crashed call) reacts to the same causes. The rules
    run in causal order: breakdown, triage, fault maintenance, return to service.
    """
    persistence = engine.persistence
    vehicles = tenant_entities(persistence, tenant, VEHICLE_TYPE)
    touched = [react_to_breakdown(engine, trip) for trip in trips(persistence, tenant)
               if trip.state == "aborted"]
    for rule in (triage_fault, maintain_after_fault, return_to_service):
        touched.extend(rule(engine, vehicle) for vehicle in vehicles)
    return tuple(reaction for reaction in touched if reaction is not None)
