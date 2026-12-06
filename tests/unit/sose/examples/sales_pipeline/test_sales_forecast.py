"""#757: the Sales Pipeline forecast contract, its cutoff view and its comparison rules."""
from __future__ import annotations

import dataclasses
import math
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from sose.examples.sales_pipeline import forecast as fc
from sose.examples.sales_pipeline.config import SalesPipelineConfig
from sose.examples.sales_pipeline.forecast_contract import (
    PipelinePolicy,
    PipelineRecord,
    SnapshotItem,
    StageRate,
    build_record,
    forecast_id,
)
from sose.examples.sales_pipeline.history import Transition
from sose.examples.sales_pipeline.metrics import Inputs, Status, Window, measure
from sose.forecast import (
    Actual,
    ForecastConflictError,
    ForecastContractError,
    ForecastPolicy,
    ForecastStatus,
)
from sose.forecast import (
    build_record as build_demand_record,
)
from sose.persistence.memory import MemoryPersistence

ORIGIN = datetime(2026, 1, 1, tzinfo=UTC)
DAY = timedelta(days=1)
WEEK = 7 * DAY
SHA = "c" * 64
STAMP = {"config_sha256": SHA, "workload_sha256": None, "seed": 3}
HWR = PipelinePolicy(name="hwr", target="sales.won_amount", method="historical_win_rate",
                     params={"min_closed": 2}, horizon=1, origin=ORIGIN.isoformat(),
                     period_us=WEEK // timedelta(microseconds=1), history_source="deals")
SW = dataclasses.replace(HWR, name="sw", method="stage_weighted",
                         params={"qualification": 0.1, "proposal": 0.5, "negotiation": 0.8})
RATES = (StageRate("qualification", 1, 4), StageRate("proposal", 1, 2),
         StageRate("negotiation", 1, 2))
FORECAST = {
    "period": "P7D", "buckets": 6,
    "policies": [{"name": "hwr", "method": "historical_win_rate", "params": {"min_closed": 2}},
                 {"name": "sw", "method": "stage_weighted",
                  "params": {"qualification": 0.1, "proposal": 0.5, "negotiation": 0.8}}],
    "baseline": {"name": "naive", "method": "naive"}, "metric_policy": "hwr",
}


def _at(days: float) -> datetime:
    return ORIGIN + days * DAY


def _item(deal: str, stage: str = "proposal", amount: int = 1_000, close: float = 15):
    return SnapshotItem(deal, stage, amount, _at(close).isoformat())


def _record(policy=HWR, *, target=2, snapshot=None, rates=RATES):
    snapshot = (_item("a"), _item("b", "negotiation", 2_000)) if snapshot is None else snapshot
    return build_record(policy, owner_id="job", target_index=target, snapshot=snapshot,
                        rates=rates, issued_at=policy.period_start(target), provenance=STAMP)


def _deal(deal_id: str, *events: tuple[float, str, str], amount: int = 1_000,
          close: float = 15) -> fc.DealLog:
    transitions = tuple(Transition(_at(day), trigger, "", to) for day, trigger, to in events)
    return fc.DealLog(deal_id, amount, "rep-1", _at(close).isoformat(), transitions)


# --- contract -----------------------------------------------------------------------------


def test_methods_and_record_identity():
    hwr, sw = _record(), _record(SW)
    assert hwr.value == math.fsum([0.5 * 1_000, 0.5 * 2_000])
    assert sw.value == math.fsum([0.5 * 1_000, 0.8 * 2_000])
    assert (hwr.probability_source, sw.probability_source) == (
        "closed_deals_before_cutoff", "declared_assumption")
    assert sw.stage_rates == () and hwr.stage_rates == RATES
    assert hwr.forecast_id == forecast_id("job", "hwr", 2) != forecast_id("job", "hwr", 3)
    assert (hwr.cutoff_at, hwr.period_end) == (_at(14).isoformat(), _at(21).isoformat())
    assert PipelineRecord.from_dict(hwr.to_dict()) == hwr
    assert hwr.data_origin == "simulated" and hwr.policy.kind == "pipeline"


def test_too_few_closed_deals_is_insufficient_data_never_imputed():
    record = _record(rates=(StageRate("qualification", 1, 4), StageRate("proposal", 0, 1),
                            StageRate("negotiation", 0, 0)))
    assert (record.status, record.value) == (ForecastStatus.INSUFFICIENT_DATA, None)
    assert "['proposal', 'negotiation']" in record.reason
    empty = _record(snapshot=())
    assert (empty.status, empty.value) == (ForecastStatus.ISSUED, 0.0)


@pytest.mark.parametrize(("change", "message"), [
    ({"params": {"min_closed": 0}}, "min_closed"),
    ({"params": {"min_closed": True}}, "min_closed"),
    ({"method": "stage_weighted", "params": {"proposal": 0.5}}, "each of"),
    ({"method": "stage_weighted", "params": {"qualification": 1.5, "proposal": 0.5,
                                             "negotiation": 0.5}}, "each of"),
    ({"method": "naive", "params": {}}, "unknown pipeline forecast method"),
    ({"target": "sales.bookings"}, "target"),
    ({"kind": "demand"}, "kind pipeline"),
    ({"horizon": 0}, "horizon"),
    ({"period_us": True}, "period_us"),
    ({"origin": "2026-01-01T00:00:00"}, "timezone-aware"),
    ({"origin": "soon"}, "ISO-8601"),
    ({"history_source": " "}, "history_source"),
])
def test_a_policy_refuses_what_the_contract_does_not_define(change, message):
    with pytest.raises(ForecastContractError, match=message):
        dataclasses.replace(HWR, **change)


@pytest.mark.parametrize(("change", "message"), [
    ({"value": 1.0}, "do not recompute"),
    ({"status": "insufficient_data"}, "do not recompute"),
    ({"snapshot": [["b", "proposal", 1, _at(15).isoformat()],
                   ["a", "proposal", 1, _at(15).isoformat()]]}, "unique and ordered"),
    ({"snapshot": [["a", "proposal", 1, _at(15).isoformat()],
                   ["a", "proposal", 1, _at(15).isoformat()]]}, "unique and ordered"),
    ({"snapshot": [["a", "closed_won", 1, _at(15).isoformat()]]}, "open stage"),
    ({"snapshot": [["a", "proposal", 0, _at(15).isoformat()]]}, "positive amount"),
    ({"snapshot": [["a", "proposal", 1, _at(22).isoformat()]]}, "outside the target"),
    ({"stage_rates": []}, "stage_rates"),
    ({"stage_rates": [["qualification", 3, 2], ["proposal", 1, 2], ["negotiation", 1, 2]]},
     "stage_rates"),
    ({"probability_source": "declared_assumption"}, "probability_source"),
    ({"forecast_id": "x"}, "forecast_id"),
    ({"policy_sha256": SHA}, "policy_sha256"),
    ({"owner_id": " "}, "owner_id"),
    ({"data_origin": "empirical"}, "data origin"),
    ({"issued_at": _at(13).isoformat()}, "issued_at"),
    ({"period_end": _at(22).isoformat()}, "recompute"),
    ({"target_index": -1, "forecast_id": forecast_id("job", "hwr", -1)}, "first forecastable"),
    ({"provenance": {"seed": 1}}, "config_sha256"),
    ({"generated_at": "now"}, "wall-clock"),
    ({"policy": None}, "malformed"),
])
def test_a_record_refuses_tampering_on_read(change, message):
    data = {**_record().to_dict(), **change}
    with pytest.raises(ForecastContractError, match=message):
        PipelineRecord.from_dict(data)


def test_an_overdue_deal_is_forecast_in_the_cutoff_bucket():
    assert HWR.assigned_bucket(_at(3), cutoff=2) == 2
    assert HWR.assigned_bucket(_at(15), cutoff=2) == 2
    assert HWR.assigned_bucket(_at(21), cutoff=2) == 3


# --- cutoff view ---------------------------------------------------------------------------

CUTOFF = _at(14)
DEALS = (
    # Won exactly at the cutoff: still open strictly before it; the win is bucket 2's actual.
    _deal("won-at-cutoff", (2, "convert", "qualification"), (5, "propose", "proposal"),
          (14, "win", "closed_won"), amount=5_000),
    # Converted at the cutoff: not yet an opportunity.
    _deal("converted-at-cutoff", (14, "convert", "qualification")),
    # Moves to negotiation after the cutoff: proposal as known before it.
    _deal("moves-later", (3, "convert", "qualification"), (8, "propose", "proposal"),
          (16, "negotiate", "negotiation"), (20, "win", "closed_won")),
    # Expected to close after the target bucket.
    _deal("later-close", (4, "convert", "qualification"), close=30),
    # Closed before the cutoff: the history the win rates come from.
    _deal("won-early", (1, "convert", "qualification"), (3, "propose", "proposal"),
          (6, "negotiate", "negotiation"), (9, "win", "closed_won"), amount=7_000),
    _deal("lost-early", (1, "convert", "qualification"), (4, "lose", "closed_lost")),
    _deal("lost-in-proposal", (1, "convert", "qualification"), (2, "propose", "proposal"),
          (12, "lose", "closed_lost")),
    _deal("not-converted", (1, "arrive", "new"), (2, "work", "working")),
)


def test_the_forecast_sees_only_facts_strictly_before_its_cutoff():
    known = fc.known_before(DEALS, CUTOFF, "USD")
    assert [o.id for o in known] == ["won-at-cutoff", "moves-later", "later-close", "won-early",
                                     "lost-early", "lost-in-proposal"]
    assert all(t.at < CUTOFF for o in known for t in o.transitions)
    snapshot = fc.snapshot(HWR, known, 2)
    assert [(i.deal_id, i.stage, i.amount_minor) for i in snapshot] == [
        ("moves-later", "proposal", 1_000), ("won-at-cutoff", "proposal", 5_000)]
    assert fc.stage_rates(known) == (StageRate("qualification", 1, 3),
                                     StageRate("proposal", 1, 2), StageRate("negotiation", 1, 1))


def test_the_won_amount_series_reads_wins_only_before_its_end():
    known = fc.known_before(DEALS, _at(21), "USD")
    series = fc.won_series(known, origin=ORIGIN, period=WEEK, end_index=2)
    assert series == {0: 0.0, 1: 7_000.0}
    later = fc.won_series(fc.known_before(DEALS, _at(28), "USD"), origin=ORIGIN, period=WEEK,
                          end_index=3)
    assert later == {0: 0.0, 1: 7_000.0, 2: 6_000.0}


def test_retuning_a_pipeline_policy_and_rewriting_a_record_are_refused():
    store = MemoryPersistence()
    record = _record()
    with store.transaction(owner_id="job") as uow:
        fc.issue_pipeline(uow, record, at=CUTOFF)
        fc.issue_pipeline(uow, record, at=CUTOFF)  # a retry is a no-op
    assert fc.pipeline_records(store, owner_id="job") == (record,)
    assert fc.pipeline_records(store, owner_id="other") == ()
    retuned = _record(dataclasses.replace(HWR, params={"min_closed": 1}))
    with pytest.raises(ForecastConflictError, match="pinned"), \
            store.transaction(owner_id="job") as uow:
        fc.issue_pipeline(uow, retuned, at=CUTOFF)
    other = _record(snapshot=(_item("a"),))
    with pytest.raises(ForecastConflictError, match="other content"), \
            store.transaction(owner_id="job") as uow:
        fc.issue_pipeline(uow, other, at=CUTOFF)


# --- evaluation ----------------------------------------------------------------------------

NAIVE = ForecastPolicy(name="naive", target="sales.won_amount", kind="demand", method="naive",
                       params={}, horizon=1, origin=ORIGIN.isoformat(),
                       period_us=HWR.period_us, history_source="won amount")


def _baseline(target: int, last: float):
    return build_demand_record(NAIVE, owner_id="job", target_index=target,
                               history={target - 1: last}, issued_at=NAIVE.period_start(target),
                               provenance=STAMP)


def _result(name, recs):
    return fc._result(name, "m", "e", recs, ACTUALS, horizon=1, observed=4)


ACTUALS = {t: Actual(t, value, _at(7 * (t + 1)).isoformat())
           for t, value in {1: 1_000.0, 2: 3_000.0, 3: 2_000.0}.items()}


def test_comparison_with_the_baseline_publishes_a_worse_policy():
    policy = _result("hwr", [_record(target=2), _record(target=3, snapshot=(_item(
        "c", close=22),))])
    baseline = _result("naive", [_baseline(1, 0.0), _baseline(2, 1_000.0), _baseline(3, 3_000.0)])
    assert policy.summary.n == 2 and policy.missing == (1,)
    # hwr: 1500 vs 3000 and 500 vs 2000 -> MAE 1500; naive on {2, 3}: 2000 and 1000 -> 1500.
    tie = fc.compare(policy, baseline, ACTUALS)
    assert (tie.buckets, tie.policy_mae, tie.baseline_mae, tie.verdict) == (
        (2, 3), 1_500.0, 1_500.0, "tie")
    better = fc.compare(policy, _result("naive", [_baseline(2, 0.0), _baseline(3, 0.0)]),
                        ACTUALS)
    assert (better.baseline_mae, better.verdict) == (2_500.0, "better")
    worse = fc.compare(policy, _result("naive", [_baseline(2, 3_000.0), _baseline(3, 2_000.0)]),
                       ACTUALS)
    assert (worse.baseline_mae, worse.verdict) == (0.0, "worse")
    none = fc.compare(policy, _result("naive", []), ACTUALS)
    assert (none.buckets, none.verdict) == ((), "not_comparable")


def test_forecast_accuracy_is_one_minus_wape_of_the_metric_policy_in_the_window():
    policy = _result("hwr", [_record(target=2), _record(target=3, snapshot=(_item(
        "c", close=22),))])
    evaluation = fc.SalesForecastEvaluation((policy,), _result("naive", []), (), ACTUALS, "hwr")
    whole = measure(None, "sales.forecast_accuracy", Window(ORIGIN, _at(28)),
                    Inputs(forecast=evaluation))
    assert whole.status is Status.VALUE
    assert whole.value == pytest.approx(1 - (1_500 + 1_500) / (3_000 + 2_000))
    third = measure(None, "sales.forecast_accuracy", Window(_at(21), _at(28)),
                    Inputs(forecast=evaluation))
    assert third.value == pytest.approx(1 - 1_500 / 2_000)
    empty = measure(None, "sales.forecast_accuracy", Window(_at(0), _at(7)),
                    Inputs(forecast=evaluation))
    assert empty.status is Status.UNDEFINED and "no eligible" in empty.reason
    assert evaluation.result("hwr") is policy


# --- configuration -------------------------------------------------------------------------


def test_an_unset_forecast_block_is_not_serialized():
    canonical = SalesPipelineConfig()
    assert "forecast" not in canonical.model_dump() and "forecast" not in canonical.model_dump_json()
    configured = SalesPipelineConfig.model_validate({"forecast": FORECAST})
    assert configured.model_dump(mode="json")["forecast"]["metric_policy"] == "hwr"
    policies, baseline = fc.declared(configured)
    assert [p.name for p in policies] == ["hwr", "sw"] and baseline.method == "naive"
    assert policies[0].origin == configured.start_at.isoformat()


@pytest.mark.parametrize(("change", "message"), [
    ({"metric_policy": "sw"}, "historical_win_rate"),
    ({"metric_policy": "missing"}, "historical_win_rate"),
    ({"baseline": {"name": "hwr"}}, "unique"),
    ({"policies": [{"name": "hwr", "method": "historical_win_rate", "params": {}}]},
     "min_closed"),
    ({"baseline": {"name": "ma", "method": "moving_average"}}, "window"),
])
def test_the_forecast_block_refuses_an_undeclared_or_assumed_metric_policy(change, message):
    with pytest.raises(ValidationError, match=message):
        SalesPipelineConfig.model_validate({"forecast": {**FORECAST, **change}})


def test_the_forecast_period_follows_the_tick_grid():
    with pytest.raises(ValidationError, match="multiple of tick_step"):
        SalesPipelineConfig.model_validate({"forecast": {**FORECAST, "period": "PT36H"}})


def test_nothing_is_issued_without_a_block_or_off_the_grid():
    config = SalesPipelineConfig.model_validate({"forecast": FORECAST})
    clock = SimpleNamespace(now=config.start_at + 3 * DAY, step=DAY)
    engine = SimpleNamespace(context=SimpleNamespace(clock=clock), owner_id="job")
    assert fc.issue_due(None, engine, run=None, config=SalesPipelineConfig()) == ()
    assert fc.issue_due(None, engine, run=None, config=config) == ()
    clock.now = config.start_at + 6 * WEEK  # cutoff of bucket 6: past the last bucket
    assert fc.issue_due(None, engine, run=None, config=config) == ()
