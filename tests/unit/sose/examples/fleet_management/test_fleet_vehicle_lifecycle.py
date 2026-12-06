"""Vehicle lifecycle StateChart (#765): topology, guards, invariants and sampled triage.

Every test uses the real ``VehicleChart`` (``python-statemachine``), the topology the
``StateChartFactory`` extracts from it and the real ``Engine`` decision API.
"""

from __future__ import annotations

import random
import re
from datetime import timedelta
from pathlib import Path

import pytest
from statemachine.exceptions import TransitionNotAllowed

from sose.core.clock import SimulationClock
from sose.core.context import SimulationContext
from sose.core.engine import Engine
from sose.core.randomness import CounterRandomSource
from sose.core.scheduler import Scheduler
from sose.domain.entity import Entity
from sose.examples.fleet_management import vocabulary
from sose.examples.fleet_management.entities import build_registry
from sose.examples.fleet_management.factories import fixture_population, persist_population
from sose.examples.fleet_management.lifecycle import (
    FleetLifecycleError,
    choose_triage,
    dispatch_event,
    dispatch_triage,
    lifecycle_kwargs,
    triage_scope,
)
from sose.examples.fleet_management.statecharts import (
    DETERMINISTIC_EVENTS,
    FAULT_TRIAGE,
    FINAL_STATES,
    IN_SERVICE,
    INITIAL_STATE,
    OUT_OF_SERVICE,
    TRIAGE_EVENTS,
    TRIAGE_WEIGHTS,
    VEHICLE_STATES,
    VehicleChart,
    write_off_weight,
)
from sose.persistence.memory import MemoryPersistence
from sose.probability.graph import NoProbabilisticTransition
from sose.probability.policy import TransitionEvaluation
from sose.statecharts.topology import graph_from_statechart, policy_from_statechart
from sose.workload.decisions import require_declared_weights

DOC = Path(__file__).parents[5] / "docs/examples/fleet-management/vehicle-lifecycle.md"
OWNER = "fleet-vehicle-lifecycle"


def _chart(state: str = INITIAL_STATE, odometer: int = 0) -> VehicleChart:
    vehicle = Entity(id="v", entity_type="fleet_vehicle", state=state,
                     attributes={"initial_odometer_km": odometer})
    return VehicleChart(model=vehicle)


def _edges() -> set[tuple[str, str, str]]:
    graph = graph_from_statechart(_chart())
    return {(edge.event, edge.source, *edge.targets) for edge in graph.edges}


def _enabled(state: str, **kwargs: bool) -> set[str]:
    return {event.id for event in _chart(state).enabled_events(**lifecycle_kwargs(**kwargs))}


def _runtime(seed: int = 765, **population: int):
    config, generated = fixture_population(seed, tenants=1, vehicles_per_fleet=2, **population)
    persistence = MemoryPersistence()
    persist_population(persistence, generated, config.start_at)
    context = SimulationContext(
        clock=SimulationClock(now=config.start_at, step=timedelta(hours=1)),
        random=CounterRandomSource(config.seed),
        scheduler=Scheduler(),
    )
    engine = Engine(context=context, registry=build_registry(), persistence=persistence,
                    owner_id=OWNER)
    vehicle_id = generated.tenants[0].vehicles[0].entity_id
    return persistence, engine, vehicle_id


def _vehicle(persistence, vehicle_id: str) -> Entity:
    return persistence.entity("fleet_vehicle", vehicle_id)


def _transitions(persistence) -> list[tuple[str, str, str]]:
    return [(e.payload["trigger"], e.payload["from_state"], e.payload["to_state"])
            for e in persistence.events() if e.name == "entity.state_transition"]


def _with_state(persistence, vehicle_id: str, state: str, odometer: int | None = None) -> Entity:
    """Seed a stored vehicle in ``state``: test setup, not lifecycle history."""
    vehicle = _vehicle(persistence, vehicle_id)
    vehicle.state = state
    if odometer is not None:
        vehicle.attributes["initial_odometer_km"] = odometer
    with persistence.transaction() as uow:
        uow.save_entity(vehicle)
    return _vehicle(persistence, vehicle_id)


# --- topology and documentation ----------------------------------------------------


def test_states_partition_into_service_classes() -> None:
    chart_states = {state.id for state in _chart().states}
    assert chart_states == set(VEHICLE_STATES)
    assert IN_SERVICE | OUT_OF_SERVICE | FINAL_STATES == chart_states
    assert not (IN_SERVICE & OUT_OF_SERVICE) and not (FINAL_STATES & (IN_SERVICE | OUT_OF_SERVICE))
    assert {state.id for state in _chart().final_states} == FINAL_STATES
    assert _chart().current_state_value == INITIAL_STATE == "available"


def test_veh1_the_chart_is_flat() -> None:
    chart = _chart()
    assert all(not state.states and not state.parallel for state in chart.states)
    assert list(chart.configuration_values) == [INITIAL_STATE]


def test_every_event_is_either_sampled_or_deterministic() -> None:
    events = {event for event, _, _ in _edges()}
    assert events == set(DETERMINISTIC_EVENTS) | set(TRIAGE_EVENTS)
    assert not set(DETERMINISTIC_EVENTS) & set(TRIAGE_EVENTS)
    policy = policy_from_statechart(_chart())
    assert policy.strict
    assert set(policy.excluded_events) == set(DETERMINISTIC_EVENTS)
    assert set(policy.events) == set(TRIAGE_EVENTS) == set(TRIAGE_WEIGHTS)


def test_documented_transition_table_is_the_chart_topology() -> None:
    rows = re.findall(r"^\| `(\w+)` \| `(\w+)` \| `(\w+)` \|", DOC.read_text(), re.MULTILINE)
    assert set(rows) == _edges()
    assert len(rows) == len(_edges())
    kinds = dict(re.findall(r"^\| `(\w+)` \|[^|]+\|[^|]+\|[^|]+\| (\w+) \|", DOC.read_text(),
                            re.MULTILINE))
    assert {event for event, kind in kinds.items() if kind == "sampled"} == set(TRIAGE_EVENTS)
    assert {event for event, kind in kinds.items() if kind == "deterministic"} == set(
        DETERMINISTIC_EVENTS
    )


# --- invariants (vehicle-lifecycle.md, section 3) ----------------------------------


def test_veh2_retired_is_final_and_never_reached_with_an_open_assignment() -> None:
    edges = _edges()
    assert not [edge for edge in edges if edge[1] == "retired"]
    assert {(event, source) for event, source, target in edges if target == "retired"} == {
        ("decommission", "available"), ("write_off", "unavailable"),
    }
    assert "decommission" not in _enabled("available", assignment_open=True)
    assert "write_off" not in _enabled("unavailable", assignment_open=True)


def test_veh3_a_trip_runs_only_under_an_assignment_and_in_service() -> None:
    edges = _edges()
    assert {(e, s) for e, s, t in edges if t == "in_operation"} == {("depart", "assigned")}
    assert {(e, t) for e, s, t in edges if s == "in_operation"} == {("arrive", "assigned")}
    assert _enabled("in_operation") == {"arrive"}
    assert _enabled("in_operation", trip_in_progress=True) == set()
    for state in OUT_OF_SERVICE:
        assert "depart" not in _enabled(state, assignment_open=True, trip_in_progress=True)


def test_veh4_only_an_available_vehicle_starts_an_assignment() -> None:
    assert {s for e, s, _ in _edges() if e == "assign"} == {"available"}
    assert "assign" not in _enabled("available")
    assert "assign" in _enabled("available", assignment_open=True)


def test_veh5_return_to_service_follows_the_open_assignment() -> None:
    for event, state in (("clear_fault", "unavailable"),
                         ("maintenance_completed", "under_maintenance")):
        for assignment_open, target in ((True, "assigned"), (False, "available")):
            chart = _chart(state)
            chart.send(event, **lifecycle_kwargs(assignment_open=assignment_open))
            assert chart.current_state_value == target


@pytest.mark.parametrize(
    ("state", "kwargs", "expected"),
    [
        ("available", {}, {"report_fault", "schedule_maintenance", "decommission"}),
        ("available", {"assignment_open": True},
         {"assign", "report_fault", "schedule_maintenance"}),
        ("assigned", {}, {"release", "report_fault", "schedule_maintenance"}),
        ("assigned", {"assignment_open": True, "trip_in_progress": True},
         {"depart", "report_fault", "schedule_maintenance"}),
        ("unavailable", {}, {"clear_fault", "request_maintenance", "write_off"}),
        ("unavailable", {"assignment_open": True}, {"clear_fault", "request_maintenance"}),
        ("under_maintenance", {}, {"maintenance_completed"}),
    ],
)
def test_guards_select_the_enabled_events(state: str, kwargs: dict, expected: set) -> None:
    assert _enabled(state, **kwargs) == expected


def test_an_illegal_event_raises_instead_of_being_ignored() -> None:
    chart = _chart("in_operation")
    with pytest.raises(TransitionNotAllowed):
        chart.send("report_fault")
    with pytest.raises(TransitionNotAllowed):
        _chart().send("assign")  # guard refuses: no open assignment
    assert chart.current_state_value == "in_operation"


# --- weights -------------------------------------------------------------------------


def _evaluation(odometer: int) -> TransitionEvaluation:
    vehicle = Entity(id="v", entity_type="fleet_vehicle",
                     attributes={"initial_odometer_km": odometer})
    return TransitionEvaluation(event="write_off", configuration=None, edges=(),  # type: ignore[arg-type]
                                entity=vehicle, context=None)  # type: ignore[arg-type]


def test_write_off_weight_grows_with_the_initial_odometer_and_is_bounded() -> None:
    top = vocabulary.MAX_INITIAL_ODOMETER_KM
    assert write_off_weight(_evaluation(0)) == pytest.approx(0.02)
    assert write_off_weight(_evaluation(top // 2)) == pytest.approx(0.06)
    assert write_off_weight(_evaluation(top)) == pytest.approx(0.10)
    assert write_off_weight(_evaluation(top * 3)) == pytest.approx(0.10)


def test_fault_triage_is_a_valid_workload_decision_point() -> None:
    assert FAULT_TRIAGE.candidates == frozenset(TRIAGE_EVENTS)
    assert not FAULT_TRIAGE.always_enabled  # write_off is guarded
    require_declared_weights(VehicleChart, FAULT_TRIAGE)


# --- Engine decisions ------------------------------------------------------------------


@pytest.mark.parametrize("state", sorted(set(VEHICLE_STATES) - {"unavailable", "retired"}))
def test_no_decision_is_sampled_outside_triage(state: str) -> None:
    persistence, engine, vehicle_id = _runtime()
    vehicle = _with_state(persistence, vehicle_id, state)
    for kwargs in ({}, {"assignment_open": True, "trip_in_progress": True}):
        with pytest.raises(NoProbabilisticTransition):
            engine.choose_transition(vehicle, event_kwargs=lifecycle_kwargs(**kwargs))


@pytest.mark.parametrize(
    ("assignment_open", "odometer", "expected"),
    [
        (False, 0, {"clear_fault": 0.55 / 0.97, "request_maintenance": 0.40 / 0.97,
                    "write_off": 0.02 / 0.97}),
        (False, vocabulary.MAX_INITIAL_ODOMETER_KM,
         {"clear_fault": 0.55 / 1.05, "request_maintenance": 0.40 / 1.05,
          "write_off": 0.10 / 1.05}),
        (True, 0, {"clear_fault": 0.55 / 0.95, "request_maintenance": 0.40 / 0.95}),
    ],
)
def test_triage_normalizes_weights_after_the_guards(assignment_open, odometer, expected) -> None:
    persistence, engine, vehicle_id = _runtime()
    vehicle = _with_state(persistence, vehicle_id, "unavailable", odometer)
    seen: dict[str, float] = {}
    for visit in range(200):
        decision = choose_triage(engine, vehicle, assignment_open=assignment_open, visit=visit)
        seen[decision.event] = decision.probability
    assert seen.keys() == expected.keys()
    for event, probability in expected.items():
        assert seen[event] == pytest.approx(probability)


def test_triage_frequencies_converge_to_the_normalized_weights() -> None:
    persistence, engine, vehicle_id = _runtime()
    vehicle = _with_state(persistence, vehicle_id, "unavailable", 0)
    draws = 3000
    counts = dict.fromkeys(TRIAGE_EVENTS, 0)
    for visit in range(draws):
        counts[choose_triage(engine, vehicle, visit=visit).event] += 1
    # Pre-declared tolerance: 0.03 absolute (> 4 standard errors at n = 3000).
    for event, weight in (("clear_fault", 0.55), ("request_maintenance", 0.40),
                          ("write_off", 0.02)):
        assert abs(counts[event] / draws - weight / 0.97) < 0.03


def test_seeded_triage_replays_and_uses_no_global_random(monkeypatch) -> None:
    def decisions(seed: int) -> list[str]:
        persistence, engine, vehicle_id = _runtime(seed)
        vehicle = _with_state(persistence, vehicle_id, "unavailable", 0)
        return [choose_triage(engine, vehicle, visit=v).event for v in range(40)]

    state = random.getstate()
    monkeypatch.setattr(random, "random", lambda: pytest.fail("global random used"))
    reference = decisions(765)
    assert decisions(765) == reference
    assert decisions(766) != reference
    assert random.getstate() == state


def test_choose_triage_does_not_write() -> None:
    persistence, engine, vehicle_id = _runtime()
    vehicle = _with_state(persistence, vehicle_id, "unavailable")
    events_before = persistence.events()
    choose_triage(engine, vehicle)
    assert persistence.events() == events_before
    assert _vehicle(persistence, vehicle_id).state == "unavailable"


def test_dispatch_triage_executes_the_chosen_event_once() -> None:
    persistence, engine, vehicle_id = _runtime()
    vehicle = _with_state(persistence, vehicle_id, "unavailable")
    chosen = choose_triage(engine, vehicle, assignment_open=True)
    decision = dispatch_triage(engine, vehicle, assignment_open=True)
    assert decision == chosen
    dispatch_triage(engine, vehicle, assignment_open=True)  # replay: already consumed
    target = {"clear_fault": "assigned", "request_maintenance": "under_maintenance"}
    assert _transitions(persistence) == [(decision.event, "unavailable", target[decision.event])]


# --- deterministic dispatch helper ---------------------------------------------------


def test_dispatch_event_commits_an_observation_once() -> None:
    persistence, engine, vehicle_id = _runtime()
    vehicle = _vehicle(persistence, vehicle_id)
    dispatch_event(engine, vehicle, "assign", assignment_open=True)
    dispatch_event(engine, vehicle, "assign", assignment_open=True)  # same read, redelivered
    assert _transitions(persistence) == [("assign", "available", "assigned")]
    assert _vehicle(persistence, vehicle_id).version == vehicle.version + 1


def test_dispatch_event_refuses_an_illegal_event_without_writing() -> None:
    persistence, engine, vehicle_id = _runtime()
    vehicle = _vehicle(persistence, vehicle_id)
    with pytest.raises(TransitionNotAllowed):
        dispatch_event(engine, vehicle, "depart", trip_in_progress=True)
    assert _transitions(persistence) == []
    assert _vehicle(persistence, vehicle_id).state == "available"


def test_lifecycle_helpers_refuse_the_wrong_path() -> None:
    persistence, engine, vehicle_id = _runtime()
    vehicle = _vehicle(persistence, vehicle_id)
    with pytest.raises(FleetLifecycleError, match="'clear_fault' is not a deterministic"):
        dispatch_event(engine, vehicle, "clear_fault")
    driver = Entity(id="d", entity_type="fleet_driver")
    for call in (lambda: dispatch_event(engine, driver, "assign"),
                 lambda: choose_triage(engine, driver),
                 lambda: dispatch_triage(engine, driver)):
        with pytest.raises(FleetLifecycleError, match="has no vehicle lifecycle"):
            call()
    with pytest.raises(FleetLifecycleError, match="visit must be >= 0"):
        triage_scope(-1)
    assert triage_scope(2) == ("fleet.vehicle", "fault_triage", 2)
