"""#744: workload mode on Warehouse Fulfillment (order population, picker/station/dock contention)."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta
from functools import lru_cache

from sose.backends.simpy import SimPyBackend
from sose.examples.catalog import builtin_catalog
from sose.examples.warehouse_fulfillment.config import WarehouseFulfillmentConfig
from sose.examples.warehouse_fulfillment.workload import (
    CASE_TYPE,
    STAGES,
    WarehouseWorkloadOrderChart,
)
from sose.examples.warehouse_fulfillment.workload_metrics import (
    check_invariants,
    fulfillment_metrics,
    order_records,
    peak_holds,
    reservation_intervals,
    unit_split,
)
from sose.examples.warehouse_fulfillment.workload_stock import ALLOCATION_TYPE, LOT_TYPE
from sose.jobs.runner import SimulationJob
from sose.persistence.codec import dumps
from sose.persistence.memory import MemoryPersistence
from sose.workload import decisions as decisions_module
from sose.workload.ground_truth import assess_job

DEFINITION = builtin_catalog().get("warehouse_fulfillment")
CONFIG = {
    "tick_step": "PT10M", "picker_capacity": 2, "packing_station_capacity": 1, "shipping_dock_capacity": 1,
    "primary_on_hand": 180, "substitute_on_hand": 33,
}
WORKLOAD = {
    "arrival": {"kind": "poisson", "rate": 5.0},
    "horizon": {"max_cases": 130},
    "attributes": {
        "units": {"kind": "categorical", "weights": {"1": 0.4, "2": 0.35, "4": 0.25}},
        "promise_hours": {"kind": "uniform", "low": 0.5, "high": 1.5},
        "pick_minutes": {"kind": "uniform", "low": 6, "high": 16},
        "pack_minutes": {"kind": "uniform", "low": 3, "high": 8},
        "ship_minutes": {"kind": "uniform", "low": 2, "high": 6},
    },
}
TRIGGERS = 200
START = WarehouseFulfillmentConfig().start_at


def _job(store, job_id="wf-wl"):
    return SimulationJob(job_id=job_id, definition=DEFINITION, persistence=store,
                         backend_factory=lambda at: SimPyBackend(origin=at))


def _run(store=None, *, workload=WORKLOAD, config=CONFIG, triggers=TRIGGERS, restart=False):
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


def _cases(store):
    return [e for e in store.entities() if e.entity_type == CASE_TYPE]


def _transitions(store):
    return sorted((e for e in store.events() if e.entity_type == CASE_TYPE),
                  key=lambda e: (e.occurred_at, e.event_id))


def _data(store) -> list[str]:
    entities = sorted(store.entities(), key=lambda e: (e.entity_type, e.id))
    events = sorted(store.events(), key=lambda e: e.event_id)
    return [dumps(item) for item in (*entities, *events)]


def _metrics(store, job):
    return fulfillment_metrics(store, start_at=START, until=job.state().logical_time)


def test_every_order_arrives_at_its_time_and_reaches_one_terminal_state():
    store, _ = _default()
    cases = _cases(store)
    assert len(cases) == 130
    states = Counter(c.state for c in cases)
    assert set(states) == {"shipped", "cancelled", "stocked_out"}
    by_id = {c.id: c for c in cases}
    arrivals = [e for e in _transitions(store) if e.payload["trigger"] == "arrive"]
    assert len(arrivals) == 130
    assert all(e.occurred_at == datetime.fromisoformat(by_id[e.entity_id].attributes["arrived_at"])
               for e in arrivals)
    # No canonical order or lot is seeded in workload mode.
    assert not [e for e in store.entities() if e.entity_type == "warehouse_fulfillment_order"]
    assert all("initial_on_hand" in e.attributes for e in store.entities() if e.entity_type == LOT_TYPE)


def test_domain_invariants_hold():
    store, _ = _default()
    assert check_invariants(store) == dict.fromkeys(check_invariants(store), (True, None))


def test_units_are_conserved_per_order_and_in_aggregate():
    store, _ = _default()
    cases = _cases(store)
    ordered = sum(float(c.attributes["units"]) for c in cases)
    shipped, short, cancelled = (sum(parts) for parts in zip(*(unit_split(c) for c in cases), strict=True))
    assert abs(ordered - (shipped + short + cancelled)) < 1e-9
    assert short > 0 and cancelled > 0
    lots = [e for e in store.entities() if e.entity_type == LOT_TYPE]
    initial = sum(float(lot.attributes["initial_on_hand"]) for lot in lots)
    on_hand = sum(float(lot.attributes["on_hand"]) for lot in lots)
    # Every picked unit was shipped; stock ran out, so short orders exist.
    assert abs(initial - on_hand - shipped) < 1e-9 and on_hand == 0
    assert any(c.state == "stocked_out" for c in cases)
    # The order that met the last units was allocated in part.
    assert any(0 < float(c.attributes["units_short"]) < float(c.attributes["units"]) for c in cases)
    assert any(a.attributes["substituted"] for a in store.entities() if a.entity_type == ALLOCATION_TYPE)


def test_stages_end_exactly_their_minutes_after_they_start():
    store, _ = _default()
    for record in order_records(store):
        for stage in STAGES:
            started, ended = record.at(stage.start), record.at(stage.end)
            if ended is None:
                continue
            minutes = (ended - started) / timedelta(minutes=1)
            assert abs(minutes - float(record.order.attributes[f"{stage.name}_minutes"])) < 1e-3
            assert started == datetime.fromisoformat(record.order.attributes[f"{stage.name}_acquired_at"])
        if record.order.state == "shipped":
            assert record.at("pick") <= record.at("start_pack") and record.at("pack") <= record.at("start_ship")


def test_resources_are_finite_and_orders_wait_for_them():
    store, _ = _default()
    intervals = reservation_intervals(store)
    capacity = {"fulfillment_picker": 2, "packing_station": 1, "shipping_dock": 1}
    assert {r: peak_holds(spans) for r, spans in intervals.items()} == capacity
    waits = []
    for record in order_records(store):
        ready = {"pick": record.at("confirm"), "pack": record.at("pick"), "ship": record.at("pack")}
        for stage in STAGES:
            if record.at(stage.start) is not None:
                waits.append(record.at(stage.start) - ready[stage.name])
    assert max(waits) > timedelta(minutes=10)


def test_metrics_derive_from_persisted_timestamps_and_reservations():
    store, job = _default()
    metrics = _metrics(store, job)
    shipped = [r for r in order_records(store) if r.order.state == "shipped"]
    on_time = sum(r.at("ship") <= datetime.fromisoformat(r.order.attributes["promised_by"]) for r in shipped)
    assert metrics["shipped"] == len(shipped)
    assert metrics["on_time_rate"] == on_time / len(shipped) and 0 < metrics["on_time_rate"] < 1
    assert metrics["mean_cycle_time"] > timedelta(minutes=11)
    assert 0 < metrics["fill_rate"] < 1
    # Busy time is the reservation intervals, which tick quantization makes longer than service.
    service = sum((r.at("ship") - r.at("start_ship") for r in shipped), timedelta(0))
    window = job.state().logical_time - START
    assert metrics["utilization"]["shipping_dock"] >= service / window
    assert all(0 < u <= 1 for u in metrics["utilization"].values())


def test_without_a_promise_there_is_no_on_time_rate():
    attributes = {k: v for k, v in WORKLOAD["attributes"].items() if k != "promise_hours"}
    store, job = _run(workload={**WORKLOAD, "horizon": {"max_cases": 8}, "attributes": attributes}, triggers=40)
    metrics = _metrics(store, job)
    assert metrics["shipped"] > 0 and metrics["on_time_rate"] is None


def test_a_run_is_reproducible_and_restart_equivalent():
    store, _ = _default()
    restarted, _ = _run(restart=True)
    assert _data(store) == _data(restarted)


def test_invariants_and_eligible_branch_claims_hold():
    _, job = _default()
    results = assess_job(job)
    assert all(r.passed is not False for r in results)
    eligible = {r.claim.claim.claim_id for r in results if r.eligible}
    assert "workload.mechanistic.decision.confirmation.cancel" in eligible


def test_a_biased_branch_draw_fails_its_frequency_claim(monkeypatch):
    original = decisions_module.draw
    monkeypatch.setattr(decisions_module, "draw", lambda *a, **k: original(*a, **k) * 0.3)
    _, job = _run()
    failed = {r.claim.claim.claim_id for r in assess_job(job) if r.passed is False}
    assert "workload.mechanistic.decision.confirmation.cancel" in failed


def test_weight_overrides_force_a_path():
    workload = {**WORKLOAD, "decisions": {"confirmation": {"cancel": 0.0}}}
    store, job = _run(workload=workload)
    triggers = Counter(e.payload["trigger"] for e in _transitions(store))
    assert triggers["cancel"] == 0 and triggers["confirm"] == triggers["allocate"]
    assert all(r.passed is not False for r in assess_job(job))
    assert check_invariants(store) == dict.fromkeys(check_invariants(store), (True, None))


def test_defaults_come_from_the_canonical_settings():
    workload = {"arrival": {"kind": "schedule", "at": ["PT0S", "PT1M"]},
                "decisions": {"confirmation": {"cancel": 0.0}}}
    store, _ = _run(workload=workload, config={"allow_substitute": False}, triggers=12)
    cases = sorted(_cases(store), key=lambda c: c.attributes["workload_index"])
    # requested_quantity 10 against 6 primary units: the first order ships 6 and is 4 short,
    # the second finds nothing (no substitution) and is stocked out.
    assert [c.state for c in cases] == ["shipped", "stocked_out"]
    assert cases[0].attributes["units_short"] == 4.0
    record = order_records(store)[0]
    assert record.at("pick") - record.at("start_pick") == timedelta(hours=1)


def _tampered(mutate) -> dict:
    store, _ = _run(workload={**WORKLOAD, "horizon": {"max_cases": 10}}, triggers=40)
    with store.transaction() as uow:
        for entity in mutate(store):
            uow.save_entity(entity)
    return {name for name, (ok, _) in check_invariants(store).items() if not ok}


def test_negative_stock_and_double_allocation_mutants_are_caught():
    def negative_stock(store):
        lot = next(e for e in store.entities() if e.entity_type == LOT_TYPE)
        lot.attributes["on_hand"] = -1.0
        return [lot]

    def double_allocation(store):
        first, second = sorted((c for c in _cases(store) if c.attributes.get("allocation_ids")),
                               key=lambda c: c.attributes["workload_index"])[:2]
        second.attributes["allocation_ids"] = [*second.attributes["allocation_ids"],
                                               *first.attributes["allocation_ids"]]
        return [second]

    def lost_units(store):
        case = next(c for c in _cases(store) if c.state == "shipped")
        case.attributes["units_short"] = float(case.attributes["units_short"]) + 1
        return [case]

    assert "stock_conservation" in _tampered(negative_stock)
    assert "allocation_exclusivity" in _tampered(double_allocation)
    assert "unit_conservation" in _tampered(lost_units)


def test_the_canonical_job_seeds_no_workload_entities():
    from sose.examples.warehouse_fulfillment.statecharts import FulfillmentOrderChart

    assert "pending" not in {s.id for s in FulfillmentOrderChart.states}
    assert "pending" in {s.id for s in WarehouseWorkloadOrderChart.states}
    store = MemoryPersistence()
    job = _job(store, "wf-canonical")
    job.initialize({})
    for index in range(5):
        job.run_trigger(trigger_id=f"t{index}")
    types = {e.entity_type for e in store.entities()}
    assert "warehouse_fulfillment_order" in types and CASE_TYPE not in types
    assert not [e for e in store.entities() if "initial_on_hand" in e.attributes]
