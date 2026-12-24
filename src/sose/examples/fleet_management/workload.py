"""Workload mode of Fleet Management (#772, ADR-0012): trip demand over a population.

Opt-in: a Fleet job without ``[domain.workload]`` only records its population. With
one, the job's seed records the same population (#771) and the workload driver
(#697) creates one ``fleet_trip_request`` per arrival, as durable scheduled work.
Each reconciliation, at a tick boundary, runs the lifecycles of #764 to #768 and the
reactions of #769 through the job's ``Engine``; nothing here assigns a state:

1. **Reactions.** ``triage_fault``, ``maintain_after_fault`` and ``return_to_service``
   (``causality``) for every staffed vehicle: the reaction pass of
   ``reconcile_fleet``, whose breakdown rule runs in step 5 for the trip that caused
   it, once.
2. **MRO.** For each work order Fleet raised, MRO's own chart events, as the
   scenarios' ``mro`` step sends them (``maintenance.md``, gap 1): ``release`` and
   ``start`` a tick after it was raised, ``complete`` once its seeded
   ``maintenance_duration`` (#773) has passed, ``close`` once the vehicle is back.
3. **Staffing.** Vehicle ``k`` of a tenant is assigned to driver ``k`` for the whole
   run (``create_assignment``, ``activate_assignment``); a vehicle without a driver
   of its ordinal serves no request.
4. **Routing.** Request ``i`` goes to staffed vehicle ``i mod S`` as its trip
   ``i div S``: routing and trip identity follow from the arrival index alone.
5. **Requests,** in arrival order. A waiting request is dispatched (``plan_trip``,
   ``start_trip``) once its vehicle is ``assigned`` and the vehicle's previous
   request is settled. A dispatched trip takes its next sampled branch
   (``advance_trip``) once its seeded duration (#773), or ``interruption_delay``
   after an interruption or a resumption, has passed. A completed trip serves the
   request; an aborted trip reports the breakdown (``react_to_breakdown``) and then
   fails it.

The sampled branches are the trip's ``trip_progress`` and ``trip_interruption`` and
the vehicle's ``fault_triage``, drawn by ``Engine.choose_transition`` from the
charts' own weights (#761) exactly as in the scenarios. Every step is idempotent at
its tick (keyed, at-most-once commands; identities from the index), so a retried,
restarted or replayed tick ends as an uninterrupted one. Steps are quantized by
``tick_step`` (TRD-0007, section 3.4).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from functools import lru_cache
from typing import Any

from sose.core.entity_reads import entity_reads_of
from sose.domain.entity import Entity
from sose.domain.registry import EntityType
from sose.workload.driver import CURSOR_TYPE, cursor_id
from sose.workload.driver import case_id as workload_case_id
from sose.workload.support import WorkloadRun, WorkloadSupport

from . import identity
from .assignment import ASSIGNMENT_TYPE
from .assignment_lifecycle import activate_assignment, create_assignment
from .causality import (
    VEHICLE_TYPE,
    maintain_after_fault,
    react_to_breakdown,
    return_to_service,
    triage_fault,
)
from .domain_config import FleetDomainConfig
from .factories import persist_population
from .maintenance import MAINTENANCE_STATE, MAINTENANCE_TYPE, WORK_ORDER_TYPE, as_maintenance
from .population import generate_population
from .quantities import maintenance_duration, trip_quantities
from .statecharts import TRIP_OPEN_STATES
from .trip import TRIP_TYPE, FleetTrip, as_trip
from .trip_lifecycle import advance_trip, plan_trip, start_trip
from .workload_chart import CASE_TYPE, SETTLED_STATES, FleetTripRequestChart

WORKLOAD_SCOPE = "fleet.workload"
MRO_SCOPE = "mro"
REACTION_RULES = (triage_fault, maintain_after_fault, return_to_service)


@dataclass(frozen=True, slots=True)
class Slot:
    """One staffed vehicle: vehicle ``ordinal`` of a tenant and driver ``ordinal``."""

    tenant: str
    ordinal: int
    vehicle_id: str
    driver_id: str
    vehicle_class: str

    @property
    def assignment_id(self) -> str:
        return identity.assignment_id(self.tenant, self.ordinal)


@lru_cache(maxsize=8)
def _slots(config_json: str) -> tuple[Slot, ...]:
    config = FleetDomainConfig.model_validate_json(config_json)
    slots = []
    for tenant in generate_population(config.dataset()).tenants:
        for vehicle, driver in zip(tenant.vehicles, tenant.drivers, strict=False):
            slots.append(Slot(tenant.tenant.entity_id, vehicle.ordinal, vehicle.entity_id,
                              driver.entity_id, dict(vehicle.attributes)["vehicle_class"]))
    return tuple(slots)


def staffed_vehicles(config: FleetDomainConfig) -> tuple[Slot, ...]:
    """Every staffed vehicle of the population, by tenant index and vehicle ordinal."""
    return _slots(config.model_dump_json())


def route(slots: tuple[Slot, ...], index: int) -> tuple[Slot, int]:
    """The vehicle request ``index`` is routed to, and the ordinal of its trip."""
    trip_ordinal, position = divmod(index, len(slots))
    return slots[position], trip_ordinal


def create_case(context: Any, *, key: tuple[object, ...], index: int, arrived_at: datetime,
                attributes: dict[str, object]) -> Entity:
    return context.entities.create(Entity, key=key, entity_type=CASE_TYPE, state="pending",
                                   attributes={})


def seed(persistence: Any, config: FleetDomainConfig, *, owner_id: str) -> None:
    """Record the population (#771) at ``start_at``; the canonical seed does the same."""
    del owner_id  # population identities depend on the dataset, not on the job
    persist_population(persistence, generate_population(config.dataset()), config.start_at)


@dataclass(frozen=True, slots=True)
class FleetRun:
    """What one reconciliation of a Fleet workload needs."""

    engine: Any
    config: FleetDomainConfig
    run: WorkloadRun
    slots: tuple[Slot, ...]

    @property
    def store(self) -> Any:
        return self.engine.persistence

    @property
    def now(self) -> datetime:
        return self.engine.context.clock.now

    def vehicle(self, slot: Slot) -> Entity:
        return self.store.entity(VEHICLE_TYPE, slot.vehicle_id)

    def request(self, index: int) -> Entity | None:
        identifier = workload_case_id(self.engine.owner_id, self.run.domain, self.run.spec,
                                      self.run.support, index)
        return self.store.entity(CASE_TYPE, identifier)

    def leg(self, trip: FleetTrip, slot: Slot) -> timedelta:
        """How long the trip drives before its next branch: its seeded duration
        (#773), or ``interruption_delay`` once it has been interrupted."""
        if trip.attributes["interruptions"]:
            return self.config.interruption_delay
        return trip_quantities(self.engine.context.random, trip.id, slot.vehicle_class).duration


# --- steps 1 to 3: reactions, MRO, staffing -------------------------------------------


def _react(fleet: FleetRun) -> None:
    vehicles = [fleet.vehicle(slot) for slot in fleet.slots]
    for rule in REACTION_RULES:
        for vehicle in vehicles:
            rule(fleet.engine, vehicle)


def _mro_step(fleet: FleetRun, work_order: Entity, event: str) -> None:
    command = fleet.engine.context.commands.create(
        event, target=work_order, key=(MRO_SCOPE, work_order.id, event))
    fleet.engine.dispatch(command, once=True)


def _mro_events(fleet: FleetRun, link: Any, work_order: Entity) -> tuple[str, ...]:
    """The MRO events due now for one work order Fleet raised."""
    if work_order.state == "planned" and work_order.created_at < fleet.now:
        return ("release", "start")
    if work_order.state == "released":
        return ("start",)
    if work_order.state == "in_progress":
        vehicle = fleet.store.entity(VEHICLE_TYPE, link.vehicle_id)
        duration = maintenance_duration(fleet.engine.context.random, work_order.id,
                                        vehicle.attributes["vehicle_class"])
        return ("complete",) if work_order.updated_at + duration <= fleet.now else ()
    if work_order.state == "completed":
        vehicle = fleet.store.entity(VEHICLE_TYPE, link.vehicle_id)
        return ("close",) if vehicle.state != MAINTENANCE_STATE else ()
    return ()


def _maintain(fleet: FleetRun) -> None:
    links = sorted((as_maintenance(entity) for entity in fleet.store.entities()
                    if entity.entity_type == MAINTENANCE_TYPE), key=lambda link: link.id)
    for link in links:
        for event in _mro_events(fleet, link,
                                 fleet.store.entity(WORK_ORDER_TYPE, link.work_order_id)):
            _mro_step(fleet, fleet.store.entity(WORK_ORDER_TYPE, link.work_order_id), event)


def _staff(fleet: FleetRun) -> None:
    for slot in fleet.slots:
        stored = fleet.store.entity(ASSIGNMENT_TYPE, slot.assignment_id)
        if stored is None:
            stored = create_assignment(fleet.engine, tenant=slot.tenant, ordinal=slot.ordinal,
                                       vehicle_id=slot.vehicle_id, driver_id=slot.driver_id,
                                       valid_from=fleet.now)
        if stored.state == "scheduled":
            activate_assignment(fleet.engine, stored)


# --- step 5: requests -----------------------------------------------------------------


def _request_step(fleet: FleetRun, request: Entity, event: str, **payload: object) -> None:
    command = fleet.engine.context.commands.create(
        event, target=request, correlation_id=request.id, payload=payload,
        key=(WORKLOAD_SCOPE, request.id, event))
    fleet.engine.dispatch(command, once=True)


def _ready(fleet: FleetRun, slot: Slot, index: int) -> bool:
    """The vehicle is idle under its assignment and its previous request is settled."""
    if fleet.vehicle(slot).state != "assigned":
        return False
    previous = index - len(fleet.slots)
    return previous < 0 or fleet.request(previous).state in SETTLED_STATES


def _dispatch(fleet: FleetRun, request: Entity) -> bool:
    index = request.attributes["workload_index"]
    slot, ordinal = route(fleet.slots, index)
    trip = fleet.store.entity(TRIP_TYPE, identity.trip_id(slot.vehicle_id, ordinal))
    if trip is None:  # not planned yet; a planned trip completes an interrupted dispatch
        if not _ready(fleet, slot, index):
            return False
        assignment = fleet.store.entity(ASSIGNMENT_TYPE, slot.assignment_id)
        trip = plan_trip(fleet.engine, assignment, ordinal=ordinal,
                         origin=f"depot-{slot.ordinal}", destination=f"site-{index}")
    start_trip(fleet.engine, trip)
    _request_step(fleet, request, "dispatch", tenant_id=slot.tenant,
                  vehicle_id=slot.vehicle_id, trip_id=trip.id)
    if fleet.store.entity(CASE_TYPE, request.id).state == "waiting":
        # The at-most-once command was consumed elsewhere: its key does not name the request.
        raise RuntimeError(f"request {index} was not dispatched: its command was not applied")
    return True


def _drive(fleet: FleetRun, request: Entity) -> bool:
    slot, _ = route(fleet.slots, request.attributes["workload_index"])
    trip = as_trip(fleet.store.entity(TRIP_TYPE, request.attributes["trip_id"]))
    if trip.state in TRIP_OPEN_STATES:
        if trip.updated_at + fleet.leg(trip, slot) > fleet.now:
            return False
        advance_trip(fleet.engine, trip)
        return True
    if fleet.vehicle(slot).state == "in_operation":
        # The branch was taken but the vehicle did not arrive: complete that step.
        advance_trip(fleet.engine, replace(trip, version=trip.version - 1))
    if trip.state == "completed":
        _request_step(fleet, request, "serve")
    elif react_to_breakdown(fleet.engine, trip) is not None:
        _request_step(fleet, request, "fail")
    return False


def _idle(fleet: FleetRun, request: Entity) -> bool:
    return False


Step = Callable[[FleetRun, Entity], bool]
STEPS: dict[str, Step] = {"pending": _idle, "waiting": _dispatch, "dispatched": _drive}


def _open_requests(fleet: FleetRun) -> Iterable[Entity]:
    """Every created request that is not settled, in arrival order."""
    cursor = fleet.store.entity(CURSOR_TYPE, cursor_id(fleet.engine.owner_id))
    created = 0 if cursor is None else cursor.attributes["next_index"]
    for index in range(created):
        request = fleet.request(index)
        if request is not None and request.state not in SETTLED_STATES:
            yield request


def reconcile_cases(persistence: Any, engine: Any, backend: Any, config: FleetDomainConfig,
                    case_ids: tuple[str, ...], run: WorkloadRun) -> None:
    """One pass of steps 1 to 5 of the module docstring, at the engine's ``now``."""
    persistence = entity_reads_of(persistence)
    fleet = FleetRun(engine, config, run, staffed_vehicles(config))
    if not fleet.slots:
        raise ValueError("the Fleet population has no staffed vehicle to route requests to")
    _react(fleet)
    _maintain(fleet)
    _staff(fleet)
    for request in list(_open_requests(fleet)):
        # Every step changes a record and a request has finitely many, so this ends.
        while STEPS[request.state](fleet, request):
            request = persistence.entity(CASE_TYPE, request.id)


workload_support = WorkloadSupport(
    case_entity_type=EntityType(CASE_TYPE, FleetTripRequestChart),
    arrival_command="arrive",
    create_case=create_case,
    reconcile_cases=reconcile_cases,
    seed=seed,
)
