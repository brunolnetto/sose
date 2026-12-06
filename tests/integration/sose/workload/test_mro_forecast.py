"""#756: maintenance demand forecasts on MRO workload mode (ADR-0016 adapter).

Admissibility first: the demand series (work requests and their requested
repair minutes) comes from the seeded arrival process and is the same whatever
the operation does or forecasts. Then temporal isolation, evaluation against a
declared naive baseline, a seed matrix and restart reproduction.
"""
from __future__ import annotations

import math
import os
from datetime import datetime, timedelta
from functools import lru_cache
from uuid import uuid4

import pytest

from sose.backends.simpy import SimPyBackend
from sose.examples.catalog import builtin_catalog
from sose.examples.mro.workload import CASE_TYPE
from sose.forecast import ForecastLeakageError, ForecastStatus, build_record, records
from sose.jobs.runner import SimulationJob
from sose.persistence.memory import MemoryPersistence
from sose.persistence.sqlite import SQLitePersistence
from sose.workload import forecast as workload_forecast
from sose.workload.forecast import demand_series, evaluate
from sose.workload.ground_truth import assess_job
from sose.workload.spec import WorkloadSpec
from sose.workload.support import WorkloadRun

DEFINITION = builtin_catalog().get("mro")
ORDERS = "mro.work_orders_requested"
MINUTES = "mro.repair_minutes_requested"
CONFIG = {"tick_step": "PT1H", "technician_capacity": 6, "maintenance_bay_capacity": 4,
          "quantity": 100.0}
POLICIES = [
    {"name": "naive-orders", "target": ORDERS, "method": "naive"},
    {"name": "ma4-orders", "target": ORDERS, "method": "moving_average", "params": {"window": 4},
     "baseline": "naive-orders"},
    {"name": "naive-minutes", "target": MINUTES, "method": "naive"},
    {"name": "es6-minutes", "target": MINUTES, "method": "exponential_smoothing",
     "params": {"alpha": 0.3, "window": 6}, "baseline": "naive-minutes"},
]
FORECAST = {"period": "PT2H", "policies": POLICIES}
WORKLOAD = {
    "arrival": {"kind": "poisson", "rate": 3.0},
    "horizon": {"until": "PT48H"},
    "attributes": {"repair_minutes": {"kind": "uniform", "low": 60, "high": 240},
                   "priority": {"kind": "categorical", "weights": {"AOG": 0.2, "ROUTINE": 0.8}}},
    "forecast": FORECAST,
}
BUCKETS = 24  # 48 hours of 2-hour buckets
TRIGGERS = 50  # every bucket has ended
JOB = "mro-forecast"
DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")


def _job(store, job_id=JOB):
    return SimulationJob(job_id=job_id, definition=DEFINITION, persistence=store,
                         backend_factory=lambda at: SimPyBackend(origin=at))


def _run(store=None, *, workload=WORKLOAD, config=CONFIG, triggers=TRIGGERS, reopen=None):
    store = MemoryPersistence() if store is None else store
    job = _job(store)
    job.initialize(config, workload=workload)
    for index in range(triggers):
        if reopen is not None:
            store = reopen(store)
            job = _job(store)
        job.run_trigger(trigger_id=f"t{index}")
    return store, job


@lru_cache(maxsize=1)
def _default():
    return _run()


def _run_spec(job) -> WorkloadRun:
    spec = WorkloadSpec.model_validate_json(job.state().workload_json)
    return WorkloadRun(spec=spec, domain=DEFINITION.name, support=DEFINITION.workload)


def _series(store, job, target, *, config=CONFIG, end_index=BUCKETS):
    return demand_series(store, owner_id=job.job_id, run=_run_spec(job),
                         config=DEFINITION.parse_config(config),
                         target=DEFINITION.workload.forecast_targets[target], end_index=end_index)


def _evaluate(store, job, *, config=CONFIG):
    as_of = store.simulation_position(owner_id=job.job_id).logical_time
    return {e.policy.name: e for e in evaluate(store, owner_id=job.job_id, run=_run_spec(job),
                                                config=DEFINITION.parse_config(config), as_of=as_of)}


def _signature(store, job_id=JOB):
    return [r.to_dict() for r in records(store, owner_id=job_id)]


def _cases(store):
    cases = [e for e in store.entities() if e.entity_type == CASE_TYPE]
    return sorted(cases, key=lambda c: c.attributes["arrived_at"])


def _dt(text):
    return datetime.fromisoformat(text)


# --- admissibility: the demand series is independent of the operation and the forecast ----------


def test_mro_declares_two_demand_targets_and_refuses_foreign_ones():
    described = DEFINITION.describe_config()["workload"]["forecast_targets"]
    assert described[ORDERS]["unit"] == "work_orders" and described[ORDERS]["poisson_counts"]
    assert described[MINUTES]["unit"] == "technician_minutes"
    assert not described[MINUTES]["poisson_counts"]
    foreign = {**WORKLOAD, "forecast": {"period": "PT2H", "policies": [
        {"name": "x", "target": "warehouse_fulfillment.orders_requested", "method": "naive"}]}}
    with pytest.raises(ValueError, match="has no forecast target"):
        DEFINITION.workload.validate(WorkloadSpec.model_validate(foreign), domain="mro")


def test_demand_is_the_request_stream_not_throughput():
    store, job = _default()
    config = DEFINITION.parse_config(CONFIG)
    end = config.start_at + timedelta(hours=48)
    requested = [c for c in _cases(store) if _dt(c.attributes["arrived_at"]) < end]
    assert sum(_series(store, job, ORDERS).values()) == len(requested) > 0
    assert sum(_series(store, job, MINUTES).values()) == pytest.approx(
        math.fsum(float(c.attributes["repair_minutes"]) for c in requested))
    closed = [c for c in requested if c.state == "closed"]
    # Cancellations and work still in progress are demand that is not throughput.
    assert 0 < len(closed) < len(requested)


def test_the_series_does_not_depend_on_capacity_stock_or_planning_decisions():
    """A starved, cancel-heavy operation sees exactly the same demand."""
    store, job = _default()
    starved_config = {**CONFIG, "technician_capacity": 1, "maintenance_bay_capacity": 1,
                      "quantity": 1.0, "release_delay": "PT3H"}
    starved_workload = {**WORKLOAD, "decisions": {"planning": {"release": 0.1, "cancel": 0.9}}}
    other, other_job = _run(workload=starved_workload, config=starved_config)
    for target in (ORDERS, MINUTES):
        assert _series(other, other_job, target, config=starved_config) == _series(store, job, target)
    states = {c.state for c in _cases(store)}, {c.state for c in _cases(other)}
    assert states[0] != states[1]  # the operation did change


def test_forecasting_does_not_change_the_operation():
    store, _ = _default()
    plain = {key: value for key, value in WORKLOAD.items() if key != "forecast"}
    other, _ = _run(workload=plain)
    assert not any(e.entity_type.startswith("sose.forecast") for e in other.entities())

    def view(cases):
        return [(c.state, c.attributes) for c in cases]

    assert view(_cases(other)) == view(_cases(store))


def test_the_forecast_is_not_a_copy_of_the_configured_rate():
    store, job = _default()
    observed = _series(store, job, ORDERS)
    ma = [r for r in records(store, owner_id=JOB)
          if r.policy.name == "ma4-orders" and r.status is ForecastStatus.ISSUED]
    assert len({r.value for r in ma}) > 3  # moves with the observed history
    for r in ma:
        assert r.value == pytest.approx(sum(observed[i] for i, _ in r.inputs) / 4)
        assert dict(r.inputs) == {i: observed[i] for i in range(r.target_index - 4, r.target_index)}


# --- issue and records ---------------------------------------------------------------------------


def test_every_policy_issues_one_record_per_bucket_at_its_cutoff():
    store, _ = _default()
    by_policy = {}
    for record in records(store, owner_id=JOB):
        by_policy.setdefault(record.policy.name, []).append(record.target_index)
        assert record.issued_at == record.cutoff_at == record.period_start
        assert all(index < record.target_index for index, _ in record.inputs)
        assert record.provenance["seed"] == DEFINITION.parse_config(CONFIG).random_seed
    assert by_policy == {p["name"]: list(range(1, BUCKETS)) for p in POLICIES}


def test_every_record_recomputes_from_its_own_inputs():
    store, _ = _default()
    for record in records(store, owner_id=JOB):
        assert build_record(record.policy, owner_id=JOB, target_index=record.target_index,
                            history=dict(record.inputs), issued_at=_dt(record.issued_at),
                            provenance=record.provenance) == record


# --- temporal isolation ----------------------------------------------------------------------------

SPLIT = 12  # hours: both schedules agree before SPLIT and differ after it


def _schedule(after):
    before = [f"PT{h}H{m}M" for h in range(SPLIT) for m in (10, 40) if (h + m) % 3]
    return {"arrival": {"kind": "schedule", "at": before + after}, "horizon": {"until": "PT24H"},
            "forecast": FORECAST}


def test_forecasts_do_not_see_demand_after_their_cutoff():
    calm = _schedule([f"PT{h}H30M" for h in range(SPLIT, 24)])
    rush = _schedule([f"PT{h}H{m}M" for h in range(SPLIT, 24) for m in (5, 15, 25, 35, 45, 55)])
    worlds = []
    for workload in (calm, rush):
        store, _ = _run(workload=workload, triggers=26)
        worlds.append({(r.policy.name, r.target_index): r for r in records(store, owner_id=JOB)})
    calm_records, rush_records = worlds
    assert calm_records.keys() == rush_records.keys()
    later = 0
    for key, record in calm_records.items():
        other = rush_records[key]
        if _dt(record.cutoff_at) <= _dt(record.policy.origin) + timedelta(hours=SPLIT):
            assert (record.inputs, record.value, record.status) == (
                other.inputs, other.value, other.status)
        elif record.status is ForecastStatus.ISSUED and record.policy.target == ORDERS:
            later += 1
            assert record.value < other.value
    assert later > 0


def test_a_series_read_at_a_past_cutoff_ignores_every_later_arrival():
    """After the run every work order exists; the reader must still stop at the cutoff."""
    store, job = _default()
    origin = DEFINITION.parse_config(CONFIG).start_at
    arrivals = [_dt(c.attributes["arrived_at"]) for c in _cases(store)]
    for cutoff in range(1, BUCKETS):
        counted = [(a - origin) // timedelta(hours=2) for a in arrivals
                   if a < origin + timedelta(hours=2 * cutoff)]
        expected = {k: float(counted.count(k)) for k in range(cutoff)}
        assert _series(store, job, ORDERS, end_index=cutoff) == expected


def test_evaluation_as_of_a_past_time_equals_the_run_stopped_there():
    """Actuals of buckets that had not ended by ``as_of`` stay hidden."""
    store, job = _default()
    stopped, stopped_job = _run(triggers=21)
    as_of = stopped.simulation_position(owner_id=JOB).logical_time
    late = {e.policy.name: e for e in evaluate(store, owner_id=JOB, run=_run_spec(job),
                                                config=DEFINITION.parse_config(CONFIG), as_of=as_of)}
    for name, e in _evaluate(stopped, stopped_job).items():
        assert late[name].summary.metrics == e.summary.metrics
        assert late[name].versus_baseline == e.versus_baseline


def test_a_case_whose_arrival_is_not_dispatched_is_never_counted():
    store, job = _run(triggers=6)
    case = _cases(store)[0]
    case.state = "pending"
    with store.transaction() as uow:
        uow.save_entity(case)
    with pytest.raises(ForecastLeakageError, match="before its arrival"):
        _series(store, job, ORDERS, end_index=2)


def test_an_adapter_that_reads_the_forecast_bucket_is_refused(monkeypatch):
    original = workload_forecast.demand_series

    def leaky(*args, end_index, **kwargs):
        return original(*args, end_index=end_index + 1, **kwargs)

    monkeypatch.setattr(workload_forecast, "demand_series", leaky)
    with pytest.raises(ForecastLeakageError):
        _run(triggers=4)


def test_actuals_are_observed_only_after_their_bucket_ends():
    store, job = _run(triggers=21)  # 21 hours: buckets 0..9 ended, bucket 10 is open
    e = _evaluate(store, job)["naive-orders"]
    assert e.summary.n == 9
    assert (10, "no actual observed for the bucket") in e.summary.excluded


# --- evaluation against actuals and the declared baseline ---------------------------------------------


def test_errors_and_the_baseline_are_computed_on_equivalent_buckets():
    store, job = _default()
    evaluation = _evaluate(store, job)
    observed = {ORDERS: _series(store, job, ORDERS), MINUTES: _series(store, job, MINUTES)}

    def errors(name):
        policy = next(p for p in POLICIES if p["name"] == name)
        return {r.target_index: r.value - observed[policy["target"]][r.target_index]
                for r in records(store, owner_id=JOB)
                if r.policy.name == name and r.status is ForecastStatus.ISSUED}

    for name, unit in (("naive-orders", "work_orders"), ("ma4-orders", "work_orders"),
                       ("naive-minutes", "technician_minutes"), ("es6-minutes", "technician_minutes")):
        e, own = evaluation[name], errors(name)
        assert e.unit == unit and e.missing == () and e.summary.n == len(own)
        assert e.summary.metrics["mae"] == pytest.approx(math.fsum(map(abs, own.values())) / len(own))
        assert e.summary.metrics["bias"] == pytest.approx(math.fsum(own.values()) / len(own))
    for name, baseline, first in (("ma4-orders", "naive-orders", 4), ("es6-minutes", "naive-minutes", 6)):
        comparison, own, base = evaluation[name].versus_baseline, errors(name), errors(baseline)
        assert comparison.baseline == baseline
        assert comparison.baseline_sha256 == evaluation[baseline].policy.sha256
        assert comparison.buckets == tuple(range(first, BUCKETS))  # common buckets only
        mae = math.fsum(abs(own[t]) for t in comparison.buckets)
        base_mae = math.fsum(abs(base[t]) for t in comparison.buckets)
        assert comparison.metrics["relative_mae"] == pytest.approx(mae / base_mae)
    assert evaluation["naive-orders"].versus_baseline is None


def test_count_bias_is_mechanistic_minutes_bias_and_accuracy_are_not():
    store, job = _default()
    evaluation = _evaluate(store, job)
    for name in ("naive-orders", "ma4-orders"):
        claim = evaluation[name].bias
        assert claim.eligible and evaluation[name].volume_sufficient
        assert abs(evaluation[name].summary.metrics["bias"]) <= claim.comparison_rule.tolerance
        assert any("rate 6.0 per bucket" in a for a in claim.assumptions)
    assert "no declared demand model" in evaluation["es6-minutes"].bias.ineligibility_reason
    assert all(not e.accuracy.eligible for e in evaluation.values())


def _shape(per_bucket):
    """One work order per entry of ``per_bucket[k]`` inside 2-hour bucket ``k``."""
    at = [f"PT{2 * k}H{m}M" for k, count in enumerate(per_bucket) for m in range(1, 1 + 10 * count, 10)]
    return {"arrival": {"kind": "schedule", "at": at}, "horizon": {"until": f"PT{2 * len(per_bucket)}H"},
            "forecast": {"period": "PT2H", "policies": POLICIES[:2]}}


@pytest.mark.parametrize(("per_bucket", "relative_mae"), [
    pytest.param([3] * 10, None, id="stable"),            # both exact: no ratio to report
    pytest.param(list(range(1, 11)), 2.5, id="trend"),     # the moving average lags a trend
    # One spike costs naive 6 twice and the moving average 6 once plus 1.5 four times.
    pytest.param([3, 3, 3, 3, 3, 9, 3, 3, 3, 3], 1.0, id="shock"),
    pytest.param([2, 4] * 5, 0.5, id="noise"),             # averaging cancels alternation
])
def test_trend_stability_shock_and_noise_series(per_bucket, relative_mae):
    workload = _shape(per_bucket)
    store, job = _run(workload=workload, triggers=2 * len(per_bucket) + 2)
    assert list(_series(store, job, ORDERS, end_index=len(per_bucket)).values()) == per_bucket
    comparison = _evaluate(store, job)["ma4-orders"].versus_baseline
    assert comparison.n == len(per_bucket) - 4
    assert comparison.metrics.get("relative_mae") == (
        None if relative_mae is None else pytest.approx(relative_mae))
    assert comparison.beats_baseline is (None if relative_mae is None else relative_mae < 1)


def test_empty_buckets_are_zero_demand_not_missing_data():
    workload = _shape([2, 0, 0, 3, 0, 1, 0, 0])
    store, job = _run(workload=workload, triggers=18)
    assert _series(store, job, ORDERS, end_index=8) == dict(enumerate([2.0, 0, 0, 3, 0, 1, 0, 0]))
    e = _evaluate(store, job)["ma4-orders"]
    assert e.missing == () and e.summary.n == 4
    assert e.summary.ineligible["mape"] == "an actual is zero"


# --- seed matrix and reproducibility ------------------------------------------------------------------

# Paired relative MAE of ma4-orders against naive-orders, by seed: pinned outputs of
# this configuration. Seed 8 is a case where the forecast is worse than its baseline.
SEED_MATRIX = {1: 0.8108974358974359, 3: 0.7426470588235294, 8: 1.2115384615384615}


@pytest.mark.parametrize("seed", sorted(SEED_MATRIX))
def test_seed_matrix_reproduces_each_outcome(seed):
    config = {**CONFIG, "random_seed": seed}
    store, job = _run(config=config)
    comparison = _evaluate(store, job, config=config)["ma4-orders"].versus_baseline
    assert comparison.metrics["relative_mae"] == pytest.approx(SEED_MATRIX[seed], rel=1e-12)
    assert comparison.beats_baseline is (SEED_MATRIX[seed] < 1)


def test_seed_matrix_contains_a_forecast_worse_than_its_baseline():
    assert any(value > 1 for value in SEED_MATRIX.values())
    assert any(value < 1 for value in SEED_MATRIX.values())


def test_same_seed_and_config_reproduce_the_records():
    assert _signature(_run()[0]) == _signature(_default()[0])


def test_restart_every_trigger_on_sqlite_reproduces_the_records(tmp_path):
    path = tmp_path / "mro.db"
    _run(SQLitePersistence(path), triggers=8, reopen=lambda _: SQLitePersistence(path))
    durable = _signature(SQLitePersistence(path))
    assert len(durable) == 4 * 4  # cutoffs 1..4
    assert durable == _signature(_run(triggers=8)[0])


@pytest.mark.skipif(not DSN, reason="SOSE_TEST_POSTGRES_DSN required")
def test_restart_every_trigger_on_postgres_reproduces_the_records():
    from sose.persistence.postgres import PostgresPersistence

    namespace = f"mro_fc_{uuid4().hex[:12]}"

    def reopen(previous):
        previous.close()
        return PostgresPersistence(DSN, namespace=namespace)

    store, job = _run(PostgresPersistence(DSN, namespace=namespace), triggers=12, reopen=reopen)
    try:
        assert _signature(store) == _signature(_run(triggers=12)[0])
        assert _evaluate(store, job)["ma4-orders"].summary.n == 2  # targets 4 and 5 have ended
    finally:
        store.close()


def test_the_workload_ground_truth_still_holds_with_forecasts():
    _, job = _default()
    assert all(result.passed is not False for result in assess_job(job))
