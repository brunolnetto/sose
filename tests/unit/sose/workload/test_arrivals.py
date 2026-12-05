"""FR-4 and QR-4: arrival times are pure, keyed draws (TRD-0007 §6)."""
from __future__ import annotations

import math

import pytest

from sose.workload import WorkloadSpec, arrival_offset_us
from sose.workload.driver import draw_attributes

MINUTE_US = 60_000_000
HOUR_US = 60 * MINUTE_US


def _spec(arrival, horizon=None, **extra):
    payload = {"arrival": arrival, "seed": 11, **extra}
    if horizon is not None:
        payload["horizon"] = horizon
    return WorkloadSpec.model_validate(payload)


def _offsets(spec, domain="d", limit=10_000):
    offsets, previous = [], 0
    for index in range(limit):
        offset = arrival_offset_us(spec, domain=domain, index=index, previous_us=previous)
        if offset is None:
            return offsets
        offsets.append(offset)
        previous = offset
    raise AssertionError("horizon not reached")


def test_deterministic_arrivals_follow_offset_and_interval_up_to_max_cases():
    spec = _spec({"kind": "deterministic", "interval": "PT10M", "offset": "PT5M"}, {"max_cases": 3})
    assert _offsets(spec) == [5 * MINUTE_US, 15 * MINUTE_US, 25 * MINUTE_US]


def test_until_is_inclusive_and_combines_with_max_cases():
    spec = _spec({"kind": "deterministic", "interval": "PT10M"}, {"until": "PT30M", "max_cases": 10})
    assert _offsets(spec) == [0, 10 * MINUTE_US, 20 * MINUTE_US, 30 * MINUTE_US]


def test_a_schedule_yields_its_offsets_and_a_horizon_can_cut_it():
    arrival = {"kind": "schedule", "at": ["PT0S", "PT1H", "PT3H"]}
    assert _offsets(_spec(arrival)) == [0, HOUR_US, 3 * HOUR_US]
    assert _offsets(_spec(arrival, {"max_cases": 2})) == [0, HOUR_US]


def test_poisson_gaps_are_order_independent_and_seeded():
    spec = _spec({"kind": "poisson", "rate": 6.0}, {"max_cases": 50})
    offsets = _offsets(spec)
    gaps = [b - a for a, b in zip([0, *offsets], offsets, strict=False)]
    # Gap k depends only on k: computing it alone, out of order, gives the same value.
    for index in (49, 0, 17):
        alone = arrival_offset_us(spec, domain="d", index=index, previous_us=0)
        assert alone == gaps[index]
    assert _offsets(spec) == offsets
    assert _offsets(spec, domain="other") != offsets
    assert _offsets(spec.model_copy(update={"seed": 12})) != offsets


def test_poisson_count_over_a_seed_sample_matches_rate_times_horizon():
    # 6 per hour over 100 hours: 600 expected per seed; the mean over 20 seeds has
    # sd sqrt(600/20) ~ 5.5, so +-25 is a ~4.5 sd tolerance declared up front.
    counts = []
    for seed in range(20):
        spec = WorkloadSpec.model_validate({
            "arrival": {"kind": "poisson", "rate": 6.0}, "horizon": {"until": "PT100H"}, "seed": seed,
        })
        counts.append(len(_offsets(spec)))
    assert math.isclose(sum(counts) / len(counts), 600, abs_tol=25)


def test_a_negative_index_and_an_unresolved_seed_are_rejected():
    spec = _spec({"kind": "poisson", "rate": 1.0}, {"max_cases": 2})
    with pytest.raises(ValueError, match=">= 0"):
        arrival_offset_us(spec, domain="d", index=-1, previous_us=0)
    with pytest.raises(ValueError, match="seed is not resolved"):
        arrival_offset_us(spec.model_copy(update={"seed": None}), domain="d", index=0, previous_us=0)


def test_attribute_draws_are_keyed_by_index_and_follow_the_weights():
    spec = _spec({"kind": "deterministic", "interval": "PT1M"}, {"max_cases": 1}, attributes={
        "priority": {"kind": "categorical", "weights": {"low": 3.0, "high": 1.0, "never": 0.0}},
        "effort": {"kind": "uniform", "low": 1.0, "high": 2.0},
        "team": {"kind": "constant", "value": "ops"},
    })
    draws = [draw_attributes(spec, domain="d", index=i) for i in range(2000)]
    assert draws[5] == draw_attributes(spec, domain="d", index=5)
    priorities = [d["priority"] for d in draws]
    assert "never" not in priorities
    assert math.isclose(priorities.count("low") / len(priorities), 0.75, abs_tol=0.05)
    assert all(1.0 <= d["effort"] < 2.0 for d in draws)
    assert {d["team"] for d in draws} == {"ops"}
