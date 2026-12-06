"""Trip lifecycle (#766): chart, guards, sampled branches, record and preconditions.

Every test uses the real ``TripChart`` (``python-statemachine``), the topology the
``StateChartFactory`` extracts from it and the real ``Engine`` on a memory store.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from statemachine.exceptions import TransitionNotAllowed

from sose.core.clock import SimulationClock
from sose.core.context import SimulationContext
from sose.core.engine import Engine
from sose.core.randomness import CounterRandomSource
from sose.core.scheduler import Scheduler
from sose.domain.entity import Entity
from sose.examples.fleet_management import identity
from sose.examples.fleet_management.assignment import FleetAssignmentError, Interval
from sose.examples.fleet_management.assignment_lifecycle import (
    activate_assignment,
    cancel_assignment,
    create_assignment,
    dispatch_vehicle_event,
    end_assignment,
)
from sose.examples.fleet_management.entities import build_registry
from sose.examples.fleet_management.factories import fixture_population, persist_population
from sose.examples.fleet_management.statecharts import (
    TRIP_DETERMINISTIC_EVENTS,
    TRIP_FINAL_STATES,
    TRIP_INITIAL_STATE,
    TRIP_INTERRUPTION,
    TRIP_OPEN_STATES,
    TRIP_PROGRESS,
    TRIP_STATES,
    TRIP_WEIGHTS,
    TripChart,
)
from sose.examples.fleet_management.trip import (
    TRIP_TYPE,
    FleetTrip,
    FleetTripError,
    as_trip,
    open_trips,
    trip_at,
    trips,
    validate_trip,
)
from sose.examples.fleet_management.trip_lifecycle import (
    DECISION_POINTS,
    advance_trip,
    cancel_trip,
    choose_trip_outcome,
    plan_trip,
    start_trip,
)
from sose.persistence.memory import MemoryPersistence
from sose.statecharts.topology import graph_from_statechart, policy_from_statechart
from sose.workload.decisions import require_declared_weights
from tests.support.faults import FaultInjector, InjectedCrash

DOC = Path(__file__).parents[5] / "docs/examples/fleet-management/trip-lifecycle.md"
OWNER = "fleet-trip-lifecycle"
T0 = datetime.fromisoformat("2026-01-05T00:00:00+00:00")


def iso(hours: float) -> str:
    return (T0 + timedelta(hours=hours)).isoformat()


class World:
    """One tenant on a real Engine, with an active assignment on vehicle 0."""

    def __init__(self, seed: int = 766) -> None:
        config, population = fixture_population(seed, tenants=1, vehicles_per_fleet=2)
        self.store = MemoryPersistence()
        persist_population(self.store, population, config.start_at)
        self.clock = SimulationClock(now=T0, step=timedelta(hours=1))
        context = SimulationContext(clock=self.clock, random=CounterRandomSource(config.seed),
                                    scheduler=Scheduler())
        self.engine = Engine(context=context, registry=build_registry(),
                             persistence=self.store, owner_id=OWNER)
        tenant = population.tenants[0]
        self.tenant = tenant.tenant.entity_id
        self.vehicles = [v.entity_id for v in tenant.vehicles]
        self.drivers = [d.entity_id for d in tenant.drivers]
        self.assignment = self.assign(0)

    def assign(self, ordinal: int, vehicle: int = 0, driver: int = 0, activate: bool = True):
        created = create_assignment(self.engine, tenant=self.tenant, ordinal=ordinal,
                                    vehicle_id=self.vehicles[vehicle],
                                    driver_id=self.drivers[driver], valid_from=self.clock.now)
        return activate_assignment(self.engine, created) if activate else created

    def plan(self, ordinal: int = 0, assignment=None) -> FleetTrip:
        return plan_trip(self.engine, assignment or self.assignment, ordinal=ordinal,
                         origin="Depot", destination="Customer")

    def vehicle(self, index: int = 0) -> Entity:
        return self.store.entity("fleet_vehicle", self.vehicles[index])

    def trip(self, trip: Entity) -> FleetTrip:
        return as_trip(self.store.entity(TRIP_TYPE, trip.id))

    def snapshot(self) -> tuple[int, int]:
        return len(self.store.entities()), len(self.store.events())

    def run(self, trip: FleetTrip) -> FleetTrip:
        """Start ``trip`` and advance it, one hour per step, until it ends."""
        trip = start_trip(self.engine, trip)
        while trip.state in TRIP_OPEN_STATES:
            self.clock.advance()
            trip = advance_trip(self.engine, trip)
        return trip

    def first(self, state: str, interrupted: bool = False) -> FleetTrip:
        """Run trips in order until one ends in ``state``."""
        for ordinal in range(200):
            trip = self.run(self.plan(ordinal))
            self.clock.advance()
            if trip.state == state and bool(trip.attributes["interruptions"]) == interrupted:
                return trip
        raise AssertionError(f"no {state} trip")  # pragma: no cover - seed-dependent guard


@pytest.fixture
def world() -> World:
    return World()


def _chart(state: str = TRIP_INITIAL_STATE, **attributes) -> TripChart:
    values = {"departed_at": None, "arrived_at": None, "interruptions": [], **attributes}
    return TripChart(model=Entity(id="t", entity_type=TRIP_TYPE, state=state, attributes=values))


def _edges() -> set[tuple[str, str, str]]:
    graph = graph_from_statechart(_chart())
    return {(edge.event, edge.source, *edge.targets) for edge in graph.edges}


def _enabled(state: str, **kwargs) -> set[str]:
    attributes = {} if state == "planned" else {"departed_at": iso(1)}
    return {event.id for event in _chart(state, **attributes).enabled_events(**kwargs)}


def _transitions(store, entity_type: str) -> list[tuple[str, str, str]]:
    return [(e.payload["trigger"], e.payload["from_state"], e.payload["to_state"])
            for e in store.events()
            if e.name == "entity.state_transition" and e.entity_type == entity_type]


# --- chart and documentation ----------------------------------------------------------


def test_chart_states_finals_and_flat_shape() -> None:
    chart = _chart()
    assert {state.id for state in chart.states} == set(TRIP_STATES)
    assert {state.id for state in chart.final_states} == TRIP_FINAL_STATES
    assert chart.current_state_value == TRIP_INITIAL_STATE
    assert all(not state.states and not state.parallel for state in chart.states)
    assert TRIP_OPEN_STATES | TRIP_FINAL_STATES | {TRIP_INITIAL_STATE} == set(TRIP_STATES)


def test_documented_transition_table_is_the_chart_topology() -> None:
    text = DOC.read_text()
    rows = re.findall(r"^\| `(\w+)` \| `(\w+)` \| `(\w+)` \| [^0-9]", text, re.MULTILINE)
    assert set(rows) == _edges() and len(rows) == len(_edges())
    kinds = dict(re.findall(r"^\| `(\w+)` \|[^|]+\|[^|]+\|[^|]+\| (\w+) \|", text, re.MULTILINE))
    assert {e for e, kind in kinds.items() if kind == "deterministic"} == set(
        TRIP_DETERMINISTIC_EVENTS)
    assert {e for e, kind in kinds.items() if kind == "sampled"} == set(TRIP_WEIGHTS)
    weights = re.findall(r"^\| `(\w+)` \| `(\w+)` \| `(\w+)` \| ([0-9.]+) \|", text, re.MULTILINE)
    assert {event: float(w) for _, _, event, w in weights} == TRIP_WEIGHTS
    assert {(point, state) for point, state, _, _ in weights} == {
        (point.name, state) for state, point in DECISION_POINTS.items()}


def test_only_process_branches_are_sampled() -> None:
    policy = policy_from_statechart(_chart())
    assert policy.strict
    assert set(policy.excluded_events) == set(TRIP_DETERMINISTIC_EVENTS)
    assert set(policy.events) == set(TRIP_WEIGHTS)
    assert TRIP_PROGRESS.candidates | TRIP_INTERRUPTION.candidates == set(TRIP_WEIGHTS)
    assert sum(TRIP_WEIGHTS[e] for e in TRIP_PROGRESS.candidates) == pytest.approx(1)
    assert sum(TRIP_WEIGHTS[e] for e in TRIP_INTERRUPTION.candidates) == pytest.approx(1)
    for point in (TRIP_PROGRESS, TRIP_INTERRUPTION):
        require_declared_weights(TripChart, point)
    assert {e for e, s, _ in _edges() if s == "in_progress"} == TRIP_PROGRESS.candidates
    assert {e for e, s, _ in _edges() if s == "interrupted"} == TRIP_INTERRUPTION.candidates


@pytest.mark.parametrize(
    ("state", "kwargs", "expected"),
    [
        ("planned", {}, {"cancel"}),
        ("planned", {"at": iso(0)}, {"cancel"}),
        ("planned", {"at": iso(0), "assignment_active": True}, {"start", "cancel"}),
        ("in_progress", {}, set()),
        ("in_progress", {"at": iso(0)}, set()),           # before the departure
        ("in_progress", {"at": iso(1)}, {"complete", "interrupt"}),
        ("interrupted", {"at": iso(2)}, {"resume", "abort"}),
        ("completed", {"at": iso(2)}, set()),
        ("cancelled", {"at": iso(2)}, set()),
    ],
)
def test_guards_select_the_enabled_events(state: str, kwargs: dict, expected: set) -> None:
    assert _enabled(state, **kwargs) == expected


def test_actions_write_event_times_once_and_append_interruptions() -> None:
    chart = _chart()
    chart.send("start", at=iso(1), assignment_active=True)
    chart.send("interrupt", at=iso(2))
    chart.send("resume", at=iso(3))
    chart.send("interrupt", at=iso(4))
    with pytest.raises(TransitionNotAllowed):
        chart.send("resume", at=iso(3))                    # back in time
    chart.send("abort", at=iso(5))
    attributes = chart.model.attributes
    assert attributes["departed_at"] == iso(1)
    assert attributes["interruptions"] == [[iso(2), iso(3)], [iso(4), None]]
    assert attributes["arrived_at"] == iso(5)
    assert chart.current_state_value == "aborted"
    with pytest.raises(TransitionNotAllowed):
        chart.send("cancel", at=iso(6))


# --- record ----------------------------------------------------------------------------


def _record(state: str = "planned", **attributes) -> FleetTrip:
    values = {"tenant_id": "tenant", "ordinal": 0, "vehicle_id": "vehicle",
              "assignment_id": "assignment", "origin_label": "A", "destination_label": "B",
              "departed_at": None, "arrived_at": None, "interruptions": [], **attributes}
    return FleetTrip(id=identity.trip_id("vehicle", 0), state=state, attributes=values)


def test_identity_is_scoped_by_vehicle_and_ordinal() -> None:
    assert identity.trip_id("v", 0) != identity.trip_id("v", 1) != identity.trip_id("w", 1)
    with pytest.raises(ValueError, match="ordinal"):
        identity.trip_id("v", -1)
    assert build_registry().supports(TRIP_TYPE)


def test_record_derives_intervals_from_its_event_times() -> None:
    trip = _record("completed", departed_at=iso(1), arrived_at=iso(6),
                   interruptions=[[iso(2), iso(3)], [iso(4), iso(4)]])
    assert validate_trip(trip) is trip
    assert trip.interval == Interval(T0 + timedelta(hours=1), T0 + timedelta(hours=6))
    assert [(i.start.hour, i.end.hour) for i in trip.activity_intervals] == [
        (1, 2), (3, 4), (4, 6)]
    assert trip.moving_at(T0 + timedelta(hours=1, minutes=30))
    assert not trip.moving_at(T0 + timedelta(hours=2, minutes=30))
    open_trip = _record("interrupted", departed_at=iso(1), interruptions=[[iso(2), None]])
    assert open_trip.interruptions == (Interval(T0 + timedelta(hours=2), None),)
    assert [(i.start.hour, i.end.hour) for i in open_trip.activity_intervals] == [(1, 2)]
    aborted = _record("aborted", departed_at=iso(1), arrived_at=iso(3),
                      interruptions=[[iso(2), None]])
    assert [(i.start.hour, i.end.hour) for i in validate_trip(aborted).interruptions] == [(2, 3)]
    assert _record().interval is None and _record().activity_intervals == ()
    entity = Entity(**{k: getattr(trip, k) for k in ("id", "entity_type", "state", "attributes")})
    assert type(as_trip(entity)) is FleetTrip


@pytest.mark.parametrize(
    ("state", "attributes", "message"),
    [
        ("planned", {"origin_label": ""}, "invalid attributes"),
        ("planned", {"interruptions": [["x", None]]}, "invalid attributes"),
        ("boarding", {}, "not a trip state"),
        ("planned", {"ordinal": 1}, "does not recompute"),
        ("planned", {"departed_at": iso(1)}, "departed_at is set exactly"),
        ("in_progress", {}, "departed_at is set exactly"),
        ("in_progress", {"departed_at": iso(1), "arrived_at": iso(2)}, "arrived_at is set"),
        ("cancelled", {"interruptions": [[iso(1), iso(2)]]}, "never departed"),
        ("in_progress", {"departed_at": iso(1), "interruptions": [[iso(2), None]]},
         "only the last interruption"),
        ("interrupted", {"departed_at": iso(1), "interruptions": [[iso(2), None], [iso(3), None]]},
         "only the last interruption"),
        ("completed", {"departed_at": iso(2), "arrived_at": iso(1)}, "go backwards"),
    ],
)
def test_invalid_records_are_refused(state: str, attributes: dict, message: str) -> None:
    with pytest.raises(FleetTripError, match=message):
        validate_trip(_record(state, **attributes))


def test_only_trips_are_typed_as_trips() -> None:
    with pytest.raises(FleetTripError, match="is not fleet_trip"):
        as_trip(Entity(id="x", entity_type="fleet_vehicle"))


# --- lifecycle through the Engine -------------------------------------------------------


def test_start_moves_the_vehicle_after_the_trip(world: World) -> None:
    trip = world.plan()
    assert trip.state == "planned" and trip.vehicle_id == world.vehicles[0]
    assert trip.tenant_id == world.tenant and trip.assignment_id == world.assignment.id
    started = start_trip(world.engine, trip)
    assert started.state == "in_progress" and started.departed_at == T0
    assert world.vehicle().state == "in_operation"
    assert open_trips(world.store, world.vehicle()) == (started,)
    events = [(e.entity_type, e.payload["trigger"]) for e in world.store.events()
              if e.name == "entity.state_transition" and e.correlation_id == trip.id]
    assert events == [(TRIP_TYPE, "start"), ("fleet_vehicle", "depart")]


def test_a_completed_trip_releases_the_vehicle_to_its_assignment(world: World) -> None:
    trip = world.first("completed")
    assert world.vehicle().state == "assigned"
    assert trip.arrived_at > trip.departed_at
    assert validate_trip(world.trip(trip)) == trip
    assert _transitions(world.store, "fleet_vehicle")[-2:] == [
        ("depart", "assigned", "in_operation"), ("arrive", "in_operation", "assigned")]


def test_interruption_resumes_or_aborts(world: World) -> None:
    resumed = world.first("completed", interrupted=True)
    (pause,) = resumed.interruptions
    assert resumed.departed_at < pause.start < pause.end < resumed.arrived_at
    assert len(resumed.activity_intervals) == 2
    aborted = world.first("aborted", interrupted=True)
    assert aborted.interruptions[-1].end == aborted.arrived_at
    assert world.vehicle().state == "assigned"
    triggers = [t for t, _, _ in _transitions(world.store, TRIP_TYPE)]
    assert {"interrupt", "resume", "abort", "complete"} <= set(triggers)


def test_choose_is_the_dispatched_decision(world: World) -> None:
    trip = start_trip(world.engine, world.plan())
    decision = choose_trip_outcome(world.engine, trip)
    assert decision.event in TRIP_PROGRESS.candidates
    assert choose_trip_outcome(world.engine, trip) == decision
    after = advance_trip(world.engine, trip)
    assert _transitions(world.store, TRIP_TYPE)[-1][0] == decision.event
    assert after.version == trip.version + 1


def test_trip_at_correlates_an_instant_with_the_trip_of_the_vehicle(world: World) -> None:
    trip = world.first("completed")
    inside = trip.departed_at + timedelta(minutes=30)
    assert trip_at(world.store, world.tenant, world.vehicles[0], inside) == trip
    assert trip_at(world.store, world.tenant, world.vehicles[0], trip.arrived_at) is None
    assert trip_at(world.store, world.tenant, world.vehicles[1], inside) is None
    assert trips(world.store, world.tenant, assignment_id=world.assignment.id)[-1] == trip
    assert trips(world.store, "other-tenant") == ()


def test_replayed_steps_and_plans_write_nothing(world: World) -> None:
    trip = world.plan()
    started = start_trip(world.engine, trip)
    world.clock.advance()
    advanced = advance_trip(world.engine, started)
    before = world.snapshot()
    assert world.plan() == world.trip(trip)
    assert start_trip(world.engine, trip) == advanced
    assert advance_trip(world.engine, started) == advanced
    assert world.snapshot() == before
    cancelled = cancel_trip(world.engine, world.plan(1))
    before = world.snapshot()
    assert cancel_trip(world.engine, cancelled) == cancelled
    assert world.snapshot() == before


def test_a_start_interrupted_before_the_vehicle_is_completed(world: World) -> None:
    trip = world.plan()
    faults = FaultInjector()
    faults.arm("save-entity", occurrence=2)               # the vehicle's save
    save = world.engine._save_entity
    world.engine._save_entity = faults.before("save-entity", save)
    with pytest.raises(InjectedCrash):
        start_trip(world.engine, trip)
    world.engine._save_entity = save
    assert world.trip(trip).state == "in_progress" and world.vehicle().state == "assigned"
    world.clock.advance()
    advance_trip(world.engine, world.trip(trip))          # completes the departure first
    assert _transitions(world.store, "fleet_vehicle")[-1][0] in {"depart", "arrive"}
    assert ("depart", "assigned", "in_operation") in _transitions(world.store, "fleet_vehicle")


# --- sad paths -------------------------------------------------------------------------


def test_plan_preconditions(world: World) -> None:
    world.plan()
    with pytest.raises(FleetTripError, match="is another trip"):
        plan_trip(world.engine, world.assignment, ordinal=0, origin="Depot", destination="Port")
    scheduled = world.assign(1, vehicle=1, driver=1, activate=False)
    cancelled = cancel_assignment(world.engine, scheduled)
    with pytest.raises(FleetTripError, match="cancelled: no trip"):
        world.plan(0, assignment=cancelled)
    with pytest.raises(FleetTripError, match="not recorded"):
        world.plan(0, assignment=Entity(id="missing", entity_type="fleet_assignment"))
    with pytest.raises(FleetTripError, match="not recorded"):
        start_trip(world.engine, Entity(id="missing", entity_type=TRIP_TYPE))


def test_start_needs_an_active_assignment(world: World) -> None:
    scheduled = world.assign(1, vehicle=1, driver=1, activate=False)
    trip = world.plan(0, assignment=scheduled)
    before = world.snapshot()
    with pytest.raises(FleetTripError, match="not active"):
        start_trip(world.engine, trip)
    planned = world.plan(1)
    world.clock.advance()
    end_assignment(world.engine, world.assignment, world.clock.now)
    with pytest.raises(FleetTripError, match="ended, not active"):
        start_trip(world.engine, planned)
    assert world.trip(planned).state == "planned"
    assert cancel_trip(world.engine, planned).state == "cancelled"
    with pytest.raises(FleetTripError, match="was cancelled"):
        start_trip(world.engine, planned)
    assert world.snapshot()[0] == before[0] + 1


def test_one_trip_in_progress_per_vehicle_and_none_out_of_service(world: World) -> None:
    first = start_trip(world.engine, world.plan(0))
    second = world.plan(1)
    with pytest.raises(FleetTripError, match="in_operation, not assigned"):
        start_trip(world.engine, second)                    # FLEET-X3
    world.clock.advance()
    while world.trip(first).state in TRIP_OPEN_STATES:
        advance_trip(world.engine, world.trip(first))
        world.clock.advance()
    dispatch_vehicle_event(world.engine, world.vehicle(), "report_fault")
    before = world.snapshot()
    with pytest.raises(FleetTripError, match="unavailable, not assigned"):
        start_trip(world.engine, second)                    # FLEET-X4
    assert world.snapshot() == before


def test_a_started_trip_cannot_be_cancelled_and_holds_its_assignment(world: World) -> None:
    trip = start_trip(world.engine, world.plan())
    before = world.snapshot()
    with pytest.raises(TransitionNotAllowed):
        cancel_trip(world.engine, trip)
    world.clock.advance()
    with pytest.raises(FleetAssignmentError, match="FLEET-T2"):
        end_assignment(world.engine, world.assignment, world.clock.now)
    assert world.snapshot() == before
    with pytest.raises(TransitionNotAllowed):
        dispatch_vehicle_event(world.engine, world.vehicle(), "report_fault")


def test_only_an_open_trip_is_advanced(world: World) -> None:
    trip = world.plan()
    with pytest.raises(FleetTripError, match="planned, not in progress"):
        advance_trip(world.engine, trip)
    with pytest.raises(FleetTripError, match="planned, not in progress"):
        choose_trip_outcome(world.engine, trip)
    done = world.first("completed")
    with pytest.raises(FleetTripError, match="completed, not in progress"):
        advance_trip(world.engine, done)
