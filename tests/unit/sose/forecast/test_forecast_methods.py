"""#754: the three forecast methods, insufficient-data rules and cutoff leakage (ADR-0016 §3)."""
from __future__ import annotations

import math

import pytest

from sose.forecast import (
    ForecastContractError,
    ForecastLeakageError,
    ForecastPolicy,
    forecast,
    weights,
)

BASE = {"name": "p", "target": "demo.demand", "kind": "demand",
        "origin": "2026-01-01T00:00:00+00:00", "period_us": 60_000_000,
        "history_source": "demo series"}


def _policy(method, params, horizon=1):
    return ForecastPolicy(**BASE, method=method, params=params, horizon=horizon)


NAIVE = _policy("naive", {})
MA = _policy("moving_average", {"window": 3})
SES = _policy("exponential_smoothing", {"alpha": 0.4, "window": 5})
HISTORY = {0: 10.0, 1: 7.0, 2: 12.0, 3: 9.0, 4: 15.0}


def test_naive_uses_the_last_bucket_before_the_cutoff():
    outcome = forecast(NAIVE, HISTORY, 5)
    assert (outcome.value, outcome.inputs, outcome.reason) == (15.0, ((4, 15.0),), None)


def test_moving_average_is_the_mean_of_the_window():
    assert forecast(MA, HISTORY, 5).value == pytest.approx((12 + 9 + 15) / 3, abs=1e-12)


def test_exponential_smoothing_matches_its_recursion_and_weights_sum_to_one():
    level = HISTORY[0]
    for index in range(1, 5):
        level = 0.4 * HISTORY[index] + 0.6 * level
    assert forecast(SES, HISTORY, 5).value == pytest.approx(level, abs=1e-12)
    for policy in (NAIVE, MA, SES):
        assert math.fsum(weights(policy)) == pytest.approx(1.0, abs=1e-15)


def test_alpha_one_equals_naive():
    policy = _policy("exponential_smoothing", {"alpha": 1, "window": 3})
    assert forecast(policy, HISTORY, 5).value == forecast(NAIVE, HISTORY, 5).value


def test_horizon_forecasts_from_the_cutoff_not_the_target():
    policy = _policy("naive", {}, horizon=3)
    assert forecast(policy, {0: 1.0, 1: 2.0}, 4).inputs == ((1, 2.0),)


def test_methods_are_pure_and_ignore_history_order():
    reversed_history = dict(sorted(HISTORY.items(), reverse=True))
    for policy in (NAIVE, MA, SES):
        assert forecast(policy, HISTORY, 5) == forecast(policy, reversed_history, 5)


def test_window_before_bucket_zero_is_insufficient_data():
    outcome = forecast(MA, {0: 1.0, 1: 2.0}, 2)
    assert outcome.value is None and outcome.inputs == () and "only 2 exist" in outcome.reason


def test_missing_bucket_in_window_is_insufficient_data_never_imputed():
    history = {0: 1.0, 1: 2.0, 3: 4.0}
    outcome = forecast(MA, history, 4)
    assert outcome.value is None and "[2]" in outcome.reason
    assert forecast(NAIVE, history, 4).value == 4.0      # the naive window is complete


def test_empty_history_is_insufficient_data():
    assert forecast(NAIVE, {}, 0).reason.startswith("window of 1")
    assert forecast(NAIVE, {}, 3).reason.startswith("window buckets without observation")


@pytest.mark.parametrize("leak", [5, 6, 50])
def test_any_bucket_at_or_after_cutoff_is_leakage(leak):
    with pytest.raises(ForecastLeakageError, match="at or after the cutoff"):
        forecast(MA, {**HISTORY, leak: 1.0}, 5)


def test_leakage_is_checked_against_the_cutoff_under_a_horizon():
    policy = _policy("naive", {}, horizon=2)
    with pytest.raises(ForecastLeakageError):
        forecast(policy, {0: 1.0, 1: 2.0}, 2)        # cutoff is bucket 1


@pytest.mark.parametrize("history, message", [
    ({-1: 1.0}, "integer >= 0"),
    ({"0": 1.0}, "integer >= 0"),
    ({True: 1.0}, "integer >= 0"),
    ({0: float("inf")}, "finite number"),
    ({0: None}, "finite number"),
    ({0: True}, "finite number"),
])
def test_malformed_history_is_refused(history, message):
    with pytest.raises(ForecastContractError, match=message):
        forecast(NAIVE, history, 3)


def test_target_before_first_forecastable_bucket_is_refused():
    with pytest.raises(ForecastContractError, match="before the first"):
        forecast(_policy("naive", {}, horizon=3), {}, 1)
