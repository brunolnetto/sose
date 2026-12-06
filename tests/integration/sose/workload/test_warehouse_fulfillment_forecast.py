"""#755: demand forecasts on Warehouse Fulfillment workload mode (ADR-0016 adapter).

The demand series is the customer order stream (arrivals and requested units).
Forecasts are issued online at their cutoff and stored durably; errors are
computed afterwards with the contract's rules.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta
from functools import lru_cache

import pytest

from sose.backends.simpy import SimPyBackend
from sose.examples.catalog import builtin_catalog
from sose.forecast import (
    FORECAST_TYPE,
    ForecastLeakageError,
    ForecastStatus,
    build_record,
    get,
    records,
)
from sose.forecast import registry as forecast_registry
from sose.jobs.runner import SimulationJob
from sose.persistence.memory import MemoryPersistence
from sose.persistence.sqlite import SQLitePersistence
from sose.workload import forecast as workload_forecast
from sose.workload.forecast import demand_series, evaluate
from sose.workload.ground_truth import assess_job
from sose.workload.spec import WorkloadSpec
from sose.workload.support import WorkloadRun

DEFINITION = builtin_catalog().get("warehouse_fulfillment")
CONFIG = {"tick_step": "PT30M", "picker_capacity": 4, "packing_station_capacity": 4,
          "shipping_dock_capacity": 4, "primary_on_hand": 2000, "substitute_on_hand": 100}
ORDERS = "warehouse_fulfillment.orders_requested"
UNITS = "warehouse_fulfillment.units_requested"
POLICIES = [
    {"name": "naive-orders", "target": ORDERS, "method": "naive"},
    {"name": "ma4-orders", "target": ORDERS, "method": "moving_average", "params": {"window": 4}},
    {"name": "es6-units-h2", "target": UNITS, "method": "exponential_smoothing",
     "params": {"alpha": 0.3, "window": 6}, "horizon": 2},
]
WORKLOAD = {
    "arrival": {"kind": "poisson", "rate": 4.0},
    "horizon": {"until": "PT30H"},
    "attributes": {"units": {"kind": "categorical", "weights": {"1": 0.5, "3": 0.5}}},
    "forecast": {"period": "PT1H", "policies": POLICIES},
}
TRIGGERS = 62  # 31 hours of 30-minute ticks: every one of the 30 buckets has ended
BUCKETS = 30
JOB = "wf-forecast"


def _job(store, job_id=JOB):
    return SimulationJob(job_id=job_id, definition=DEFINITION, persistence=store,
                         backend_factory=lambda at: SimPyBackend(origin=at))


def _run(store=None, *, workload=WORKLOAD, config=CONFIG, triggers=TRIGGERS, reopen=None):
    store = MemoryPersistence() if store is None else store
    job = _job(store)
    job.initialize(config, workload=workload)
    for index in range(triggers):
        if reopen is not None:
            store = reopen()
            job = _job(store)
        job.run_trigger(trigger_id=f"t{index}")
    return store, job


@lru_cache(maxsize=1)
def _default():
    return _run()


def _run_spec(job) -> WorkloadRun:
    spec = WorkloadSpec.model_validate_json(job.state().workload_json)
    return WorkloadRun(spec=spec, domain=DEFINITION.name, support=DEFINITION.workload)


def _evaluate(store, job, *, workload=WORKLOAD, config=CONFIG):
    spec = WorkloadSpec.model_validate(workload).with_seed(DEFINITION.parse_config(config).random_seed)
    run = WorkloadRun(spec=spec, domain=DEFINITION.name, support=DEFINITION.workload)
    as_of = store.simulation_position(owner_id=job.job_id).logical_time
    return {e.policy.name: e for e in evaluate(store, owner_id=job.job_id, run=run,
                                                config=DEFINITION.parse_config(config), as_of=as_of)}


def _signature(store, job_id=JOB):
    return [r.to_dict() for r in records(store, owner_id=job_id)]


# --- issue -----------------------------------------------------------------------------------


def test_every_policy_issues_one_record_per_bucket_at_its_cutoff():
    store, _ = _default()
    by_policy = {}
    for record in records(store, owner_id=JOB):
        by_policy.setdefault(record.policy.name, []).append(record)
        assert record.issued_at == record.cutoff_at
        assert all(index < record.policy.cutoff_index(record.target_index) for index, _ in record.inputs)
        entity = store.entity(FORECAST_TYPE, record.forecast_id)
        assert entity.created_at.isoformat() == record.issued_at
    # Targets t with cutoff c = t - h + 1 >= 1 and t inside the 30-bucket series.
    assert [r.target_index for r in by_policy["naive-orders"]] == list(range(1, BUCKETS))
    assert [r.target_index for r in by_policy["ma4-orders"]] == list(range(1, BUCKETS))
    assert [r.target_index for r in by_policy["es6-units-h2"]] == list(range(2, BUCKETS))


def test_first_targets_are_insufficient_data_never_imputed():
    store, _ = _default()
    ma = [r for r in records(store, owner_id=JOB) if r.policy.name == "ma4-orders"]
    assert [r.status for r in ma[:3]] == [ForecastStatus.INSUFFICIENT_DATA] * 3
    assert all(r.value is None and r.inputs == () for r in ma[:3])
    assert ma[3].status is ForecastStatus.ISSUED and [i for i, _ in ma[3].inputs] == [0, 1, 2, 3]


def test_records_carry_method_window_horizon_source_and_provenance():
    store, job = _default()
    record = get(store, owner_id=JOB, policy_name="es6-units-h2", target_index=10)
    assert record.policy.method == "exponential_smoothing"
    assert dict(record.policy.params) == {"alpha": 0.3, "window": 6}
    assert record.policy.horizon == 2 and record.policy.period_us == 3_600_000_000
    assert record.policy.origin == DEFINITION.parse_config(CONFIG).start_at.isoformat()
    assert "requested units" in record.policy.history_source
    assert record.provenance["seed"] == _run_spec(job).spec.seed
    assert len(record.provenance["workload_sha256"]) == 64


def test_every_record_recomputes_from_its_own_inputs():
    store, _ = _default()
    for record in records(store, owner_id=JOB):
        history = dict(record.inputs)
        rebuilt = build_record(record.policy, owner_id=JOB, target_index=record.target_index,
                               history=history, issued_at=_dt(record.issued_at),
                               provenance=record.provenance)
        assert rebuilt == record


def _dt(text):
    return datetime.fromisoformat(text)


def test_inputs_are_the_observed_order_stream():
    store, job = _default()
    run = _run_spec(job)
    config = DEFINITION.parse_config(CONFIG)
    target = DEFINITION.workload.forecast_targets[ORDERS]
    series = demand_series(store, owner_id=JOB, run=run, config=config, target=target, end_index=BUCKETS)
    cases = [e for e in store.entities() if e.entity_type == "warehouse_workload_order"]
    in_series = [c for c in cases if _dt(c.attributes["arrived_at"]) < config.start_at + timedelta(hours=BUCKETS)]
    assert sum(series.values()) == len(in_series) > 0
    record = get(store, owner_id=JOB, policy_name="ma4-orders", target_index=12)
    assert dict(record.inputs) == {t: series[t] for t in range(8, 12)}


# --- leakage ---------------------------------------------------------------------------------

SPLIT = 12  # hours: both schedules agree before this point and differ after it


def _schedule(after):
    before = [f"PT{h}H{m}M" for h in range(SPLIT) for m in (5, 25, 45) if (h + m) % 4]
    return {"arrival": {"kind": "schedule", "at": before + after}, "horizon": {"until": "PT24H"},
            "forecast": {"period": "PT1H", "policies": POLICIES}}


def test_forecasts_do_not_see_demand_after_their_cutoff():
    """Two worlds that share history before SPLIT and differ after it."""
    calm = _schedule([f"PT{h}H30M" for h in range(SPLIT, 24)])
    rush = _schedule([f"PT{h}H{m}M" for h in range(SPLIT, 24) for m in (1, 10, 20, 30, 40, 50)])
    worlds = []
    for workload in (calm, rush):
        store, _ = _run(workload=workload, triggers=50)
        worlds.append({(r.policy.name, r.target_index): r for r in records(store, owner_id=JOB)})
    calm_records, rush_records = worlds
    assert calm_records.keys() == rush_records.keys()
    for key, record in calm_records.items():
        other = rush_records[key]
        if _dt(record.cutoff_at) <= _dt(record.policy.origin) + timedelta(hours=SPLIT):
            assert (record.inputs, record.value, record.status) == (other.inputs, other.value, other.status)
        elif record.status is ForecastStatus.ISSUED:
            assert record.value < other.value  # the test can see a difference when there is one


def test_a_case_whose_arrival_is_not_dispatched_is_never_counted():
    store, job = _run(triggers=8)
    run = _run_spec(job)
    case = next(e for e in store.entities() if e.entity_type == "warehouse_workload_order")
    case.state = "pending"
    with store.transaction() as uow:
        uow.save_entity(case)
    with pytest.raises(ForecastLeakageError, match="before its arrival"):
        demand_series(store, owner_id=JOB, run=run, config=DEFINITION.parse_config(CONFIG),
                      target=DEFINITION.workload.forecast_targets[ORDERS], end_index=3)


def test_an_adapter_that_reads_the_forecast_bucket_is_refused(monkeypatch):
    original = workload_forecast.demand_series

    def leaky(*args, end_index, **kwargs):
        return original(*args, end_index=end_index + 1, **kwargs)

    monkeypatch.setattr(workload_forecast, "demand_series", leaky)
    with pytest.raises(ForecastLeakageError):
        _run(triggers=4)


# --- reproducibility -------------------------------------------------------------------------


def test_same_seed_and_config_reproduce_the_records():
    store, _ = _default()
    again, _ = _run()
    assert _signature(again) == _signature(store)


def test_restart_every_trigger_on_sqlite_reproduces_the_records(tmp_path):
    path = tmp_path / "wf.db"
    _run(SQLitePersistence(path), triggers=10, reopen=lambda: SQLitePersistence(path))
    durable = _signature(SQLitePersistence(path))
    assert len(durable) == 3 * 5  # cutoffs 1..5: targets 1..5 (h=1) and 2..6 (h=2)
    assert durable == _signature(_run(triggers=10)[0])


def test_restart_every_trigger_in_memory_reproduces_the_full_run():
    store, _ = _run(reopen=None)
    restarted = MemoryPersistence()
    job = _job(restarted)
    job.initialize(CONFIG, workload=WORKLOAD)
    for index in range(TRIGGERS):
        _job(restarted).run_trigger(trigger_id=f"t{index}")
    assert _signature(restarted) == _signature(store)


def test_another_seed_changes_demand_and_forecasts():
    store, _ = _run(config={**CONFIG, "random_seed": 7})
    assert _signature(store) != _signature(_default()[0])


def test_a_retried_reconcile_reissues_nothing_new(monkeypatch):
    store, job = _run(triggers=10)
    before = _signature(store)
    run = _run_spec(job)
    config = DEFINITION.parse_config(CONFIG)
    engine = _engine_at(job, store)
    workload_forecast.issue_due(store, engine, run=run, config=config)
    assert _signature(store) == before


def _engine_at(job, store):
    position = store.simulation_position(owner_id=job.job_id)
    config = DEFINITION.parse_config(CONFIG)
    _, engine = DEFINITION.build_runtime(store, config, position.logical_time,
                                         position.logical_tick, job.job_id)
    return engine


# --- evaluation ------------------------------------------------------------------------------


def test_actuals_share_unit_key_and_period_with_the_forecasts():
    store, job = _default()
    evaluation = _evaluate(store, job)
    assert {name: e.unit for name, e in evaluation.items()} == {
        "naive-orders": "orders", "ma4-orders": "orders", "es6-units-h2": "units"}
    for e in evaluation.values():
        assert e.missing == ()
        assert e.summary.policy_sha256 == e.policy.sha256


def test_errors_follow_the_contract_definitions():
    store, job = _default()
    e = _evaluate(store, job)["ma4-orders"]
    config = DEFINITION.parse_config(CONFIG)
    series = demand_series(store, owner_id=JOB, run=_run_spec(job), config=config,
                           target=DEFINITION.workload.forecast_targets[ORDERS], end_index=BUCKETS)
    issued = [r for r in records(store, owner_id=JOB)
              if r.policy.name == "ma4-orders" and r.status is ForecastStatus.ISSUED]
    errors = [r.value - series[r.target_index] for r in issued]
    assert e.summary.n == len(issued) == BUCKETS - 4
    assert e.summary.metrics["bias"] == pytest.approx(math.fsum(errors) / len(errors))
    wape = math.fsum(map(abs, errors)) / math.fsum(series[r.target_index] for r in issued)
    assert e.summary.metrics["accuracy"] == pytest.approx(1 - wape)
    assert [reason for _, reason in e.summary.excluded] == [
        f"insufficient data: window of 4 needs 4 buckets before the cutoff; only {c} exist"
        for c in (1, 2, 3)]


def test_order_count_bias_is_mechanistic_and_holds_units_bias_is_not_derivable():
    store, job = _default()
    evaluation = _evaluate(store, job)
    for name in ("naive-orders", "ma4-orders"):
        claim = evaluation[name].bias
        assert claim.eligible and evaluation[name].volume_sufficient
        assert abs(evaluation[name].summary.metrics["bias"]) <= claim.comparison_rule.tolerance
        assert any("rate 4.0 per bucket" in a for a in claim.assumptions)
    units = evaluation["es6-units-h2"]
    assert not units.bias.eligible and "no declared demand model" in units.bias.ineligibility_reason
    assert all(not e.accuracy.eligible for e in evaluation.values())


def test_buckets_not_yet_ended_have_no_actual():
    store, job = _run(triggers=21)  # 10.5 hours
    e = _evaluate(store, job)["naive-orders"]
    assert e.summary.n == 9  # targets 1..9 ended; target 10 is issued but not observed
    assert (10, "no actual observed for the bucket") in e.summary.excluded


def test_too_few_pairs_make_the_bias_claim_ineligible():
    workload = {**WORKLOAD, "forecast": {**WORKLOAD["forecast"], "min_pairs": 40}}
    store, job = _run(workload=workload, triggers=TRIGGERS)
    e = _evaluate(store, job, workload=workload)["naive-orders"]
    assert not e.volume_sufficient
    assert "below the minimum 40" in e.bias.ineligibility_reason


def test_no_demand_makes_ratio_metrics_ineligible_not_zero():
    workload = {"arrival": {"kind": "schedule", "at": ["PT40H"]}, "horizon": {"until": "PT6H"},
                "forecast": {"period": "PT1H", "policies": POLICIES[:1]}}
    store, job = _run(workload=workload, triggers=14)
    e = _evaluate(store, job, workload=workload)["naive-orders"]
    assert e.summary.metrics["bias"] == 0.0
    assert e.summary.ineligible["accuracy"] == "sum of |actual| is zero"
    assert e.summary.ineligible["mape"] == "an actual is zero"
    assert "no declared demand model" in e.bias.ineligibility_reason  # scheduled, not Poisson


def test_a_declared_policy_without_records_is_reported_missing():
    store, job = _default()
    extra = {**WORKLOAD, "forecast": {**WORKLOAD["forecast"], "policies": [
        *POLICIES, {"name": "naive-units", "target": UNITS, "method": "naive"}]}}
    e = _evaluate(store, job, workload=extra)["naive-units"]
    assert e.missing == tuple(range(1, BUCKETS)) and e.summary.n == 0


def test_origin_moves_with_start_at():
    config = {**CONFIG, "start_at": "2027-03-01T00:00:00+00:00"}
    store, _ = _run(config=config, triggers=6)
    record = get(store, owner_id=JOB, policy_name="naive-orders", target_index=2)
    assert record.policy.origin == "2027-03-01T00:00:00+00:00"
    assert record.issued_at == "2027-03-01T02:00:00+00:00"
    assert record.policy.sha256 != get(_default()[0], owner_id=JOB, policy_name="naive-orders",
                                       target_index=2).policy.sha256


# --- coexistence -----------------------------------------------------------------------------


def test_workload_ground_truth_and_invariants_still_hold_with_forecasts():
    from sose.examples.warehouse_fulfillment.workload_metrics import check_invariants

    store, job = _default()
    assert all(holds for holds, _ in check_invariants(store).values())
    assert all(r.passed is not False for r in assess_job(job))


def test_a_workload_without_forecast_issues_nothing():
    workload = {key: value for key, value in WORKLOAD.items() if key != "forecast"}
    store, _ = _run(workload=workload, triggers=10)
    assert not any(e.entity_type.startswith("sose.forecast") for e in store.entities())


def test_the_forecast_block_is_bootstrap_only():
    store, _ = _run(triggers=2)
    retuned = {**WORKLOAD, "forecast": {**WORKLOAD["forecast"], "policies": POLICIES[:1]}}
    with pytest.raises(ValueError, match="bootstrap-only"):
        _job(store).apply_config(CONFIG, workload=retuned)


def test_registry_pins_are_written_once_per_policy():
    store, _ = _default()
    pins = [e for e in store.entities() if e.entity_type == forecast_registry.POLICY_TYPE]
    assert sorted(p.attributes["policy"]["name"] for p in pins) == sorted(p["name"] for p in POLICIES)
