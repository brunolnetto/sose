"""Integrated Fleet operational scenarios (#769).

A scenario is a small, seeded script of **steps** at logical ticks over a one-tenant,
two-vehicle, two-driver population (#771). Every step is a command of a lifecycle
(#764 to #768), a third party's report (#767), a reaction pass
(``causality.reconcile_fleet``) or an explicit reaction (``causality``), and every
step is idempotent at its tick. So running a scenario again on the same store writes
nothing, and a run stopped after any step, or by a crash inside one, is completed by
running the whole scenario again, also on a reopened store with a new ``Engine``.

These are operational scenarios, not ``sose.scenarios`` interventions: no weight is
changed and no outcome is forced. Each sampled branch (a trip's progress, a fault
triage) is drawn by ``Engine.choose_transition`` from the chart's own weights with the
engine's ``CounterRandomSource`` (the #761 contract); the seed of each scenario was
chosen so that the draws take the path the scenario describes, and
``FleetScenario.vehicle_triggers`` states that path so a test can check it.

The MRO steps (``mro``) send MRO's own ``WorkOrderChart`` events for a work order
Fleet raised: they act for MRO's process, which cannot yet drive more than its one
reference work order (``maintenance.md``, gap 1). The MRO chart decides their
legality. See ``docs/examples/fleet-management/scenarios.md``.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any

from sose.core.clock import SimulationClock
from sose.core.context import SimulationContext
from sose.core.engine import Engine
from sose.core.entity_reads import entity_reads_of
from sose.core.events import DomainEvent
from sose.core.randomness import CounterRandomSource
from sose.core.scheduler import Scheduler
from sose.domain.entity import Entity

from . import identity
from .assignment import ASSIGNMENT_TYPE, as_assignment
from .assignment_lifecycle import activate_assignment, create_assignment, end_assignment
from .causality import reconcile_fleet, transfer_on_maintenance
from .factories import fixture_population, persist_population
from .maintenance import MAINTENANCE_TYPE, WORK_ORDER_TYPE, as_maintenance, build_composed_registry
from .maintenance_lifecycle import raise_work_order
from .statecharts import TRIP_OPEN_STATES
from .transaction_ingest import (
    RECORDED_EVENTS,
    FuelReport,
    TollReport,
    record_fuel_transaction,
    record_toll_transaction,
)
from .transactions import FUEL_TRANSACTION_TYPE, TOLL_TRANSACTION_TYPE, transaction_id
from .trip import TRIP_TYPE, FleetTrip, as_trip, trip_at
from .trip_lifecycle import advance_trip, plan_trip, start_trip

OWNER = "fleet-scenarios"
HOUR = timedelta(hours=1)
KINDS = ("normal", "alternative")
FUEL_SOURCE = "card-issuer"
TOLL_SOURCE = "toll-operator"
SAMPLED_TRIP_EVENTS = frozenset({"complete", "interrupt", "resume", "abort"})


class FleetScenarioError(ValueError):
    """A scenario is malformed, or a step was run out of order."""


@dataclass(frozen=True, slots=True)
class Step:
    """One action at logical ``tick``; ``params`` name entities by index or ordinal."""

    tick: int
    action: str
    params: tuple[tuple[str, object], ...] = ()

    @property
    def kwargs(self) -> dict[str, Any]:
        return dict(self.params)


def step(tick: int, action: str, **params: object) -> Step:
    return Step(tick, action, tuple(sorted(params.items())))


@dataclass(frozen=True, slots=True)
class FleetScenario:
    """A seeded script and the vehicle transitions (triggers, per vehicle) it yields."""

    name: str
    kind: str
    seed: int
    summary: str
    steps: tuple[Step, ...]
    vehicle_triggers: tuple[tuple[str, ...], ...]

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise FleetScenarioError(f"scenario kind {self.kind!r} is not one of {KINDS}")
        ticks = [item.tick for item in self.steps]
        if ticks != sorted(ticks) or (ticks and ticks[0] < 0):
            raise FleetScenarioError(f"scenario {self.name}: steps are not in tick order")
        unknown = sorted({item.action for item in self.steps} - set(ACTIONS))
        if unknown:
            raise FleetScenarioError(f"scenario {self.name}: unknown actions {unknown}")


class ScenarioRun:
    """One ``Engine`` running a scenario on ``persistence``, from tick 0.

    The population is saved only if the store does not hold it yet, so a new run on
    a reopened store (a restart) continues the stored history.
    """

    def __init__(self, persistence: Any, scenario: FleetScenario, *, owner: str = OWNER
                 ) -> None:
        persistence = entity_reads_of(persistence)
        config, population = fixture_population(scenario.seed, tenants=1, vehicles_per_fleet=2)
        tenant = population.tenants[0]
        self.scenario, self.persistence = scenario, persistence
        self.tenant = tenant.tenant.entity_id
        if persistence.entity("fleet_tenant", self.tenant) is None:
            persist_population(persistence, population, config.start_at)
        self.start = config.start_at
        self.clock = SimulationClock(now=config.start_at, step=HOUR)
        context = SimulationContext(clock=self.clock, random=CounterRandomSource(config.seed),
                                    scheduler=Scheduler())
        self.engine = Engine(context=context, registry=build_composed_registry(),
                             persistence=persistence, owner_id=owner)
        self.vehicles = tuple(item.entity_id for item in tenant.vehicles)
        self.drivers = tuple(item.entity_id for item in tenant.drivers)
        self.currency = dict(tenant.tenant.attributes)["currency"]

    def run(self, steps: tuple[Step, ...] | None = None) -> ScenarioRun:
        """Run ``steps`` (default: the whole scenario) in order, each at its tick."""
        for item in self.scenario.steps if steps is None else steps:
            if item.tick < self.clock.tick:
                raise FleetScenarioError(f"step at tick {item.tick} after tick {self.clock.tick}")
            if item.tick > self.clock.tick:
                self.clock.advance(item.tick - self.clock.tick)
            ACTIONS[item.action](self, **item.kwargs)
        return self

    def instant(self, tick: int, minute: int = 0) -> datetime:
        return self.start + tick * HOUR + timedelta(minutes=minute)

    def vehicle(self, index: int) -> Entity:
        return self.persistence.entity("fleet_vehicle", self.vehicles[index])

    def assignment(self, ordinal: int) -> Any:
        return as_assignment(self.persistence.entity(
            ASSIGNMENT_TYPE, identity.assignment_id(self.tenant, ordinal)))

    def trip(self, vehicle: int, ordinal: int) -> FleetTrip:
        return as_trip(self.persistence.entity(
            TRIP_TYPE, identity.trip_id(self.vehicles[vehicle], ordinal)))

    def maintenance(self, vehicle: int, ordinal: int) -> Any:
        return as_maintenance(self.persistence.entity(
            MAINTENANCE_TYPE, identity.maintenance_id(self.vehicles[vehicle], ordinal)))


# --- actions ---------------------------------------------------------------------------


def _assign(run: ScenarioRun, *, ordinal: int, vehicle: int, driver: int) -> None:
    created = create_assignment(run.engine, tenant=run.tenant, ordinal=ordinal,
                                vehicle_id=run.vehicles[vehicle], driver_id=run.drivers[driver],
                                valid_from=run.clock.now)
    activate_assignment(run.engine, created)


def _end_assignment(run: ScenarioRun, *, ordinal: int) -> None:
    end_assignment(run.engine, run.assignment(ordinal), run.clock.now)


def _transfer(run: ScenarioRun, *, ordinal: int, successor: int, vehicle: int) -> None:
    transfer_on_maintenance(run.engine, run.assignment(ordinal),
                            vehicle_id=run.vehicles[vehicle], ordinal=successor)


def _trip(run: ScenarioRun, *, vehicle: int, trip: int, assignment: int) -> None:
    planned = plan_trip(run.engine, run.assignment(assignment), ordinal=trip,
                        origin=f"depot-{vehicle}", destination=f"site-{vehicle}-{trip}")
    start_trip(run.engine, planned)


def _advance(run: ScenarioRun, *, vehicle: int, trip: int, decision: int) -> None:
    """Take the trip's ``decision``-th sampled branch; a later call completes it."""
    current = run.trip(vehicle, trip)
    taken = sum(1 for event in run.persistence.events()
                if event.name == "entity.state_transition" and event.entity_id == current.id
                and event.payload["trigger"] in SAMPLED_TRIP_EVENTS)
    if taken == decision and current.state in TRIP_OPEN_STATES:
        advance_trip(run.engine, current)
    elif taken == decision + 1:
        # The decision was taken: hand ``advance_trip`` the trip as it was read before
        # it, which only completes the vehicle step (an interrupted ``arrive``).
        advance_trip(run.engine, replace(current, version=current.version - 1))


def _maintenance(run: ScenarioRun, *, vehicle: int, ordinal: int) -> None:
    raise_work_order(run.engine, run.vehicle(vehicle), ordinal=ordinal, reason="scheduled")


def _mro(run: ScenarioRun, *, vehicle: int, ordinal: int, events: tuple[str, ...]) -> None:
    """MRO's process: its own chart events on the work order of an association."""
    work_order_id = run.maintenance(vehicle, ordinal).work_order_id
    for event in events:
        target = run.persistence.entity(WORK_ORDER_TYPE, work_order_id)
        run.engine.dispatch(run.engine.context.commands.create(
            event, target=target, key=("mro", work_order_id, event)), once=True)


def _reconcile(run: ScenarioRun) -> None:
    reconcile_fleet(run.engine, run.tenant)


def _cause(run: ScenarioRun, entity_type: str, vehicle_id: str, occurred_at: datetime,
           supersedes: str | None) -> DomainEvent | None:
    """A correction is caused by the record it supersedes; an original by the trip
    step in force when it occurred (specification 6.3); one outside a trip has none."""
    if supersedes is not None:
        return next(event for event in run.persistence.events()
                    if event.name == RECORDED_EVENTS[entity_type]
                    and event.entity_id == supersedes)
    found = trip_at(run.persistence, run.tenant, vehicle_id, occurred_at)
    if found is None:
        return None
    steps = [event for event in run.persistence.events()
             if event.name == "entity.state_transition" and event.entity_id == found.id
             and event.occurred_at <= occurred_at]
    return steps[-1]


def _fuel(run: ScenarioRun, *, vehicle: int, external_id: str, occurred: int, minute: int,
          recorded: int, volume_ml: int, amount_minor: int, kind: str = "purchase",
          supersedes: str | None = None) -> None:
    vehicle_id = run.vehicles[vehicle]
    fuel_type = run.vehicle(vehicle).attributes["fuel_type"]
    superseded = None if supersedes is None else transaction_id(
        FUEL_TRANSACTION_TYPE, run.tenant, FUEL_SOURCE, supersedes)
    report = FuelReport(
        tenant_id=run.tenant, source=FUEL_SOURCE, external_id=external_id, kind=kind,
        occurred_at=run.instant(occurred, minute), currency=run.currency,
        amount_minor=amount_minor, vehicle_id=vehicle_id, supersedes=superseded,
        recorded_at=run.instant(recorded), card_ref=f"card-{vehicle}",
        station=f"station-{vehicle}", fuel_type="ethanol" if fuel_type == "flex" else fuel_type,
        volume_ml=volume_ml)
    record_fuel_transaction(run.engine, report, caused_by=_cause(
        run, FUEL_TRANSACTION_TYPE, vehicle_id, report.occurred_at, superseded))


def _toll(run: ScenarioRun, *, vehicle: int, external_id: str, occurred: int, minute: int,
          posted: int, amount_minor: int) -> None:
    vehicle_id = run.vehicles[vehicle]
    report = TollReport(
        tenant_id=run.tenant, source=TOLL_SOURCE, external_id=external_id, kind="charge",
        occurred_at=run.instant(occurred, minute), currency=run.currency,
        amount_minor=amount_minor, vehicle_id=vehicle_id, posted_at=run.instant(posted),
        tag_ref=f"tag-{vehicle}", toll_point=f"plaza-{minute}")
    record_toll_transaction(run.engine, report, caused_by=_cause(
        run, TOLL_TRANSACTION_TYPE, vehicle_id, report.occurred_at, None))


ACTIONS: Mapping[str, Callable[..., None]] = {
    "assign": _assign, "end_assignment": _end_assignment, "transfer": _transfer,
    "trip": _trip, "advance": _advance, "maintenance": _maintenance, "mro": _mro,
    "reconcile": _reconcile, "fuel": _fuel, "toll": _toll,
}

