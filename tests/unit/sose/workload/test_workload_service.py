"""#700: declared service models for the offered-load claim."""
from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from sose.examples.catalog import builtin_catalog
from sose.workload.ground_truth import assess_observation
from sose.workload.service import ServiceModel, attribute_service_model
from sose.workload.spec import WorkloadSpec
from tests.unit.sose.workload.test_workload_ground_truth import _by_id, _default_job, _observation

MINUTE = timedelta(minutes=1)
BASE = {"arrival": {"kind": "poisson", "rate": 1.0}, "horizon": {"max_cases": 5}}


def _spec(**attributes) -> WorkloadSpec:
    return WorkloadSpec.model_validate({**BASE, "attributes": attributes})


def test_uniform_and_constant_moments():
    factory = attribute_service_model("s", unit=MINUTE)
    uniform = factory(_spec(s={"kind": "uniform", "low": 10, "high": 40}))
    assert (uniform.mean, uniform.second_moment) == (25.0, pytest.approx(700.0))
    assert uniform.variance == pytest.approx(75.0)
    constant = factory(_spec(s={"kind": "constant", "value": 12.5}))
    assert (constant.mean, constant.second_moment, constant.variance) == (12.5, 156.25, 0.0)


def test_an_absent_attribute_uses_the_default_or_has_no_model():
    assert attribute_service_model("s", unit=MINUTE)(_spec()) is None
    model = attribute_service_model("s", unit=MINUTE, default=30)(_spec())
    assert (model.mean, model.second_moment) == (30.0, 900.0)
    assert model.case_service({}) == 30.0 and model.case_service({"s": 7}) == 7.0
    assert ServiceModel("s", MINUTE, 1.0, 1.0).case_service({}) is None
    assert attribute_service_model("s", unit=MINUTE, default=-1)(_spec()) is None


@pytest.mark.parametrize("attribute", [
    {"kind": "categorical", "weights": {"10": 1.0}},
    {"kind": "uniform", "low": -5, "high": 5},
    {"kind": "constant", "value": True},
    {"kind": "constant", "value": "fast"},
    {"kind": "constant", "value": -3},
])
def test_distributions_without_service_moments_have_no_model(attribute):
    assert attribute_service_model("s", unit=MINUTE, default=30)(_spec(s=attribute)) is None


@pytest.mark.parametrize("kwargs", [
    {"unit": timedelta(0)}, {"mean": -1.0}, {"mean": float("nan")}, {"second_moment": 1.0},
])
def test_a_service_model_must_be_consistent(kwargs):
    values = {"attribute": "s", "unit": MINUTE, "mean": 2.0, "second_moment": 5.0, **kwargs}
    with pytest.raises(ValueError):
        ServiceModel(**values)


def test_a_service_model_without_derivable_moments_is_ineligible():
    observation = _observation(_default_job())
    support = replace(builtin_catalog().get("tutorial_job").workload,
                      service_model=attribute_service_model("missing", unit=MINUTE))
    result = _by_id(assess_observation(replace(observation, support=support)))["workload.mechanistic.offered_load"]
    assert result.passed is None and "no derivable moments" in result.detail
    assert result.claim.unit == "erlangs"
