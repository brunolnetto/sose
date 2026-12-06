"""#754: forecast error, eligibility and mechanistic claims (ADR-0016 §5, §6)."""
from __future__ import annotations

import math
import random

import pytest

from sose.core.randomness import scoped_seed
from sose.forecast import (
    Actual,
    ForecastContractError,
    ForecastPolicy,
    PoissonDemand,
    accuracy_claim,
    bias_claim,
    bias_variance,
    build_record,
    summarize,
)
from sose.organizational.domain_reference_ground_truth import GroundTruthKind

SHA = "c" * 64


def _policy(method="naive", params=None, name="p"):
    return ForecastPolicy(name=name, target="demo.demand", kind="demand", method=method,
                          params=params or {}, horizon=1, origin="2026-01-01T00:00:00+00:00",
                          period_us=60_000_000, history_source="demo series")


def _records(policy, series, targets, owner="owner"):
    return [build_record(policy, owner_id=owner, target_index=t,
                         history={i: series[i] for i in range(t) if i in series},
                         issued_at=policy.period_start(t), provenance={"config_sha256": SHA})
            for t in targets]


def _actuals(policy, series, targets):
    return {t: Actual(t, series[t], policy.period_start(t + 1).isoformat()) for t in targets}


def test_error_metrics_definitions():
    policy = _policy()
    series = {0: 10.0, 1: 12.0, 2: 9.0, 3: 9.0}
    targets = [1, 2, 3]
    summary = summarize(_records(policy, series, targets), _actuals(policy, series, targets))
    errors = [10 - 12, 12 - 9, 9 - 9]                 # F - A
    assert summary.n == 3 and summary.excluded == () and summary.ineligible == {}
    assert summary.metrics["bias"] == pytest.approx(sum(errors) / 3)
    assert summary.metrics["mae"] == pytest.approx(5 / 3)
    assert summary.metrics["rmse"] == pytest.approx(math.sqrt(13 / 3))
    assert summary.metrics["wape"] == pytest.approx(5 / 30)
    assert summary.metrics["accuracy"] == pytest.approx(1 - 5 / 30)
    assert summary.metrics["mape"] == pytest.approx((2 / 12 + 3 / 9 + 0) / 3)


def test_zero_actuals_make_mape_and_wape_ineligible_not_dropped():
    policy = _policy()
    series = {0: 0.0, 1: 0.0, 2: 0.0}
    summary = summarize(_records(policy, series, [1, 2]), _actuals(policy, series, [1, 2]))
    assert summary.n == 2 and summary.metrics == {"bias": 0.0, "mae": 0.0, "rmse": 0.0}
    assert set(summary.ineligible) == {"wape", "accuracy", "mape"}
    series = {0: 1.0, 1: 0.0, 2: 2.0}
    summary = summarize(_records(policy, series, [1, 2]), _actuals(policy, series, [1, 2]))
    assert "wape" in summary.metrics and summary.ineligible == {"mape": "an actual is zero"}


def test_missing_actual_and_insufficient_data_are_excluded_with_reasons():
    policy = _policy("moving_average", {"window": 2})
    series = {0: 1.0, 1: 2.0, 2: 3.0, 3: 4.0}
    records = _records(policy, series, [1, 2, 3])
    summary = summarize(records, _actuals(policy, series, [1, 2]))
    assert summary.n == 1
    assert [index for index, _ in summary.excluded] == [1, 3]
    assert summary.excluded[0][1].startswith("insufficient data")
    assert summary.excluded[1][1] == "no actual observed for the bucket"


def test_no_eligible_pair_makes_every_metric_ineligible():
    summary = summarize([], {})
    assert summary.n == 0 and summary.metrics == {}
    assert set(summary.ineligible) == {"bias", "mae", "rmse", "wape", "accuracy", "mape"}


def test_actual_revealed_before_the_bucket_ended_is_refused():
    policy = _policy()
    records = _records(policy, {0: 1.0}, [1])
    early = {1: Actual(1, 2.0, policy.period_start(1).isoformat())}
    with pytest.raises(ForecastContractError, match="before the bucket ended"):
        summarize(records, early)
    with pytest.raises(ForecastContractError, match="before the bucket ended"):
        summarize(records, {1: Actual(1, 2.0, "2030-01-01T00:00:00")})
    with pytest.raises(ForecastContractError, match="different buckets"):
        summarize(records, {1: Actual(2, 2.0, policy.period_start(9).isoformat())})
    with pytest.raises(ForecastContractError, match="finite"):
        Actual(1, float("nan"), policy.period_start(9).isoformat())


def test_populations_are_not_mixed():
    a = _records(_policy(name="a"), {0: 1.0}, [1])
    b = _records(_policy("moving_average", {"window": 1}, name="b"), {0: 1.0}, [1])
    with pytest.raises(ForecastContractError, match="one owner and one pinned policy"):
        summarize(a + b, {})
    with pytest.raises(ForecastContractError, match="one owner"):
        summarize(a + _records(_policy(name="a"), {0: 1.0}, [1], owner="other"), {})


def test_bias_variance_is_exact_for_naive_telescoping():
    policy = _policy()
    records = _records(policy, {i: 1.0 for i in range(5)}, [1, 2, 3, 4])
    # mean(y_{t-1} - y_t) over t=1..4 = (y_0 - y_4) / 4  ->  Var = 2 * rate / 16
    assert bias_variance(records, 3.0) == pytest.approx(2 * 3.0 / 16)


def _poisson(rng: random.Random, rate: float) -> int:
    threshold, count, product = math.exp(-rate), 0, rng.random()
    while product > threshold:
        count += 1
        product *= rng.random()
    return count


@pytest.mark.parametrize("method, params", [
    ("naive", {}), ("moving_average", {"window": 4}),
    ("exponential_smoothing", {"alpha": 0.3, "window": 6}),
])
def test_bias_claim_is_mechanistic_and_holds_on_seeded_poisson_demand(method, params):
    policy = _policy(method, params)
    rate, n = 8.0, 200
    for seed in range(5):
        rng = random.Random(scoped_seed(seed, "forecast-test", method))
        series = {i: float(_poisson(rng, rate)) for i in range(n)}
        targets = list(range(10, n))
        records, actuals = _records(policy, series, targets), _actuals(policy, series, targets)
        claim = bias_claim(records, actuals, PoissonDemand(rate, "demo config"))
        assert claim.kind is GroundTruthKind.MECHANISTIC and claim.eligible
        assert claim.expected == 0.0
        assert abs(summarize(records, actuals).metrics["bias"]) <= claim.comparison_rule.tolerance


def test_replay_by_seed_reproduces_records_and_errors():
    policy = _policy("moving_average", {"window": 3})

    def run(seed):
        rng = random.Random(scoped_seed(seed, "forecast-replay"))
        series = {i: float(_poisson(rng, 5.0)) for i in range(40)}
        targets = list(range(3, 40))
        records = _records(policy, series, targets)
        return [r.to_dict() for r in records], summarize(records, _actuals(policy, series, targets))

    assert run(1) == run(1)
    assert run(1) != run(2)


def test_bias_claim_without_demand_model_or_sample_is_ineligible():
    policy = _policy()
    series = {0: 1.0, 1: 2.0, 2: 3.0}
    records, actuals = _records(policy, series, [1, 2]), _actuals(policy, series, [1, 2])
    no_model = bias_claim(records, actuals, None)
    assert not no_model.eligible and "not derivable" in no_model.ineligibility_reason
    small = bias_claim(records, actuals, PoissonDemand(2.0, "demo config"))
    assert not small.eligible and "below the minimum" in small.ineligibility_reason
    assert bias_claim([], {}, None).target_name == "forecast_bias"


def test_accuracy_claim_is_never_eligible_in_v1():
    policy = _policy()
    claim = accuracy_claim(_records(policy, {0: 1.0}, [1]))
    assert not claim.eligible and claim.kind is GroundTruthKind.MECHANISTIC
    assert claim.target_name == "demo.demand.forecast_accuracy"


@pytest.mark.parametrize("rate, source", [(0.0, "x"), (float("inf"), "x"), (1.0, " ")])
def test_poisson_demand_validation(rate, source):
    with pytest.raises(ForecastContractError):
        PoissonDemand(rate, source)
