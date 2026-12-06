"""#772: Fleet workload mode: trip demand served by the population, on every adapter.

A Fleet job with a workload creates one trip request per arrival and serves it
through the lifecycles of #764 to #768 and the reactions of #769. The run is
deterministic by seed, a restarted, replayed or crashed run ends as an
uninterrupted one on memory, SQLite and PostgreSQL, ``check_history`` and the
workload invariants hold, and the sampled branches meet their eligible claims.
"""

from __future__ import annotations

import dataclasses
import os
from collections import Counter
from functools import lru_cache
from uuid import uuid4

import pytest

from sose.backends.simpy import SimPyBackend
from sose.examples.fleet_management import trip_lifecycle
from sose.examples.fleet_management import workload as fleet_workload
from sose.examples.fleet_management.definition import definition as DEFINITION
from sose.examples.fleet_management.trip import TRIP_TYPE
from sose.examples.fleet_management.workload_chart import CASE_TYPE
from sose.examples.fleet_management.workload_checks import check_job
from sose.examples.fleet_management.workload_truth import assess_job, failed
from sose.jobs.runner import SimulationJob
from sose.persistence.codec import dumps
from sose.persistence.memory import MemoryPersistence
from sose.probability import runtime as probability_runtime
from sose.workload.driver import case_id
from sose.workload.ground_truth import StatisticalRule
from sose.workload.spec import WorkloadSpec

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
CONFIG = {"population": {"tenants": 2, "fleets_per_tenant": 1, "vehicles_per_fleet": 3,
                         "drivers_per_fleet": 3}}
WORKLOAD = {"arrival": {"kind": "poisson", "rate": 4, "per": "PT1H"}, "horizon": {"until": "P3D"}}
SMALL = {"arrival": {"kind": "poisson", "rate": 4, "per": "PT1H"}, "horizon": {"max_cases": 40}}
TRIGGERS = 80
TRIP_POINTS = ("trip_progress",)


def _job(store, job_id="fleet-wl", definition=DEFINITION):
    return SimulationJob(job_id=job_id, definition=definition, persistence=store,
                         backend_factory=lambda at: SimPyBackend(origin=at))


def _run(*, workload=WORKLOAD, config=CONFIG, triggers=TRIGGERS, restart=False, store=None):
    store = MemoryPersistence() if store is None else store
    job = _job(store)
    job.initialize(config, workload=workload)
    for index in range(triggers):
        if restart:
            job = _job(store)
        job.run_trigger(trigger_id=f"t{index}")
    return store, job


@lru_cache(maxsize=1)
def _default():
    return _run()


def _data(store) -> list[str]:
    entities = sorted(store.entities(), key=lambda e: (e.entity_type, e.id))
    events = sorted(store.events(), key=lambda e: e.event_id)
    return [dumps(item) for item in (*entities, *events)]


def _triggers(store) -> Counter:
    return Counter((e.entity_type, e.payload["trigger"]) for e in store.events()
                   if e.name == "entity.state_transition")


def test_requests_are_served_through_every_fleet_lifecycle():
    store, job = _default()
    triggers = _triggers(store)
    requests = [e for e in store.entities() if e.entity_type == CASE_TYPE]
    assert len(requests) == triggers[(CASE_TYPE, "arrive")] > 200
    # Every trip has its request; trips start and end through the trip and vehicle charts.
    assert triggers[("fleet_trip", "start")] == triggers[(CASE_TYPE, "dispatch")]
    assert triggers[("fleet_vehicle", "depart")] == triggers[("fleet_trip", "start")]
    assert triggers[(CASE_TYPE, "serve")] == triggers[("fleet_trip", "complete")]
    assert triggers[(CASE_TYPE, "fail")] == triggers[("fleet_trip", "abort")] > 0
    # Every sampled branch and the breakdown chain through MRO occur.
    for trigger in ("interrupt", "resume", "abort"):
        assert triggers[("fleet_trip", trigger)] > 0
    assert triggers[("fleet_vehicle", "report_fault")] == triggers[("fleet_trip", "abort")]
    assert triggers[("fleet_vehicle", "clear_fault")] > 0
    assert triggers[("fleet_vehicle", "request_maintenance")] == triggers[("work_order", "complete")] > 0
    assert triggers[("fleet_vehicle", "maintenance_completed")] > 0
    assert triggers[("fleet_vehicle", "write_off")] == 0  # guarded by the open assignment
    # Request identities are the workload driver's deterministic case identities.
    spec = WorkloadSpec.model_validate_json(job.state().workload_json)
    assert {r.id for r in requests} == {
        case_id("fleet-wl", DEFINITION.name, spec, DEFINITION.workload, index)
        for index in range(len(requests))}


def test_history_and_workload_invariants_hold():
    _, job = _default()
    checks = check_job(job)
    assert checks == dict.fromkeys(checks, (True, None))


def test_invariant_and_eligible_claims_hold():
    _, job = _default()
    results = {r.claim.claim.claim_id: r for r in assess_job(job)}
    assert not failed(results.values())
    eligible = {claim for claim, result in results.items() if result.eligible}
    assert {"workload.mechanistic.arrival_count",
            "fleet.workload.mechanistic.decision.trip_progress.complete",
            "fleet.workload.mechanistic.decision.trip_progress.interrupt",
            "fleet.workload.mechanistic.decision.fault_triage.write_off"} <= eligible
    assert results["fleet.workload.mechanistic.decision.trip_progress.complete"
                   ].claim.claim.expected == pytest.approx(0.9)
    small = results["fleet.workload.mechanistic.decision.trip_interruption.abort"]
    assert not small.eligible and "below the minimum" in small.detail


def test_triage_shares_are_eligible_under_a_declared_smaller_minimum():
    _, job = _default()
    rule = StatisticalRule(z=4.0, min_expected=2.0)
    results = {r.claim.claim.claim_id: r for r in assess_job(job, rule)}
    triage = results["fleet.workload.mechanistic.decision.fault_triage.request_maintenance"]
    assert triage.eligible and triage.passed is True
    assert triage.claim.claim.expected == pytest.approx(0.40 / 0.95)


def test_a_biased_branch_draw_fails_its_claim(monkeypatch):
    original = probability_runtime.draw_uniform

    def biased(*args, **kwargs):
        u = original(*args, **kwargs)
        return u ** 0.2 if kwargs.get("stream") == "transition" else u

    monkeypatch.setattr(probability_runtime, "draw_uniform", biased)
    _, job = _run()
    assert "fleet.workload.mechanistic.decision.trip_progress.complete" in failed(assess_job(job))


def test_a_run_is_deterministic_by_seed():
    store, _ = _default()
    again, _ = _run()
    assert _data(again) == _data(store)
    other, _ = _run(config={**CONFIG, "random_seed": 7}, triggers=30)
    shorter, _ = _run(triggers=30)
    assert _data(other) != _data(shorter)


def test_a_restarted_job_ends_as_an_uninterrupted_one_in_memory():
    store, _ = _default()
    restarted, _ = _run(restart=True)
    assert _data(restarted) == _data(store)


def _sqlite(tmp_path, namespace):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    return SQLiteIncrementalPersistence(tmp_path / f"{namespace}.sqlite")


def _postgres(tmp_path, namespace):
    from sose.persistence.postgres import PostgresPersistence

    return PostgresPersistence(DSN, namespace=namespace)


DURABLE = [
    pytest.param(_sqlite, id="sqlite"),
    pytest.param(_postgres, id="postgres",
                 marks=pytest.mark.skipif(not DSN, reason="SOSE_TEST_POSTGRES_DSN required")),
]


def _close(store) -> None:
    close = getattr(store, "close", None)
    if close is not None:
        close()


@pytest.mark.parametrize("factory", DURABLE)
def test_restart_and_replay_on_a_durable_store(factory, tmp_path):
    namespace = f"fleet_wl_{uuid4().hex[:12]}"
    triggers, stop = 30, 11
    continuous = factory(tmp_path, namespace + "_a")
    try:
        _run(workload=SMALL, triggers=triggers, store=continuous)
        expected = _data(continuous)
    finally:
        _close(continuous)
    assert expected == _data(_run(workload=SMALL, triggers=triggers)[0])  # equals memory
    first = factory(tmp_path, namespace + "_b")
    try:
        _run(workload=SMALL, triggers=stop, store=first)
    finally:
        _close(first)
    restarted = factory(tmp_path, namespace + "_b")
    try:
        job = _job(restarted)
        for index in range(stop, triggers):
            job.run_trigger(trigger_id=f"t{index}")
        assert _data(restarted) == expected
        assert all(ok for ok, _ in check_job(job).values()), check_job(job)
        replayed = _job(restarted).run_trigger(trigger_id=f"t{triggers - 1}")
        assert replayed.end_tick == triggers
        assert _data(restarted) == expected
    finally:
        _close(restarted)


def _crash_after(module, name, crashed, when=lambda *args, **kwargs: True):
    original = getattr(module, name)

    def wrapper(*args, **kwargs):
        result = original(*args, **kwargs)
        if not crashed and when(*args, **kwargs):
            crashed.append(name)
            raise RuntimeError("injected crash")
        return result

    return wrapper


CRASHES = [
    pytest.param(fleet_workload, "create_assignment", None, id="assignment-created"),
    pytest.param(fleet_workload, "plan_trip", None, id="trip-planned"),
    pytest.param(fleet_workload, "start_trip", None, id="trip-started"),
    pytest.param(fleet_workload, "advance_trip", None, id="branch-taken"),
    pytest.param(trip_lifecycle, "_trip_step",
                 lambda engine, trip, event, **kwargs: event == "complete", id="before-arrive"),
    pytest.param(fleet_workload, "react_to_breakdown",
                 lambda engine, trip: engine.persistence.entity(TRIP_TYPE, trip.id).state
                 == "aborted", id="breakdown-reported"),
    pytest.param(fleet_workload, "_mro_step",
                 lambda fleet, work_order, event: event == "release", id="work-order-released"),
    pytest.param(fleet_workload, "_request_step",
                 lambda fleet, request, event, **kwargs: event == "serve", id="request-served"),
]


@pytest.mark.parametrize(("module", "name", "when"), CRASHES)
def test_a_crash_inside_a_tick_recovers_to_the_same_run(monkeypatch, module, name, when):
    clean, _ = _default()
    crashed: list[str] = []
    wrapper = _crash_after(module, name, crashed, *(() if when is None else (when,)))
    monkeypatch.setattr(module, name, wrapper)
    store = MemoryPersistence()
    _job(store).initialize(CONFIG, workload=WORKLOAD)
    for index in range(TRIGGERS):
        try:
            _job(store).run_trigger(trigger_id=f"t{index}")
        except RuntimeError:
            _job(store).run_trigger(trigger_id=f"t{index}", recover=True)
    assert crashed == [name]
    assert _data(store) == _data(clean)


@pytest.mark.parametrize("seed", [1, 2026])
def test_invariants_hold_across_seeds(seed):
    _, job = _run(workload=SMALL, config={**CONFIG, "random_seed": seed}, triggers=30)
    assert all(ok for ok, _ in check_job(job).values()), check_job(job)
    assert not failed(assess_job(job))


def test_workload_mode_is_opt_in_and_canonical_mode_records_only_the_population():
    def canonical(definition):
        store = MemoryPersistence()
        job = _job(store, "fleet-canonical", definition)
        job.initialize(CONFIG)
        for index in range(10):
            job.run_trigger(trigger_id=f"c{index}")
        assert job.state().workload_json is None
        return store

    with_support = canonical(DEFINITION)
    without = canonical(dataclasses.replace(DEFINITION, workload=None))
    assert _data(with_support) == _data(without)
    types = Counter(e.entity_type for e in with_support.entities())
    assert types == {"fleet_tenant": 2, "fleet_fleet": 2, "fleet_vehicle": 6, "fleet_driver": 6}
    assert not [e for e in with_support.events() if e.name == "entity.state_transition"]


@lru_cache(maxsize=1)
def _small():
    return _run(workload=SMALL, triggers=30)


def _tampered(change, run=None):
    """A copy of a run's store (default: the small run) with ``change(store)`` saved over it."""
    store, job = (run or _small)()
    copy = MemoryPersistence()
    with copy.transaction() as uow:
        for job_state in (store.job_state(job.job_id),):
            uow.save_job_state(job_state)
        for entity in store.entities():
            uow.save_entity(entity)
        for event in store.events():
            uow.append_event(event)
    for entity in change(copy):
        with copy.transaction() as uow:
            uow.save_entity(entity)
    return check_job(_job(copy))


def _first(store, entity_type, state):
    return next(e for e in sorted(store.entities(), key=lambda e: e.id)
                if e.entity_type == entity_type and e.state == state)


def _request_named(store, state, trip_state):
    for request in sorted(store.entities(), key=lambda e: e.id):
        if request.entity_type == CASE_TYPE and request.state == state:
            trip = store.entity(TRIP_TYPE, request.attributes["trip_id"])
            if trip.state == trip_state:
                return request, trip
    raise AssertionError("no such request")


def _set(entity, state=None, **attributes):
    entity.state = entity.state if state is None else state
    entity.attributes.update(attributes)
    return entity


TAMPERS = [
    pytest.param(lambda s: [_set(_first(s, TRIP_TYPE, "completed"),
                                 departed_at="2026-01-01T00:00:00+00:00")],
                 "history", "FLEET-T", id="trip-before-its-assignment"),
    pytest.param(lambda s: [_set(_request_named(s, "served", "completed")[0], trip_id="other")],
                 "requests_follow_routing", "routed to", id="request-names-another-trip"),
    pytest.param(lambda s: [_set(_request_named(s, "served", "completed")[1], "aborted")],
                 "outcomes_follow_trips", "is served but its trip is aborted", id="served-aborted"),
    pytest.param(lambda s: [_set(_request_named(s, "served", "completed")[1], "planned")],
                 "outcomes_follow_trips", "is served but its trip is planned", id="served-planned"),
    pytest.param(lambda s: [_set(_request_named(s, "served", "completed")[0], "dispatched"),
                            _set(_request_named(s, "served", "completed")[1], "cancelled")],
                 "outcomes_follow_trips", "is dispatched but its trip is cancelled",
                 id="dispatched-cancelled"),
    pytest.param(lambda s: [_set(_request_named(s, "served", "completed")[0], "failed"),
                            _set(_request_named(s, "served", "completed")[1], "aborted")],
                 "outcomes_follow_trips", "without the breakdown", id="failed-without-breakdown"),
    pytest.param(lambda s: [_set(_request_named(s, "served", "completed")[0], "waiting")],
                 "every_trip_has_its_request", "has no request", id="stray-trip"),
]


def _routed(store, request):
    from sose.examples.fleet_management import identity
    from sose.examples.fleet_management.domain_config import FleetDomainConfig

    slot, ordinal = fleet_workload.route(
        fleet_workload.staffed_vehicles(FleetDomainConfig.model_validate(CONFIG)),
        request.attributes["workload_index"])
    return slot.tenant, slot.vehicle_id, identity.trip_id(slot.vehicle_id, ordinal)


@pytest.mark.parametrize(("change", "check", "detail"), TAMPERS)
def test_a_tampered_history_breaks_its_invariant(change, check, detail):
    ok, found = _tampered(change)[check]
    assert ok is False and detail in found


def test_a_request_naming_an_unplanned_trip_breaks_routing():
    def change(store):
        waiting = _first(store, CASE_TYPE, "waiting")
        names = dict(zip(("tenant_id", "vehicle_id", "trip_id"), _routed(store, waiting),
                         strict=True))
        return [_set(waiting, "dispatched", **names)]

    ok, found = _tampered(change, _default)["requests_follow_routing"]
    assert ok is False and "not recorded" in found


def test_two_requests_naming_one_trip_break_trip_ownership():
    def change(store):
        first, second = [e for e in sorted(store.entities(), key=lambda e: e.id)
                         if e.entity_type == CASE_TYPE and e.state == "served"][:2]
        return [_set(second, trip_id=first.attributes["trip_id"])]

    ok, found = _tampered(change)["every_trip_has_its_request"]
    assert ok is False and "same trip" in found


def test_a_dispatch_before_settlement_breaks_vehicle_order():
    from sose.examples.fleet_management.domain_config import FleetDomainConfig
    from sose.examples.fleet_management.workload_checks import vehicle_order
    from sose.workload.observation import observe_job

    _, job = _small()
    observation = observe_job(job)
    config = FleetDomainConfig.model_validate(CONFIG)
    assert vehicle_order(observation, config) == (True, None)
    width = len(fleet_workload.staffed_vehicles(config))
    later = next(c for c in observation.cases if c.index >= width
                 and c.entity.state in {"dispatched", "served", "failed"})
    previous = observation.cases[later.index - width]
    unsettled = dataclasses.replace(previous, transitions=tuple(
        e for e in previous.transitions if e.payload["trigger"] not in {"serve", "fail"}))
    cases = list(observation.cases)
    cases[previous.index] = unsettled
    ok, detail = vehicle_order(dataclasses.replace(observation, cases=tuple(cases)), config)
    assert ok is False and f"before request {previous.index} settled" in detail


def test_a_dispatch_command_that_is_not_applied_stops_the_tick(monkeypatch):
    monkeypatch.setattr(fleet_workload, "_request_step", lambda *args, **kwargs: None)
    with pytest.raises(RuntimeError, match="was not dispatched"):
        _run(workload=SMALL, triggers=5)
