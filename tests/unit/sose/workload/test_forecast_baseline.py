"""#756: a forecast policy's declared baseline and the paired comparison with it."""
from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from sose.forecast import Actual, build_record
from sose.forecast.contract import sha256_hex
from sose.workload.forecast_baseline import compare
from sose.workload.spec import WorkloadSpec

TARGET = "mro.work_orders_requested"
NAIVE = {"name": "naive", "target": TARGET, "method": "naive"}
MA2 = {"name": "ma2", "target": TARGET, "method": "moving_average", "params": {"window": 2},
       "baseline": "naive"}
BASE = {"arrival": {"kind": "poisson", "rate": 3.0}, "horizon": {"until": "PT10H"}}
ORIGIN = datetime(2026, 1, 1, tzinfo=UTC)
PROVENANCE = {"config_sha256": sha256_hex({}), "workload_sha256": None, "seed": 1}


def _spec(*policies) -> WorkloadSpec:
    return WorkloadSpec.model_validate({**BASE, "forecast": {"period": "PT1H", "policies": policies}})


def _policy(raw):
    return _spec(NAIVE, MA2).forecast.policies[[NAIVE, MA2].index(raw)].policy(
        origin=ORIGIN.isoformat(), period=timedelta(hours=1), history_source="test series")


def _records(raw, series, targets):
    policy = _policy(raw)
    return [build_record(policy, owner_id="o", target_index=t,
                         history={i: series[i] for i in range(t)},
                         issued_at=ORIGIN + timedelta(hours=t), provenance=PROVENANCE)
            for t in targets]


def _actuals(series):
    return {t: Actual(t, v, (ORIGIN + timedelta(hours=t + 1)).isoformat()) for t, v in series.items()}


def _compare(series, targets=range(1, 6), actuals=None):
    naive = _records(NAIVE, series, targets)
    return compare(_records(MA2, series, targets), naive,
                   _actuals(series) if actuals is None else actuals,
                   baseline="naive", baseline_sha256=naive[0].policy_sha256)


# --- declaration -----------------------------------------------------------------------------


def test_a_policy_without_baseline_serializes_as_before():
    """#755 specs keep their canonical JSON, hence their workload_sha256 provenance."""
    spec = _spec(NAIVE)
    assert spec.canonical_json() == (
        '{"version":1,"stream":"arrivals","seed":null,"arrival":{"kind":"poisson","rate":3.0,'
        '"per":"PT1H"},"horizon":{"max_cases":null,"until":"PT10H"},"attributes":{},'
        '"decisions":{},"forecast":{"period":"PT1H","policies":[{"name":"naive",'
        '"target":"mro.work_orders_requested","method":"naive","params":{},"horizon":1}],'
        '"min_pairs":10}}')


def test_a_declared_baseline_round_trips_and_does_not_change_the_policy_hash():
    spec = _spec(NAIVE, MA2)
    assert '"baseline":"naive"' in spec.canonical_json()
    assert WorkloadSpec.model_validate_json(spec.canonical_json()) == spec
    without = _spec(NAIVE, {k: v for k, v in MA2.items() if k != "baseline"})
    assert _policy(MA2).sha256 == without.forecast.policies[1].policy(
        origin=ORIGIN.isoformat(), period=timedelta(hours=1), history_source="test series").sha256


@pytest.mark.parametrize(("policies", "message"), [
    ([MA2], "undeclared baseline 'naive'"),
    ([{**NAIVE, "baseline": "naive"}], "cannot be its own baseline"),
    ([{**NAIVE, "target": "mro.repair_minutes_requested"}, MA2], "must share target and horizon"),
    ([{**NAIVE, "horizon": 2}, MA2], "must share target and horizon"),
])
def test_invalid_baselines_are_refused(policies, message):
    with pytest.raises(ValidationError, match=message):
        _spec(*policies)


# --- comparison ------------------------------------------------------------------------------


def test_policies_are_scored_on_their_common_eligible_buckets_only():
    series = {0: 4.0, 1: 2.0, 2: 6.0, 3: 2.0, 4: 6.0, 5: 4.0}
    result = _compare(series)
    # ma2 has insufficient data at t = 1; naive is eligible there but is not scored alone.
    assert result.buckets == (2, 3, 4, 5) and result.n == 4
    ma2 = [abs((series[t - 2] + series[t - 1]) / 2 - series[t]) for t in result.buckets]
    naive = [abs(series[t - 1] - series[t]) for t in result.buckets]
    assert result.metrics["mae"] == pytest.approx(math.fsum(ma2) / 4)
    assert result.metrics["baseline_mae"] == pytest.approx(math.fsum(naive) / 4)
    assert result.metrics["relative_mae"] == pytest.approx(math.fsum(ma2) / math.fsum(naive))
    assert result.metrics["mae_skill"] == pytest.approx(1 - math.fsum(ma2) / math.fsum(naive))
    assert result.beats_baseline is True and result.ineligible == {}


def test_a_level_shift_makes_the_policy_worse_than_the_baseline():
    series = {0: 1.0, 1: 1.0, 2: 1.0, 3: 9.0, 4: 9.0, 5: 9.0}
    result = _compare(series)
    assert result.metrics["mae"] == pytest.approx((8 + 4) / 4)
    assert result.metrics["baseline_mae"] == pytest.approx(8 / 4)
    assert result.metrics["relative_mae"] == pytest.approx(1.5)
    assert result.beats_baseline is False


def test_a_perfect_baseline_leaves_the_ratio_ineligible_not_infinite():
    result = _compare({t: 3.0 for t in range(6)})
    assert result.metrics == {"mae": 0.0, "baseline_mae": 0.0}
    assert result.ineligible == {"relative_mae": "baseline MAE is zero",
                                 "mae_skill": "baseline MAE is zero"}
    assert result.beats_baseline is None


def test_without_common_eligible_buckets_every_metric_is_ineligible():
    series = {t: float(t) for t in range(6)}
    result = _compare(series, targets=range(1, 3), actuals={1: _actuals(series)[1]})
    assert result.n == 0 and result.metrics == {} and result.beats_baseline is None
    assert set(result.ineligible) == {"mae", "baseline_mae", "relative_mae", "mae_skill"}
