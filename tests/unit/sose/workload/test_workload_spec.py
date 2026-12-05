"""FR-1: WorkloadSpec validation (PRD-0007, TRD-0007 §4.1)."""
from __future__ import annotations

from datetime import timedelta

import pytest
from pydantic import ValidationError

from sose.workload import DeterministicArrivals, PoissonArrivals, ScheduledArrivals, WorkloadSpec

DETERMINISTIC = {"kind": "deterministic", "interval": "PT10M"}


def test_a_minimal_spec_parses_iso_durations_and_defaults():
    spec = WorkloadSpec.model_validate({"arrival": DETERMINISTIC, "horizon": {"max_cases": 3}})
    assert isinstance(spec.arrival, DeterministicArrivals)
    assert spec.arrival.interval == timedelta(minutes=10)
    assert (spec.version, spec.stream, spec.seed, spec.attributes) == (1, "arrivals", None, {})


@pytest.mark.parametrize("arrival, kind", [
    ({"kind": "poisson", "rate": 6.0}, PoissonArrivals),
    ({"kind": "schedule", "at": ["PT0S", "PT5M"]}, ScheduledArrivals),
])
def test_each_arrival_kind_is_selected_by_its_discriminator(arrival, kind):
    spec = WorkloadSpec.model_validate({"arrival": arrival, "horizon": {"until": "P1D"}})
    assert isinstance(spec.arrival, kind)


def test_a_schedule_is_bounded_by_itself():
    spec = WorkloadSpec.model_validate({"arrival": {"kind": "schedule", "at": ["PT1H"]}})
    assert spec.horizon is None


@pytest.mark.parametrize("payload, message", [
    ({"arrival": DETERMINISTIC}, "require a horizon"),
    ({"arrival": DETERMINISTIC, "horizon": {}}, "max_cases, until, or both"),
    ({"arrival": DETERMINISTIC, "horizon": {"max_cases": 0}}, "greater than or equal to 1"),
    ({"arrival": {"kind": "poisson", "rate": 0}, "horizon": {"max_cases": 1}}, "greater than 0"),
    ({"arrival": {"kind": "poisson", "rate": "inf"}, "horizon": {"max_cases": 1}}, "finite"),
    ({"arrival": {"kind": "deterministic", "interval": "PT0S"}, "horizon": {"max_cases": 1}},
     "greater than"),
    ({"arrival": {"kind": "schedule", "at": ["PT5M", "PT5M"]}}, "strictly increasing"),
    ({"arrival": {"kind": "schedule", "at": ["-PT5M"]}}, ">= 0"),
    ({"arrival": {"kind": "schedule", "at": []}}, "at least 1"),
    ({"arrival": {"kind": "burst"}}, "does not match any of the expected tags"),
    ({"arrival": DETERMINISTIC, "horizon": {"max_cases": 1}, "extra": 1}, "Extra inputs"),
    ({"arrival": DETERMINISTIC, "horizon": {"max_cases": 1}, "version": 2}, "Input should be 1"),
    ({"arrival": DETERMINISTIC, "horizon": {"max_cases": 1}, "stream": "Bad Stream"}, "pattern"),
])
def test_invalid_specs_are_rejected(payload, message):
    with pytest.raises(ValidationError, match=message):
        WorkloadSpec.model_validate(payload)


@pytest.mark.parametrize("attribute, message", [
    ({"kind": "categorical", "weights": {}}, "at least 1"),
    ({"kind": "categorical", "weights": {"a": 0.0}}, "must be > 0"),
    ({"kind": "categorical", "weights": {"a": -1.0}}, "finite and >= 0"),
    ({"kind": "categorical", "weights": {"a": float("inf")}}, "finite and >= 0"),
    ({"kind": "uniform", "low": 2.0, "high": 2.0}, "low < high"),
    ({"kind": "uniform", "low": 0.0, "high": float("nan")}, "finite"),
])
def test_invalid_attribute_distributions_are_rejected(attribute, message):
    with pytest.raises(ValidationError, match=message):
        WorkloadSpec.model_validate(
            {"arrival": DETERMINISTIC, "horizon": {"max_cases": 1}, "attributes": {"x": attribute}},
        )


def test_the_spec_is_frozen_and_seed_resolution_keeps_an_explicit_seed():
    spec = WorkloadSpec.model_validate({"arrival": DETERMINISTIC, "horizon": {"max_cases": 1}})
    with pytest.raises(ValidationError):
        spec.stream = "other"
    assert spec.with_seed(7).seed == 7
    assert spec.with_seed(7).with_seed(8).seed == 7
    assert WorkloadSpec.model_validate_json(spec.with_seed(7).canonical_json()) == spec.with_seed(7)
