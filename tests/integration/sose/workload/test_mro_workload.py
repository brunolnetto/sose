"""#743: workload mode on the MRO reference (work orders, technicians, bays, spare parts)."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta
from functools import lru_cache

import pytest

from sose.backends.simpy import SimPyBackend
from sose.examples.catalog import builtin_catalog
from sose.examples.mro import workload_flow, workload_parts
from sose.examples.mro.statecharts import WorkOrderChart
from sose.examples.mro.workload import CASE_TYPE, MROWorkloadWorkOrderChart
from sose.examples.mro.workload_invariants import check_job, tick_checks
from sose.jobs.runner import SimulationJob
from sose.persistence.codec import dumps
from sose.persistence.memory import MemoryPersistence
from sose.workload import decisions as decisions_module
from sose.workload import support as support_module
from sose.workload.ground_truth import assess_job

DEFINITION = builtin_catalog().get("mro")
# Three technicians and two bays: an AOG order can hold the spare technician and
# preempt a bay. Ten parts on hand, then make-to-order procurement.
CONFIG = {"tick_step": "PT1H", "technician_capacity": 3, "maintenance_bay_capacity": 2, "quantity": 10.0}
WORKLOAD = {
    "arrival": {"kind": "poisson", "rate": 0.6},
    "horizon": {"max_cases": 80},
    "attributes": {
        "repair_minutes": {"kind": "uniform", "low": 60, "high": 240},
        "part_quantity": {"kind": "categorical", "weights": {"1": 0.7, "2": 0.3}},
        "part_lead_minutes": {"kind": "uniform", "low": 120, "high": 480},
        "priority": {"kind": "categorical", "weights": {"AOG": 0.2, "ROUTINE": 0.8}},
    },
    # Model parameters chosen so the planning claim is eligible at 80 orders.
    "decisions": {"planning": {"release": 0.7, "cancel": 0.3}},
}
TRIGGERS = 220
PLANNING_CANCEL = "workload.mechanistic.decision.planning.cancel"


def _job(store, job_id="mro-wl"):
    return SimulationJob(job_id=job_id, definition=DEFINITION, persistence=store,
                         backend_factory=lambda at: SimPyBackend(origin=at))


def _run(*, workload=WORKLOAD, config=CONFIG, triggers=TRIGGERS, restart=False, each_tick=None):
    store = MemoryPersistence()
    job = _job(store)
    job.initialize(config, workload=workload)
    for index in range(triggers):
        if restart:
            job = _job(store)
        job.run_trigger(trigger_id=f"t{index}")
        if each_tick is not None:
            each_tick(store)
    return store, job


@lru_cache(maxsize=1)
def _default():
    snapshots = []

    def snapshot(store):
        snapshots.append((
            tick_checks(store),
            Counter(r.resource_name for r in store.resource_reservations()),
            Counter(r.resource_name for r in store.preemptive_resource_reservations()),
        ))

    store, job = _run(each_tick=snapshot)
    return store, job, snapshots


def _cases(store):
    return [e for e in store.entities() if e.entity_type == CASE_TYPE]


def _transitions(store):
    return sorted((e for e in store.events() if e.entity_type == CASE_TYPE), key=lambda e: e.occurred_at)


def _triggers(store) -> Counter:
    return Counter(e.payload["trigger"] for e in _transitions(store))


def _data(store) -> list[str]:
    entities = sorted(store.entities(), key=lambda e: (e.entity_type, e.id))
    events = sorted(store.events(), key=lambda e: e.event_id)
    return [dumps(item) for item in (*entities, *events)]


def _waits(store, enter: str, leave: str) -> list[timedelta]:
    entered, waits = {}, []
    for event in _transitions(store):
        if event.payload["trigger"] == enter:
            entered[event.entity_id] = event.occurred_at
        elif event.payload["trigger"] == leave:
            waits.append(event.occurred_at - entered.pop(event.entity_id))
    return waits


def test_every_work_order_arrives_at_its_time_and_ends_once():
    store, _, _ = _default()
    cases = _cases(store)
    assert len(cases) == 80 and {c.state for c in cases} == {"closed", "cancelled"}
    by_id = {c.id: c for c in cases}
    arrivals = [e for e in _transitions(store) if e.payload["trigger"] == "arrive"]
    assert all(e.occurred_at == datetime.fromisoformat(by_id[e.entity_id].attributes["arrived_at"])
               for e in arrivals)
    triggers = _triggers(store)
    assert triggers["close"] + triggers["cancel"] == triggers["arrive"] == 80
    # No canonical work order or seeded spare-part lot exists in workload mode.
    assert not [e for e in store.entities() if e.entity_type == "work_order"]
    assert not store.store_items()


def test_paths_vary_through_planning_waits_and_preemption():
    store, _, _ = _default()
    triggers = _triggers(store)
    assert triggers["cancel"] > 0 and triggers["release"] > 0
    assert triggers["wait_for_material"] == triggers["material_ready"] > 0
    assert triggers["wait_for_resource"] == triggers["resource_ready"] > 0
    assert triggers["interrupt"] == triggers["resume"] > 0
    # Some orders were kitted from stock on hand, others waited for procurement.
    assert triggers["start"] > triggers["wait_for_material"]


def test_capacity_is_finite_never_exceeded_and_orders_really_wait():
    store, _, snapshots = _default()
    for checks, _, _ in snapshots:
        assert all(ok for ok, _ in checks.values()), checks
    assert max(s[1]["technician"] for s in snapshots) == CONFIG["technician_capacity"]
    assert max(s[2]["maintenance_bay"] for s in snapshots) == CONFIG["maintenance_bay_capacity"]
    assert max(_waits(store, "wait_for_resource", "resource_ready")) > timedelta(0)
    assert max(_waits(store, "wait_for_material", "material_ready")) > timedelta(0)
    # Every order releases what it held: nothing is reserved at the end.
    assert not store.resource_reservations() and not store.preemptive_resource_reservations()


def test_repair_ends_exactly_repair_minutes_after_start_across_interruptions():
    store, _, _ = _default()
    cases = {c.id: c for c in _cases(store)}
    worked, since = Counter(), {}
    for event in _transitions(store):
        trigger = event.payload["trigger"]
        if trigger in {"start", "resume"}:
            since[event.entity_id] = event.occurred_at
        elif trigger in {"interrupt", "complete"}:
            worked[event.entity_id] += (event.occurred_at - since.pop(event.entity_id)).total_seconds()
        if trigger == "complete":
            expected = float(cases[event.entity_id].attributes["repair_minutes"]) * 60
            assert abs(worked[event.entity_id] - expected) < 1e-3


def test_domain_invariants_hold():
    _, job, _ = _default()
    assert check_job(job) == dict.fromkeys(check_job(job), (True, None))


def test_a_run_is_reproducible_and_restart_equivalent():
    store, _, _ = _default()
    restarted, _ = _run(restart=True)
    assert _data(store) == _data(restarted)


@pytest.mark.parametrize("event", ["release", "cancel", "wait_for_material", "allocate", "start",
                                   "interrupt", "close"])
def test_a_crash_after_a_transition_replays_to_the_same_run(monkeypatch, event):
    workload = {**WORKLOAD, "horizon": {"max_cases": 40}}
    clean, _ = _run(workload=workload, triggers=120)
    crashed = []

    def crashing(original):
        def wrapper(engine, entity, *args, **kwargs):
            result = original(engine, entity, *args, **kwargs)
            name = args[0] if args else getattr(result, "event", None)
            if name == event and not crashed:
                crashed.append(entity.id)
                raise RuntimeError("injected crash")
            return result
        return wrapper

    for module in (workload_parts, workload_flow):
        monkeypatch.setattr(module, "dispatch", crashing(workload_parts.dispatch))
    monkeypatch.setattr(support_module, "dispatch_decision", crashing(support_module.dispatch_decision))
    store = MemoryPersistence()
    _job(store).initialize(CONFIG, workload=workload)
    for index in range(120):
        try:
            _job(store).run_trigger(trigger_id=f"t{index}")
        except RuntimeError:
            _job(store).run_trigger(trigger_id=f"t{index}", recover=True)
    assert crashed
    assert _data(store) == _data(clean)


@pytest.mark.parametrize("seed", [1, 7, 2026])
def test_invariants_hold_across_a_seed_matrix(seed):
    workload = {**WORKLOAD, "horizon": {"max_cases": 30}}
    _, job = _run(workload=workload, config={**CONFIG, "random_seed": seed}, triggers=100)
    assert all(ok for ok, _ in check_job(job).values()), check_job(job)
    assert all(r.passed is not False for r in assess_job(job))


def test_a_work_order_must_fit_the_spare_parts_capacity():
    from sose.examples.mro.workload import create_case
    from sose.factories.entity import EntityFactory

    factory = type("Context", (), {"entities": EntityFactory(now=lambda: datetime(2026, 3, 1))})()
    with pytest.raises(ValueError, match="spare-parts capacity"):
        create_case(factory, key=("k",), index=0, arrived_at=None, attributes={"part_quantity": "101"})


def test_invariants_and_eligible_branch_claims_hold():
    _, job, _ = _default()
    results = assess_job(job)
    assert all(r.passed is not False for r in results)
    eligible = {r.claim.claim.claim_id for r in results if r.eligible}
    assert PLANNING_CANCEL in eligible


def test_the_canonical_weights_make_the_cancel_claim_ineligible_at_this_size():
    workload = {key: value for key, value in WORKLOAD.items() if key != "decisions"}
    _, job = _run(workload=workload)
    results = {r.claim.claim.claim_id: r for r in assess_job(job)}
    cancel = results[PLANNING_CANCEL]
    assert cancel.claim.claim.expected == pytest.approx(0.02)
    assert not cancel.eligible and "below the minimum" in cancel.claim.claim.ineligibility_reason
    assert all(r.passed is not False for r in results.values())
    assert all(ok for ok, _ in check_job(job).values())


@pytest.mark.parametrize(("weights", "absent"), [({"cancel": 0.0}, "cancel"), ({"release": 0.0}, "release")])
def test_weight_overrides_force_a_path(weights, absent):
    workload = {**WORKLOAD, "decisions": {"planning": weights}}
    store, job = _run(workload=workload, triggers=160)
    triggers = _triggers(store)
    assert triggers[absent] == 0 and triggers["arrive"] > 0
    assert all(r.passed is not False for r in assess_job(job))
    assert all(ok for ok, _ in check_job(job).values())


def test_a_biased_branch_draw_fails_its_frequency_claim(monkeypatch):
    original = decisions_module.draw
    monkeypatch.setattr(decisions_module, "draw", lambda *a, **k: original(*a, **k) * 0.3)
    _, job = _run()
    failed = {r.claim.claim.claim_id for r in assess_job(job) if r.passed is False}
    assert PLANNING_CANCEL in failed


def test_a_close_out_that_keeps_its_technician_breaks_the_release_invariant(monkeypatch):
    def leaky_close(persistence, engine, backend, case):
        engine.preemptive_resources.withdraw(backend, workload_flow.bay_request_id(case.id))
        workload_flow.dispatch(engine, case, "close")

    monkeypatch.setattr(workload_flow, "_close", leaky_close)
    _, job = _run(workload={**WORKLOAD, "horizon": {"max_cases": 10}}, triggers=40)
    ok, detail = check_job(job)["released_when_terminal"]
    assert ok is False and "still holds capacity" in detail


def test_the_canonical_job_is_untouched():
    assert "pending" not in {s.id for s in WorkOrderChart.states}
    assert "pending" in {s.id for s in MROWorkloadWorkOrderChart.states}
    policy = WorkOrderChart.sose_transition_policy
    assert policy.declared_weight("release") == 0.98 and policy.declared_weight("wait_for_material") == 0.20
    store = MemoryPersistence()
    job = _job(store, "mro-canonical")
    job.initialize({})
    for index in range(3):
        job.run_trigger(trigger_id=f"t{index}")
    types = {e.entity_type for e in store.entities()}
    assert {"work_order", "part_demand"} <= types and CASE_TYPE not in types
    assert job.state().workload_json is None
