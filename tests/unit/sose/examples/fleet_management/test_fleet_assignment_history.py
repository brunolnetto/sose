"""Assignment history (#764): chart, interval rules, lifecycle through the Engine,
transfers, replay and temporal reconstruction.

Every state change goes through the real ``AssignmentChart`` / ``VehicleChart`` and the
real ``Engine``; no test assigns ``entity.state``.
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
from sose.examples.fleet_management import assignment_lifecycle as lifecycle
from sose.examples.fleet_management.assignment import (
    ASSIGNMENT_TYPE,
    FleetAssignment,
    FleetAssignmentError,
    Interval,
    active_assignment,
    as_assignment,
    assignment_open,
    assignments,
    effective_at,
    history,
    parse_instant,
    validate_assignment,
)
from sose.examples.fleet_management.assignment_lifecycle import (
    activate_assignment,
    cancel_assignment,
    create_assignment,
    dispatch_vehicle_event,
    dispatch_vehicle_triage,
    end_assignment,
    transfer_assignment,
)
from sose.examples.fleet_management.entities import build_registry
from sose.examples.fleet_management.factories import fixture_population, persist_population
from sose.examples.fleet_management.identity import assignment_id
from sose.examples.fleet_management.lifecycle import FleetLifecycleError
from sose.examples.fleet_management.statecharts import (
    ASSIGNMENT_EVENTS,
    ASSIGNMENT_FINAL_STATES,
    ASSIGNMENT_INITIAL_STATE,
    ASSIGNMENT_STATES,
    AssignmentChart,
)
from sose.persistence.memory import MemoryPersistence
from sose.statecharts.topology import graph_from_statechart

DOC = Path(__file__).parents[5] / "docs/examples/fleet-management/assignment-history.md"
OWNER = "fleet-assignment-history"
HOUR = timedelta(hours=1)
T0 = datetime.fromisoformat("2026-01-05T00:00:00+00:00")


class World:
    """One tenant with two fleets' worth of vehicles and drivers, on a real Engine."""

    def __init__(self, seed: int = 764, tenants: int = 1) -> None:
        config, population = fixture_population(seed, tenants=tenants, vehicles_per_fleet=2)
        self.store = MemoryPersistence()
        persist_population(self.store, population, config.start_at)
        assert config.start_at == T0
        self.clock = SimulationClock(now=T0, step=HOUR)
        context = SimulationContext(clock=self.clock, random=CounterRandomSource(config.seed),
                                    scheduler=Scheduler())
        self.engine = Engine(context=context, registry=build_registry(),
                             persistence=self.store, owner_id=OWNER)
        self.tenants = population.tenants
        self.tenant = population.tenants[0].tenant.entity_id
        self.vehicles = [v.entity_id for v in population.tenants[0].vehicles]
        self.drivers = [d.entity_id for d in population.tenants[0].drivers]

    def at(self, hours: float) -> datetime:
        return T0 + timedelta(hours=hours)

    def advance_to(self, hours: float) -> None:
        self.clock.tick += 1
        self.clock.now = self.at(hours)

    def vehicle(self, index: int = 0) -> Entity:
        return self.store.entity("fleet_vehicle", self.vehicles[index])

    def create(self, ordinal: int, vehicle: int = 0, driver: int = 0, start: float = 0,
               **kwargs) -> FleetAssignment:
        return create_assignment(self.engine, tenant=self.tenant, ordinal=ordinal,
                                 vehicle_id=self.vehicles[vehicle],
                                 driver_id=self.drivers[driver], valid_from=self.at(start),
                                 **kwargs)

    def start(self, ordinal: int, vehicle: int = 0, driver: int = 0, start: float = 0
              ) -> FleetAssignment:
        return activate_assignment(self.engine, self.create(ordinal, vehicle, driver, start))

    def transitions(self, entity_type: str | None = None) -> list[tuple[str, str, str]]:
        return [(e.payload["trigger"], e.payload["from_state"], e.payload["to_state"])
                for e in self.store.events() if e.name == "entity.state_transition"
                and entity_type in (None, e.entity_type)]

    def snapshot(self) -> tuple[int, int]:
        return len(self.store.entities()), len(self.store.events())


@pytest.fixture
def world() -> World:
    return World()


def _chart(state: str = ASSIGNMENT_INITIAL_STATE, valid_from: str = T0.isoformat()
           ) -> AssignmentChart:
    entity = Entity(id="a", entity_type=ASSIGNMENT_TYPE, state=state,
                    attributes={"valid_from": valid_from, "valid_to": None})
    return AssignmentChart(model=entity)


def _edges() -> set[tuple[str, str, str]]:
    graph = graph_from_statechart(_chart())
    return {(edge.event, edge.source, *edge.targets) for edge in graph.edges}


# --- chart and documentation ----------------------------------------------------------


def test_chart_states_events_and_finals() -> None:
    chart = _chart()
    assert {state.id for state in chart.states} == set(ASSIGNMENT_STATES)
    assert {state.id for state in chart.final_states} == ASSIGNMENT_FINAL_STATES
    assert chart.current_state_value == ASSIGNMENT_INITIAL_STATE
    assert all(not state.states and not state.parallel for state in chart.states)
    assert {event for event, _, _ in _edges()} == set(ASSIGNMENT_EVENTS)
    assert not [edge for edge in _edges() if edge[1] in ASSIGNMENT_FINAL_STATES]


def test_documented_transition_table_is_the_chart_topology() -> None:
    rows = re.findall(r"^\| `(\w+)` \| `(\w+)` \| `(\w+)` \|", DOC.read_text(), re.MULTILINE)
    assert set(rows) == _edges()
    assert len(rows) == len(_edges())


def test_end_guard_is_fleet_t1_and_writes_valid_to_once() -> None:
    chart = _chart("active")
    for bad in (None, T0.isoformat(), (T0 - HOUR).isoformat()):
        with pytest.raises(TransitionNotAllowed):
            chart.send("end", valid_to=bad)
    assert chart.model.attributes["valid_to"] is None
    chart.send("end", valid_to=(T0 + HOUR).isoformat())
    assert chart.model.state == "ended"
    assert chart.model.attributes["valid_to"] == (T0 + HOUR).isoformat()
    with pytest.raises(TransitionNotAllowed):
        chart.send("end", valid_to=(T0 + 2 * HOUR).isoformat())


@pytest.mark.parametrize(("state", "event"), [("active", "cancel"), ("scheduled", "end"),
                                              ("cancelled", "activate"), ("ended", "cancel")])
def test_illegal_events_raise(state: str, event: str) -> None:
    with pytest.raises(TransitionNotAllowed):
        _chart(state).send(event, valid_to=(T0 + HOUR).isoformat())


# --- intervals --------------------------------------------------------------------------


@pytest.mark.parametrize(("a", "b", "overlap"), [
    ((0, 2), (2, 4), False),        # coincident boundary
    ((2, 4), (0, 2), False),
    ((0, 2), (1, 3), True),
    ((0, 4), (1, 2), True),         # containment
    ((0, None), (5, 6), True),      # open interval reaches every later instant
    ((0, None), (5, None), True),
    ((3, None), (0, 3), False),     # open interval starting at a closed end
    ((3, None), (0, 4), True),
])
def test_half_open_overlap(a, b, overlap: bool) -> None:
    def interval(bounds):
        return Interval(T0 + bounds[0] * HOUR,
                        None if bounds[1] is None else T0 + bounds[1] * HOUR)
    assert interval(a).overlaps(interval(b)) is overlap
    assert interval(b).overlaps(interval(a)) is overlap


def test_interval_contains_its_start_not_its_end() -> None:
    closed, open_ = Interval(T0, T0 + HOUR), Interval(T0)
    assert closed.contains(T0) and not closed.contains(T0 + HOUR)
    assert not closed.contains(T0 - HOUR)
    assert open_.contains(T0 + 1000 * HOUR)


def test_parse_instant_requires_an_aware_iso_instant() -> None:
    assert parse_instant(T0.isoformat()) == T0
    assert parse_instant("2026-01-05T00:00:00") is None
    assert parse_instant("not a time") is None
    assert parse_instant(5) is None


# --- record validation ------------------------------------------------------------------


def _record(**changes) -> Entity:
    attributes = {"tenant_id": "t", "ordinal": 0, "vehicle_id": "v", "driver_id": "d",
                  "valid_from": T0.isoformat(), "valid_to": None}
    state = changes.pop("state", "scheduled")
    attributes.update(changes)
    return Entity(id=assignment_id("t", attributes["ordinal"]), entity_type=ASSIGNMENT_TYPE,
                  state=state, attributes=attributes, created_at=T0, updated_at=T0)


def test_validate_assignment_accepts_a_record_and_types_it() -> None:
    typed = validate_assignment(_record())
    assert isinstance(typed, FleetAssignment)
    assert as_assignment(typed) is typed
    assert typed.transferred_from is None
    ended = validate_assignment(_record(state="ended", valid_to=(T0 + HOUR).isoformat()))
    assert ended.interval == Interval(T0, T0 + HOUR)


@pytest.mark.parametrize(("changes", "message"), [
    ({"state": "paused"}, "not an assignment state"),
    ({"valid_to": (T0 + HOUR).isoformat()}, "exactly when"),
    ({"state": "ended"}, "exactly when"),
    ({"state": "ended", "valid_to": T0.isoformat()}, "FLEET-T1"),
    ({"valid_from": "2026-01-05T00:00:00"}, "invalid attributes"),
    ({"plate": "ABC1D23"}, "unknown attributes"),
])
def test_validate_assignment_refuses_bad_records(changes: dict, message: str) -> None:
    with pytest.raises(FleetAssignmentError, match=message):
        validate_assignment(_record(**changes))


def test_validate_assignment_recomputes_the_identity() -> None:
    record = _record()
    record.id = assignment_id("t", 9)
    with pytest.raises(FleetAssignmentError, match="recompute"):
        validate_assignment(record)
    with pytest.raises(FleetAssignmentError, match="not fleet_assignment"):
        as_assignment(Entity(id="v", entity_type="fleet_vehicle"))


# --- creation and exclusivity (ASG-1, ASG-2) -------------------------------------------


def test_create_records_a_scheduled_assignment_and_is_idempotent(world: World) -> None:
    created = world.create(0, start=2)
    assert created.state == "scheduled" and created.valid_to is None
    assert created.id == assignment_id(world.tenant, 0)
    assert created.created_at == T0  # recorded now, effective later
    before = world.snapshot()
    assert world.create(0, start=2).id == created.id
    assert world.snapshot() == before
    with pytest.raises(FleetAssignmentError, match="another assignment"):
        world.create(0, start=3)


def test_vehicle_exclusivity_fleet_x1(world: World) -> None:
    world.create(0, vehicle=0, driver=0, start=0)
    with pytest.raises(FleetAssignmentError, match="overlaps"):
        world.create(1, vehicle=0, driver=1, start=5)  # the open interval blocks it
    assert len(assignments(world.store, world.tenant)) == 1


def test_driver_exclusivity_fleet_x2(world: World) -> None:
    world.create(0, vehicle=0, driver=0, start=0)
    with pytest.raises(FleetAssignmentError, match="overlaps"):
        world.create(1, vehicle=1, driver=0, start=1)


def test_coincident_boundary_is_not_an_overlap(world: World) -> None:
    first = world.start(0, vehicle=0, driver=0, start=0)
    world.advance_to(4)
    end_assignment(world.engine, first, world.at(3))
    with pytest.raises(FleetAssignmentError, match="overlaps"):
        world.create(1, vehicle=0, driver=1, start=2.5)
    second = world.create(1, vehicle=0, driver=1, start=3)
    third = world.create(2, vehicle=1, driver=0, start=3)
    assert second.state == third.state == "scheduled"


def test_a_cancelled_assignment_occupies_no_interval(world: World) -> None:
    planned = world.create(0, start=2)
    cancel_assignment(world.engine, planned)
    assert world.create(1, start=2).state == "scheduled"


def test_parties_belong_to_the_tenant_and_exist(world: World) -> None:
    other = World(tenants=2)
    foreign_vehicle = other.tenants[1].vehicles[0].entity_id
    with pytest.raises(FleetAssignmentError, match="not an entity of tenant"):
        create_assignment(other.engine, tenant=other.tenant, ordinal=0,
                          vehicle_id=foreign_vehicle, driver_id=other.drivers[0],
                          valid_from=T0)
    with pytest.raises(FleetAssignmentError, match="does not exist yet"):
        world.create(0, start=-1)
    assert assignments(world.store, world.tenant) == ()


def test_a_retired_vehicle_cannot_be_assigned(world: World) -> None:
    dispatch_vehicle_event(world.engine, world.vehicle(), "decommission")
    with pytest.raises(FleetAssignmentError, match="retired"):
        world.create(0)


# --- activation, end, cancellation through the Engine -----------------------------------


def test_activation_assigns_the_vehicle_then_the_assignment(world: World) -> None:
    active = world.start(0)
    assert active.state == "active"
    assert world.vehicle().state == "assigned"
    assert assignment_open(world.store, world.vehicle())
    assert active_assignment(world.store, world.vehicle()).id == active.id
    assert world.transitions() == [("assign", "available", "assigned"),
                                   ("activate", "scheduled", "active")]


def test_activation_waits_for_valid_from(world: World) -> None:
    planned = world.create(0, start=2)
    with pytest.raises(FleetAssignmentError, match="starts at"):
        activate_assignment(world.engine, planned)
    world.advance_to(2)
    assert activate_assignment(world.engine, planned).state == "active"


def test_activation_of_an_unavailable_vehicle_is_refused_by_the_vehicle_chart(world: World
                                                                              ) -> None:
    dispatch_vehicle_event(world.engine, world.vehicle(), "report_fault")
    planned = world.create(0)
    before = world.snapshot()
    with pytest.raises(TransitionNotAllowed):
        activate_assignment(world.engine, planned)
    assert world.snapshot() == before
    assert world.store.entity(ASSIGNMENT_TYPE, planned.id).state == "scheduled"
    assert cancel_assignment(world.engine, planned).state == "cancelled"


def test_only_a_scheduled_assignment_activates(world: World) -> None:
    planned = world.create(0)
    cancel_assignment(world.engine, planned)
    with pytest.raises(FleetAssignmentError, match="cancelled, not scheduled"):
        activate_assignment(world.engine, planned)
    assert world.vehicle().state == "available"
    with pytest.raises(FleetAssignmentError, match="not recorded"):
        activate_assignment(world.engine, Entity(id="missing", entity_type=ASSIGNMENT_TYPE))


def test_end_sets_valid_to_and_releases_the_vehicle(world: World) -> None:
    active = world.start(0)
    world.advance_to(5)
    ended = end_assignment(world.engine, active, world.at(4))  # recorded late
    assert ended.state == "ended" and ended.valid_to == world.at(4)
    assert world.vehicle().state == "available"
    assert not assignment_open(world.store, world.vehicle())
    assert world.transitions()[-2:] == [("end", "active", "ended"),
                                        ("release", "assigned", "available")]


def test_end_is_refused_in_the_future_before_the_start_and_during_a_trip(world: World
                                                                         ) -> None:
    active = world.start(0)
    world.advance_to(2)
    with pytest.raises(FleetAssignmentError, match="future"):
        end_assignment(world.engine, active, world.at(3))
    with pytest.raises(TransitionNotAllowed):  # FLEET-T1, the chart's guard
        end_assignment(world.engine, active, world.at(0))
    dispatch_vehicle_event(world.engine, world.vehicle(), "depart", trip_in_progress=True)
    with pytest.raises(FleetAssignmentError, match="FLEET-T2"):
        end_assignment(world.engine, active, world.at(2))
    dispatch_vehicle_event(world.engine, world.vehicle(), "arrive")
    assert end_assignment(world.engine, active, world.at(2)).state == "ended"


def test_ending_while_out_of_service_keeps_the_vehicle_out_of_service(world: World) -> None:
    active = world.start(0)
    world.advance_to(1)
    dispatch_vehicle_event(world.engine, world.vehicle(), "schedule_maintenance")
    world.advance_to(2)
    end_assignment(world.engine, active, world.at(2))
    assert world.vehicle().state == "under_maintenance"
    world.advance_to(3)
    dispatch_vehicle_event(world.engine, world.vehicle(), "maintenance_completed")
    assert world.vehicle().state == "available"  # VEH-5 with the assignment closed


def test_an_out_of_service_vehicle_keeps_its_open_assignment(world: World) -> None:
    world.start(0)
    dispatch_vehicle_event(world.engine, world.vehicle(), "report_fault")
    decision = dispatch_vehicle_triage(world.engine, world.vehicle())
    assert decision.event in {"clear_fault", "request_maintenance"}  # write_off is guarded
    if decision.event == "request_maintenance":
        dispatch_vehicle_event(world.engine, world.vehicle(), "maintenance_completed")
    assert world.vehicle().state == "assigned"


def test_vehicle_seam_refuses_assignment_events_and_carries_assignment_open(world: World
                                                                            ) -> None:
    for event in ("assign", "release"):
        with pytest.raises(FleetLifecycleError, match="assignment lifecycle"):
            dispatch_vehicle_event(world.engine, world.vehicle(), event)
    world.start(0)
    with pytest.raises(TransitionNotAllowed):  # VEH-2: no retirement with an open assignment
        dispatch_vehicle_event(world.engine, world.vehicle(), "decommission")


def test_cancel_is_only_for_a_scheduled_assignment(world: World) -> None:
    active = world.start(0)
    with pytest.raises(TransitionNotAllowed):
        cancel_assignment(world.engine, active)
    assert world.store.entity(ASSIGNMENT_TYPE, active.id).state == "active"


# --- replay and retry -----------------------------------------------------------------


def _script(world: World) -> None:
    first = world.start(0, vehicle=0, driver=0)
    world.advance_to(2)
    second = transfer_assignment(world.engine, first, at=world.at(2), ordinal=1,
                                 driver_id=world.drivers[1])
    world.advance_to(3)
    end_assignment(world.engine, second, world.at(3))
    cancel_assignment(world.engine, world.create(2, vehicle=1, driver=0, start=5))


def test_replaying_a_whole_history_adds_nothing(world: World) -> None:
    _script(world)
    before = world.snapshot()
    events = [event.event_id for event in world.store.events()]
    _script(world)
    assert world.snapshot() == before
    assert [event.event_id for event in world.store.events()] == events


def test_replaying_an_end_with_another_instant_is_refused(world: World) -> None:
    active = world.start(0)
    world.advance_to(3)
    end_assignment(world.engine, active, world.at(2))
    with pytest.raises(FleetAssignmentError, match="already ended"):
        end_assignment(world.engine, active, world.at(3))


def test_the_same_history_is_bit_identical_across_runs() -> None:
    first, second = World(), World()
    _script(first)
    _script(second)
    assert [e.event_id for e in first.store.events()] == [
        e.event_id for e in second.store.events()]


def _crash_on(world: World, monkeypatch, call: int) -> None:
    dispatch = world.engine.dispatch
    calls = {"n": 0}

    def crashing(command, *, once=False):
        calls["n"] += 1
        if calls["n"] == call:
            raise RuntimeError("crash between the two transactions")
        return dispatch(command, once=once)

    monkeypatch.setattr(world.engine, "dispatch", crashing)


def test_retry_completes_an_activation_interrupted_after_the_vehicle(world: World,
                                                                     monkeypatch) -> None:
    planned = world.create(0)
    _crash_on(world, monkeypatch, call=2)
    with pytest.raises(RuntimeError):
        activate_assignment(world.engine, planned)
    assert world.vehicle().state == "assigned"
    assert world.store.entity(ASSIGNMENT_TYPE, planned.id).state == "scheduled"
    assert activate_assignment(world.engine, planned).state == "active"
    assert world.transitions() == [("assign", "available", "assigned"),
                                   ("activate", "scheduled", "active")]


def test_retry_completes_an_end_interrupted_before_the_release(world: World,
                                                               monkeypatch) -> None:
    active = world.start(0)
    world.advance_to(1)
    _crash_on(world, monkeypatch, call=2)
    with pytest.raises(RuntimeError):
        end_assignment(world.engine, active, world.at(1))
    assert world.vehicle().state == "assigned"
    end_assignment(world.engine, active, world.at(1))
    assert world.vehicle().state == "available"
    assert [t for t in world.transitions() if t[0] == "release"] == [
        ("release", "assigned", "available")]


# --- transfers ------------------------------------------------------------------------


def test_driver_handover_keeps_the_vehicle_assigned(world: World) -> None:
    first = world.start(0, vehicle=0, driver=0)
    world.advance_to(2)
    second = transfer_assignment(world.engine, first, at=world.at(2), ordinal=1,
                                 driver_id=world.drivers[1])
    assert second.state == "active" and second.transferred_from == first.id
    assert second.tenant_id == first.tenant_id == world.tenant
    assert world.vehicle().state == "assigned"
    assert world.transitions("fleet_vehicle") == [("assign", "available", "assigned")]
    stored_first = world.store.entity(ASSIGNMENT_TYPE, first.id)
    assert (stored_first.state, stored_first.attributes["valid_to"]) == (
        "ended", world.at(2).isoformat())
    assert stored_first.attributes["driver_id"] == world.drivers[0]


def test_vehicle_transfer_releases_one_and_assigns_the_other(world: World) -> None:
    first = world.start(0, vehicle=0, driver=0)
    world.advance_to(1)
    second = transfer_assignment(world.engine, first, at=world.at(1), ordinal=1,
                                 vehicle_id=world.vehicles[1])
    assert (world.vehicle(0).state, world.vehicle(1).state) == ("available", "assigned")
    assert second.driver_id == first.driver_id
    assert [f.vehicle_id for f in effective_at(world.store, world.tenant, world.at(0.5))] == [
        world.vehicles[0]]
    assert [f.vehicle_id for f in effective_at(world.store, world.tenant, world.at(1))] == [
        world.vehicles[1]]


def test_transfer_refusals_write_nothing(world: World) -> None:
    first = world.start(0, vehicle=0, driver=0)
    dispatch_vehicle_event(world.engine, world.vehicle(1), "report_fault")
    world.advance_to(1)
    before = world.snapshot()
    with pytest.raises(FleetAssignmentError, match="changes the vehicle or the driver"):
        transfer_assignment(world.engine, first, at=world.at(1), ordinal=1)
    with pytest.raises(FleetAssignmentError, match="not available"):
        transfer_assignment(world.engine, first, at=world.at(1), ordinal=1,
                            vehicle_id=world.vehicles[1])
    assert world.snapshot() == before


def test_transfer_never_crosses_tenants() -> None:
    world = World(tenants=2)
    first = world.start(0)
    foreign_driver = world.tenants[1].drivers[0].entity_id
    world.advance_to(1)
    with pytest.raises(FleetAssignmentError, match="not an entity of tenant"):
        transfer_assignment(world.engine, first, at=world.at(1), ordinal=1,
                            driver_id=foreign_driver)
    other_tenant = world.tenants[1].tenant.entity_id
    assert assignments(world.store, other_tenant) == ()


def test_retry_completes_an_interrupted_transfer(world: World) -> None:
    first = world.start(0, vehicle=0, driver=0)
    world.advance_to(1)
    end_assignment(world.engine, first, world.at(1), handover=True)  # crashed here
    second = transfer_assignment(world.engine, first, at=world.at(1), ordinal=1,
                                 driver_id=world.drivers[1])
    assert second.state == "active" and world.vehicle().state == "assigned"
    end_assignment(world.engine, first, world.at(1))  # a stray replay releases nothing
    assert world.vehicle().state == "assigned"


@pytest.mark.parametrize(("source", "start", "kwargs", "message"), [
    ("missing", 1, {}, "unknown"),
    (None, 2, {}, "starts when its source ended"),
    (None, 1, {"vehicle": 1, "driver": 1}, "keeps the vehicle or the driver"),
])
def test_transfer_predecessor_rules(world: World, source, start, kwargs, message) -> None:
    first = world.start(0)
    world.advance_to(3)
    end_assignment(world.engine, first, world.at(1))
    with pytest.raises(FleetAssignmentError, match=message):
        world.create(1, start=start, transferred_from=source or first.id,
                     **{"vehicle": 0, "driver": 1, **kwargs})


def test_transfer_from_an_active_assignment_is_refused(world: World) -> None:
    first = world.start(0, vehicle=0, driver=0)
    with pytest.raises(FleetAssignmentError, match="starts when its source ended"):
        world.create(1, vehicle=1, driver=1, start=1, transferred_from=first.id)


# --- temporal reconstruction ------------------------------------------------------------


def test_history_is_reconstructed_at_every_recording_instant(world: World) -> None:
    _script(world)
    tenant = world.tenant
    at_start = history(world.store, tenant, known_at=world.at(0))
    assert [(f.state, f.valid_to) for f in at_start] == [("active", None)]
    at_two = history(world.store, tenant, known_at=world.at(2))
    assert [(f.state, f.valid_to, f.transferred_from) for f in at_two] == [
        ("ended", world.at(2), None), ("active", None, at_two[0].assignment_id)]
    now = history(world.store, tenant)
    assert [f.state for f in now] == ["ended", "ended", "cancelled"]
    assert now[2].closed_at == world.at(3) and now[2].activated_at is None
    assert history(world.store, tenant, known_at=world.at(-1)) == ()


def test_history_is_never_rewritten_by_later_changes(world: World) -> None:
    first = world.start(0)
    world.advance_to(1)
    known = history(world.store, world.tenant, known_at=world.at(1))
    world.advance_to(5)
    end_assignment(world.engine, first, world.at(4))
    world.start(1, driver=1, start=4)
    assert history(world.store, world.tenant, known_at=world.at(1)) == known


def test_late_recording_keeps_effective_and_recording_time_apart(world: World) -> None:
    world.advance_to(6)
    late = world.start(0, start=2)  # happened at 2, recorded at 6
    fact = history(world.store, world.tenant)[0]
    assert (fact.valid_from, fact.recorded_at, fact.activated_at) == (
        world.at(2), world.at(6), world.at(6))
    assert effective_at(world.store, world.tenant, world.at(3), known_at=world.at(5)) == ()
    assert [f.assignment_id for f in effective_at(world.store, world.tenant, world.at(3))] == [
        late.id]


def test_history_filters_by_vehicle_and_driver(world: World) -> None:
    _script(world)
    by_driver = history(world.store, world.tenant, driver_id=world.drivers[1])
    assert [f.driver_id for f in by_driver] == [world.drivers[1]]
    by_vehicle = history(world.store, world.tenant, vehicle_id=world.vehicles[1])
    assert [f.state for f in by_vehicle] == ["cancelled"]
    assert by_driver[0].interval == Interval(world.at(2), world.at(3))
    assert effective_at(world.store, world.tenant, world.at(3)) == ()


def test_every_stored_assignment_validates(world: World) -> None:
    _script(world)
    for record in assignments(world.store, world.tenant):
        validate_assignment(record)
    assert lifecycle.ASSIGNMENT_VEHICLE_EVENTS == {"assign", "release"}


def test_the_registry_runs_the_assignment_chart_and_the_identity_is_tenant_scoped() -> None:
    assert build_registry().supports(ASSIGNMENT_TYPE)
    assert assignment_id("t", 0) != assignment_id("u", 0) != assignment_id("t", 1)
    with pytest.raises(ValueError, match="ordinal"):
        assignment_id("t", -1)
