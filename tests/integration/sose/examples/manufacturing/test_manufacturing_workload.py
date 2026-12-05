"""#742: workload mode on the Manufacturing reference (order population, machine contention)."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timedelta
from functools import lru_cache
from itertools import pairwise

from sose.backends.simpy import SimPyBackend
from sose.examples.catalog import builtin_catalog
from sose.examples.manufacturing.simulation_runtime import ORIGIN
from sose.examples.manufacturing.statecharts import ProductionOrderChart
from sose.examples.manufacturing.workload_chart import (
    CASE_TYPE,
    FINISHED_GOODS,
    MACHINE_CAPACITY,
    OPERATOR_CAPACITY,
    RAW_MATERIAL,
    RAW_MATERIAL_STOCK,
    ManufacturingWorkloadOrderChart,
)
from sose.examples.manufacturing.workload_conservation import assess_conservation
from sose.examples.manufacturing.workload_flow import machine_request_id
from sose.jobs.runner import SimulationJob
from sose.persistence.codec import dumps
from sose.persistence.memory import MemoryPersistence
from sose.workload import decisions as decisions_module
from sose.workload.ground_truth import assess_job

DEFINITION = builtin_catalog().get("manufacturing")
TICK = timedelta(minutes=30)
CONFIG = {"tick_step": "PT30M"}
WORKLOAD = {
    "arrival": {"kind": "poisson", "rate": 0.75},
    "horizon": {"max_cases": 60},
    "attributes": {
        "quantity": {"kind": "uniform", "low": 4, "high": 12},
        "setup_minutes": {"kind": "uniform", "low": 5, "high": 15},
        "production_minutes": {"kind": "uniform", "low": 10, "high": 30},
        "repair_minutes": {"kind": "constant", "value": 40},
        "rework_minutes": {"kind": "constant", "value": 10},
    },
}
TRIGGERS = 240
CANONICAL_TYPES = {"production_order", "manufacturing_operation"}


def _job(store, job_id="mfg-wl"):
    return SimulationJob(job_id=job_id, definition=DEFINITION, persistence=store,
                         backend_factory=lambda at: SimPyBackend(origin=at))


def _run(store=None, *, workload=WORKLOAD, triggers=TRIGGERS, restart=False, observe=None):
    store = MemoryPersistence() if store is None else store
    job = _job(store)
    job.initialize(CONFIG, workload=workload)
    for index in range(triggers):
        if restart:
            job = _job(store)
        job.run_trigger(trigger_id=f"t{index}")
        if observe is not None:
            observe(store, job.state().logical_time)
    return store, job


class _Reservations:
    """Every reservation seen after each tick, with the end of its hold.

    Reconciler actions happen at tick boundaries, so a reservation last seen at
    the end of one tick was released at the next boundary.
    """

    def __init__(self):
        self.peak: Counter = Counter()
        self.seen: dict[str, tuple[object, datetime]] = {}

    def __call__(self, store, now):
        active = store.resource_reservations()
        for name, count in Counter(r.resource_name for r in active).items():
            self.peak[name] = max(self.peak[name], count)
        for reservation in active:
            # A reworked order reuses its request, so one hold is a request and its grant time.
            self.seen[(reservation.reservation_id, reservation.acquired_at)] = (reservation, now + TICK)


@lru_cache(maxsize=1)
def _default():
    reservations = _Reservations()
    store, job = _run(observe=reservations)
    return store, job, reservations


def _cases(store):
    return [e for e in store.entities() if e.entity_type == CASE_TYPE]


def _transitions(store):
    # Store order: the order in which the transitions happened (same-instant ones included).
    return [e for e in store.events() if e.entity_type == CASE_TYPE]


def _by_case(store):
    grouped = defaultdict(list)
    for event in _transitions(store):
        grouped[event.entity_id].append(event)
    return grouped


def _data(store) -> list[str]:
    entities = sorted(store.entities(), key=lambda e: (e.entity_type, e.id))
    events = sorted(store.events(), key=lambda e: e.event_id)
    return [dumps(item) for item in (*entities, *events)]


EXACT = {
    ("start_production", "begin_inspection"): "production_minutes",
    ("resume_rework", "begin_inspection"): "rework_minutes",
    ("breakdown", "repair"): "repair_minutes",
}


def _minutes(delta: timedelta) -> float:
    return delta.total_seconds() / 60


def test_every_order_arrives_at_its_time_and_ends_in_one_terminal_state():
    store, _, _ = _default()
    cases = _cases(store)
    assert len(cases) == 60 and {c.state for c in cases} == {"completed", "cancelled"}
    by_id = {c.id: c for c in cases}
    arrivals = [e for e in _transitions(store) if e.payload["trigger"] == "arrive"]
    assert len(arrivals) == 60
    assert all(e.occurred_at == datetime.fromisoformat(by_id[e.entity_id].attributes["arrived_at"])
               for e in arrivals)
    # No canonical order or operation is seeded in workload mode.
    assert not [e for e in store.entities() if e.entity_type in CANONICAL_TYPES]


def test_paths_vary_through_cancel_breakdown_and_rework():
    store, _, _ = _default()
    triggers = Counter(e.payload["trigger"] for e in _transitions(store))
    assert triggers["cancel"] > 0 and triggers["breakdown"] > 0 and triggers["hold_quality"] > 0
    assert triggers["release"] + triggers["cancel"] == triggers["arrive"]
    assert triggers["begin_setup"] == triggers["release"]  # stock covers every order
    assert triggers["repair"] == triggers["breakdown"]
    assert triggers["rework_order"] == triggers["resume_rework"] == triggers["hold_quality"]
    assert triggers["begin_inspection"] == triggers["start_production"] + triggers["resume_rework"]
    assert triggers["complete"] + triggers["hold_quality"] == triggers["begin_inspection"]
    assert triggers["complete"] == triggers["release"]


def test_durations_end_exactly_and_setup_is_decided_after_it_elapses():
    store, _, _ = _default()
    cases = {c.id: c for c in _cases(store)}
    checked = Counter()
    for case_id, events in _by_case(store).items():
        attributes = cases[case_id].attributes
        for before, after in pairwise(events):
            pair = (before.payload["trigger"], after.payload["trigger"])
            elapsed = _minutes(after.occurred_at - before.occurred_at)
            if pair in EXACT:
                assert abs(elapsed - attributes[EXACT[pair]]) < 1e-3
                checked[EXACT[pair]] += 1
            elif before.payload["to_state"] == "setup":
                # Decided at the first tick boundary after the setup time (TRD-0007 §3.4).
                assert attributes["setup_minutes"] - 1e-3 <= elapsed < attributes["setup_minutes"] + 30
                checked["setup_minutes"] += 1
    assert set(checked) == {*EXACT.values(), "setup_minutes"}


def test_machine_and_operator_capacity_is_never_exceeded_and_orders_wait():
    store, job, reservations = _default()
    assert reservations.peak["machine"] == MACHINE_CAPACITY
    assert reservations.peak["operator"] == OPERATOR_CAPACITY
    # Busy intervals derived from the persisted reservations never overlap.
    intervals = sorted((r.acquired_at, last) for r, last in reservations.seen.values()
                       if r.resource_name == "machine")
    assert all(end <= start for (_, end), (start, _) in pairwise(intervals))
    waits, setups = [], {}
    for case_id, events in _by_case(store).items():
        queued = None
        for event in events:
            if event.payload["trigger"] in {"release", "rework_order"}:
                queued = event.occurred_at
            elif event.payload["trigger"] in {"begin_setup", "resume_rework"}:
                waits.append(event.occurred_at - queued)
            if event.payload["trigger"] == "begin_setup":
                setups[machine_request_id(case_id)] = event.occurred_at
    assert max(waits) > TICK
    # Every setup starts at the instant its machine reservation was acquired.
    acquired = {}
    for reservation, _ in reservations.seen.values():
        first = acquired.get(reservation.request_id, reservation.acquired_at)
        acquired[reservation.request_id] = min(first, reservation.acquired_at)
    assert all(acquired[request] == at for request, at in setups.items())
    # Utilization derives from the persisted reservations, not from nominal capacity.
    busy = sum(((end - start) for start, end in intervals), timedelta())
    elapsed = job.state().logical_time - ORIGIN
    assert 0 < busy / elapsed <= MACHINE_CAPACITY
    # The machine is held at least while orders are set up, produced, repaired or reworked.
    processing = timedelta()
    for events in _by_case(store).values():
        for before, after in pairwise(events):
            if before.payload["to_state"] in {"setup", "producing", "machine_down"}:
                processing += after.occurred_at - before.occurred_at
    assert processing <= busy


def test_material_and_output_are_conserved_per_order_and_in_aggregate():
    store, job, _ = _default()
    results = assess_conservation(job)
    assert [r.name for r in results if not r.passed] == []
    levels = {s.name: s.level for s in store.container_states()}
    completed = sum(c.attributes["quantity"] for c in _cases(store) if c.state == "completed")
    assert abs(levels[FINISHED_GOODS] - completed) < 1e-6
    assert abs(RAW_MATERIAL_STOCK - levels[RAW_MATERIAL] - completed) < 1e-6


def test_a_run_is_reproducible_and_restart_equivalent():
    store, _, _ = _default()
    restarted, _ = _run(restart=True)
    assert _data(store) == _data(restarted)


def test_invariants_and_eligible_branch_claims_hold():
    _, job, _ = _default()
    results = assess_job(job)
    assert all(r.passed is not False for r in results)
    eligible = {r.claim.claim.claim_id for r in results if r.eligible}
    assert "workload.mechanistic.decision.inspection.hold_quality" in eligible


def test_weight_overrides_force_the_straight_path():
    workload = {**WORKLOAD, "horizon": {"max_cases": 20}, "decisions": {
        "release": {"cancel": 0.0}, "setup": {"breakdown": 0.0}, "inspection": {"hold_quality": 0.0},
    }}
    store, job = _run(workload=workload, triggers=90)
    paths = {tuple(e.payload["trigger"] for e in events) for events in _by_case(store).values()}
    assert paths == {("arrive", "release", "begin_setup", "start_production", "begin_inspection",
                      "complete")}
    assert all(r.passed is not False for r in assess_job(job))
    assert all(r.passed for r in assess_conservation(job))


def test_weight_overrides_force_cancellation_without_material():
    workload = {**WORKLOAD, "horizon": {"max_cases": 10}, "decisions": {"release": {"release": 0.0}}}
    store, job = _run(workload=workload, triggers=40)
    assert {c.state for c in _cases(store)} == {"cancelled"}
    assert {s.name: s.level for s in store.container_states()}[RAW_MATERIAL] == RAW_MATERIAL_STOCK
    assert not store.resource_reservations()
    assert all(r.passed for r in assess_conservation(job))


def test_a_material_shortage_makes_orders_wait_and_is_never_sampled():
    workload = {**WORKLOAD, "horizon": {"max_cases": 5}, "attributes": {
        **WORKLOAD["attributes"], "quantity": {"kind": "constant", "value": 400}},
        "decisions": {"release": {"cancel": 0.0}}}
    store, job = _run(workload=workload, triggers=40)
    states = Counter(c.state for c in _cases(store))
    assert states == {"completed": 2, "waiting_material": 3}
    assert {s.name: s.level for s in store.container_states()}[RAW_MATERIAL] == RAW_MATERIAL_STOCK - 800
    assert all(r.passed for r in assess_conservation(job))
    assert all(r.passed is not False for r in assess_job(job))


def test_a_biased_branch_draw_fails_its_frequency_claim(monkeypatch):
    original = decisions_module.draw
    monkeypatch.setattr(decisions_module, "draw", lambda *a, **k: 0.999 - original(*a, **k) * 0.3)
    _, job = _run()
    failed = {r.claim.claim.claim_id for r in assess_job(job) if r.passed is False}
    assert "workload.mechanistic.decision.inspection.hold_quality" in failed


def test_the_canonical_job_is_untouched():
    assert "pending" not in {s.id for s in ProductionOrderChart.states}
    assert "pending" in {s.id for s in ManufacturingWorkloadOrderChart.states}
    canonical_states = {s.id for s in ProductionOrderChart.states}
    assert canonical_states | {"pending"} == {s.id for s in ManufacturingWorkloadOrderChart.states}
    store = MemoryPersistence()
    job = _job(store, "mfg-canonical")
    job.initialize({})
    for index in range(3):
        job.run_trigger(trigger_id=f"t{index}")
    assert {e.entity_type for e in store.entities()} >= CANONICAL_TYPES
    assert not [e for e in store.entities() if e.entity_type == CASE_TYPE]
