"""#757: pipeline forecast of the won amount in Sales Pipeline workload mode.

Forecasts are issued inside the job at each bucket's cutoff from the deals known
strictly before it; actual wins are drawn independently by the seeded workload.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta
from functools import lru_cache
from uuid import uuid4

import pytest

from sose.backends.simpy import SimPyBackend
from sose.examples.catalog import metric_domain_catalog
from sose.examples.sales_pipeline import forecast as fc
from sose.examples.sales_pipeline import vocabulary as v
from sose.examples.sales_pipeline.config import SalesPipelineConfig
from sose.examples.sales_pipeline.forecast_contract import build_record
from sose.examples.sales_pipeline.metrics import Inputs, Status, Window, measure
from sose.forecast import FORECAST_TYPE, records
from sose.forecast import build_record as build_demand_record
from sose.jobs.runner import SimulationJob
from sose.persistence.codec import dumps
from sose.persistence.memory import MemoryPersistence
from sose.workload.spec import WorkloadSpec
from sose.workload.support import WorkloadRun

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
DEFINITION = metric_domain_catalog().get(v.DOMAIN_NAME)
WORKLOAD = {
    "arrival": {"kind": "poisson", "rate": 6, "per": "P1D"},
    "horizon": {"until": "P49D"},
    "attributes": {
        "amount_minor": {"kind": "uniform", "low": 500_000, "high": 5_000_000},
        "loss_reason": {"kind": "categorical",
                        "weights": {"competitor": 0.4, "price": 0.3, "no_decision": 0.3}},
    },
}
FORECAST = {
    "period": "P7D", "buckets": 10, "horizon": 1,
    "policies": [
        {"name": "hwr", "method": "historical_win_rate", "params": {"min_closed": 3}},
        # Declared, assumed probabilities: an assumption-based proxy, never evidence.
        {"name": "sw", "method": "stage_weighted",
         "params": {"qualification": 0.2, "proposal": 0.4, "negotiation": 0.6}},
    ],
    "baseline": {"name": "naive", "method": "naive"},
    "metric_policy": "hwr",
}
CONFIG = {"rep_capacity": 8, "delays": {"expected_cycle": "P14D"}, "forecast": FORECAST}
TRIGGERS = 72
PIPELINE = ("hwr", "sw")


def _job(store, job_id="sales-fc"):
    return SimulationJob(job_id=job_id, definition=DEFINITION, persistence=store,
                         backend_factory=lambda at: SimPyBackend(origin=at))


def _run(*, seed=42, config=CONFIG, triggers=TRIGGERS, restart_every=None, store=None,
         first=0):
    store = MemoryPersistence() if store is None else store
    job = _job(store)
    if first == 0:
        job.initialize({**config, "random_seed": seed}, workload=WORKLOAD)
    for index in range(first, triggers):
        if restart_every and index % restart_every == 0:
            job = _job(store)
        job.run_trigger(trigger_id=f"t{index}")
    return store, job


def _context(job):
    state = job.state()
    config = SalesPipelineConfig.model_validate_json(state.config_json)
    spec = WorkloadSpec.model_validate_json(state.workload_json)
    return WorkloadRun(spec=spec, domain=v.DOMAIN_NAME, support=DEFINITION.workload), config


def _evaluate(store, job):
    run, config = _context(job)
    return fc.evaluate(store, owner_id=job.job_id, run=run, config=config,
                       as_of=config.start_at + TRIGGERS * timedelta(days=1)), config


@lru_cache(maxsize=1)
def _default():
    return _run()


def _forecasts(store) -> list[str]:
    kept = {fc.RECORD_TYPE, fc.POLICY_TYPE, FORECAST_TYPE, "sose.forecast_policy"}
    return sorted(dumps(e) for e in store.entities() if e.entity_type in kept)


def _data(store) -> list[str]:
    entities = sorted(store.entities(), key=lambda e: (e.entity_type, e.id))
    events = sorted(store.events(), key=lambda e: e.event_id)
    return [dumps(item) for item in (*entities, *events)]


def test_every_bucket_gets_one_durable_forecast_per_policy_before_it_starts():
    store, job = _default()
    pipeline = fc.pipeline_records(store, owner_id=job.job_id)
    baseline = records(store, owner_id=job.job_id)
    assert {r.policy.name for r in pipeline} == set(PIPELINE)
    for name in PIPELINE:
        assert [r.target_index for r in pipeline if r.policy.name == name] == list(range(1, 10))
    assert [r.target_index for r in baseline] == list(range(1, 10))
    for record in (*pipeline, *baseline):
        stored = store.entity(fc.RECORD_TYPE if record in pipeline else FORECAST_TYPE,
                              record.forecast_id)
        assert stored.created_at.isoformat() == record.issued_at == record.period_start
        assert record.data_origin == "simulated"
    issued = [r for r in pipeline if r.policy.name == "hwr" and r.value is not None]
    assert len(issued) >= 5 and any(r.snapshot for r in issued)
    # Probabilities are not outcomes: the snapshot carries stages, never a win.
    assert {i.stage for r in pipeline for i in r.snapshot} <= set(v.OPEN_STAGES)


def test_each_record_recomputes_from_the_final_store_at_its_cutoff():
    """No leakage: the final store, cut at each record's cutoff, gives the same record.

    Online, the job only had the past; offline, the store holds every later
    transition. Equality means nothing after the cutoff reached any forecast.
    """
    store, job = _default()
    run, config = _context(job)
    deals = fc.read_deals(store, owner_id=job.job_id, run=run)
    policies, baseline = fc.declared(config)
    by_name = {p.name: p for p in policies}
    for record in fc.pipeline_records(store, owner_id=job.job_id):
        known = fc.known_before(deals, datetime.fromisoformat(record.cutoff_at), "USD")
        rebuilt = build_record(by_name[record.policy.name], owner_id=job.job_id,
                               target_index=record.target_index,
                               snapshot=fc.snapshot(record.policy, known, record.target_index),
                               rates=fc.stage_rates(known),
                               issued_at=datetime.fromisoformat(record.issued_at),
                               provenance=record.provenance)
        assert rebuilt == record
    for record in records(store, owner_id=job.job_id):
        cutoff = record.target_index
        known = fc.known_before(deals, config.start_at + cutoff * timedelta(days=7), "USD")
        history = fc.won_series(known, origin=config.start_at, period=timedelta(days=7),
                                end_index=cutoff)
        assert build_demand_record(baseline, owner_id=job.job_id, target_index=cutoff,
                                   history=history,
                                   issued_at=datetime.fromisoformat(record.issued_at),
                                   provenance=record.provenance) == record


def test_actuals_are_the_independently_drawn_wins_and_errors_follow_the_contract():
    store, job = _default()
    evaluation, config = _evaluate(store, job)
    wins = [e for e in store.events() if e.name == "entity.state_transition"
            and e.payload["trigger"] == "win"]
    amounts = {e.entity_id: store.entity("sales_workload_deal", e.entity_id).attributes[
        "amount_minor"] for e in wins}
    for t, actual in evaluation.actuals.items():
        start = config.start_at + t * timedelta(days=7)
        expected = sum(amounts[e.entity_id] for e in wins
                       if start <= e.occurred_at < start + timedelta(days=7))
        assert actual.value == expected
    hwr = evaluation.result("hwr")
    pairs = [(r.value, evaluation.actuals[r.target_index].value) for r in hwr.records
             if r.value is not None]
    wape = sum(abs(f - a) for f, a in pairs) / sum(abs(a) for _, a in pairs)
    assert hwr.summary.n == len(pairs) and hwr.summary.metrics["accuracy"] == pytest.approx(
        1 - wape)
    assert hwr.summary.metrics["bias"] == pytest.approx(
        sum(f - a for f, a in pairs) / len(pairs))
    assert (hwr.evidence, evaluation.result("sw").evidence) == ("inferable", "assumption_proxy")
    assert hwr.missing == evaluation.baseline.missing == ()
    metric = measure(None, "sales.forecast_accuracy",
                     Window(config.start_at, config.start_at + timedelta(days=70)),
                     Inputs(forecast=evaluation))
    assert metric.status is Status.VALUE
    assert metric.value == pytest.approx(1 - wape)


# Published seed matrix (simulated output, never evidence). The historical win-rate
# forecast is worse than the naive baseline for seeds 1 and 3, better for seed 2.
SEED_MATRIX = [(1, "worse", "worse"), (2, "better", "better"), (3, "worse", "better")]


@pytest.mark.parametrize(("seed", "hwr", "sw"), SEED_MATRIX)
def test_the_seed_matrix_publishes_worse_and_better_than_baseline(seed, hwr, sw):
    store, job = _run(seed=seed)
    evaluation, _ = _evaluate(store, job)
    verdicts = {c.policy: c.verdict for c in evaluation.comparisons}
    assert verdicts == {"hwr": hwr, "sw": sw}
    for comparison in evaluation.comparisons:
        assert comparison.baseline == "naive" and len(comparison.buckets) >= 5
        better = comparison.policy_mae < comparison.baseline_mae
        assert better == (comparison.verdict == "better")


def test_the_matrix_contains_a_negative_result():
    assert any("worse" in row for row in SEED_MATRIX)


def test_a_restarted_job_issues_the_same_forecasts_in_memory():
    store, _ = _default()
    restarted, _ = _run(restart_every=5)
    assert _data(restarted) == _data(store)
    assert _forecasts(restarted) == _forecasts(store)


def _sqlite(tmp_path, namespace):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    return SQLiteIncrementalPersistence(tmp_path / f"{namespace}.sqlite")


def _postgres(tmp_path, namespace):
    from sose.persistence.postgres import PostgresPersistence

    return PostgresPersistence(DSN, namespace=namespace)


@pytest.mark.parametrize("factory", [
    pytest.param(_sqlite, id="sqlite"),
    pytest.param(_postgres, id="postgres",
                 marks=pytest.mark.skipif(not DSN, reason="SOSE_TEST_POSTGRES_DSN required")),
])
def test_restart_on_a_durable_store_reproduces_the_forecasts(factory, tmp_path):
    namespace = f"sales_fc_{uuid4().hex[:12]}"
    triggers = 30
    expected = _forecasts(_run(triggers=triggers)[0])
    first = factory(tmp_path, namespace)
    try:
        _run(triggers=17, store=first)
    finally:
        getattr(first, "close", lambda: None)()
    reopened = factory(tmp_path, namespace)
    try:
        _run(triggers=triggers, store=reopened, first=17)
        assert _forecasts(reopened) == expected and len(expected) > 6
        _job(reopened).run_trigger(trigger_id=f"t{triggers - 1}")  # replay writes nothing
        assert _forecasts(reopened) == expected
    finally:
        getattr(reopened, "close", lambda: None)()


def test_the_forecast_block_cannot_be_retuned_after_the_run_started():
    """The block is bootstrap-only; the registry pin refuses a retuned policy as well."""
    _, job = _run(triggers=10)
    retuned = {**FORECAST, "policies": [{**FORECAST["policies"][0], "params": {"min_closed": 1}},
                                        FORECAST["policies"][1]]}
    with pytest.raises(ValueError, match="bootstrap-only after initialization: forecast"):
        job.apply_config({**CONFIG, "random_seed": 42, "forecast": retuned})


def test_a_canonical_run_ignores_the_block_and_issues_nothing():
    store = MemoryPersistence()
    job = _job(store, "sales-canonical")
    job.initialize({"forecast": FORECAST})
    for index in range(30):
        job.run_tick(trigger_id=f"sales-{index}")
    assert _forecasts(store) == []
