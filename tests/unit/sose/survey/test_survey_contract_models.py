"""Validation of the behavioral response contract v1 (#745, ADR-0014)."""

from __future__ import annotations

import copy
import json
import math
from pathlib import Path

import pytest

from sose.survey import (
    CANONICAL_SCALES,
    BehavioralResponseModel,
    InstrumentKind,
    NonResponseMechanism,
    Scale,
    SurveyContractError,
    metric_value,
    parse_model,
)

EXAMPLES = Path(__file__).resolve().parents[4] / "docs/architecture/examples/behavioral-response"
MODEL_FILE = EXAMPLES / "example-csat-v1.model.json"


def _doc() -> dict:
    return json.loads(MODEL_FILE.read_text())


def _rejects(doc: dict, match: str) -> None:
    with pytest.raises(SurveyContractError, match=match):
        parse_model(doc)


def test_the_v1_example_model_parses_and_is_labeled_assumed() -> None:
    model = parse_model(MODEL_FILE.read_bytes())
    assert model.contract == "sose.behavioral-response"
    assert model.contract_version == "1.0"
    assert model.parameter_status == "assumed"
    assert model.parameters_hash.startswith("sha256:")
    assert parse_model(model.canonical_json()) == model


def test_parameters_hash_changes_with_any_parameter() -> None:
    doc = _doc()
    doc["score"]["thresholds"][0] = -2.4
    assert parse_model(doc).parameters_hash != parse_model(_doc()).parameters_hash


@pytest.mark.parametrize(
    ("path", "value", "match"),
    [
        (("parameter_status",), "empirical", "assumed"),
        (("parameter_status",), "calibrated", "assumed"),
        (("contract_version",), "2.0", "1.0"),
        (("model_version",), "1", "pattern"),
        (("rationale",), "  ", "at least 1"),
    ],
)
def test_envelope_rejects_non_assumed_or_unversioned_models(path, value, match) -> None:
    doc = _doc()
    doc[path[0]] = value
    _rejects(doc, match)


@pytest.mark.parametrize(
    ("kind", "scale", "match"),
    [
        ("csat", {"low": 0, "high": 10}, "1..5"),
        ("nps", {"low": 1, "high": 5}, "0..10"),
        ("ces", {"low": 1, "high": 5}, "1..7"),
        ("csat", {"low": 5, "high": 5}, "low < high"),
    ],
)
def test_each_instrument_keeps_its_own_scale(kind, scale, match) -> None:
    doc = _doc()
    doc["instrument"]["kind"] = kind
    doc["instrument"]["scale"] = scale
    _rejects(doc, match)


def test_engagement_is_answered_by_employees_not_customers() -> None:
    doc = _doc()
    doc["instrument"]["kind"] = "engagement"
    _rejects(doc, "employee")


def test_health_is_not_a_survey_instrument() -> None:
    doc = _doc()
    doc["instrument"]["kind"] = "health"
    _rejects(doc, "instrument.kind")


def test_scales_are_not_one_common_scale() -> None:
    assert len({(s.low, s.high) for s in CANONICAL_SCALES.values()}) == 3
    assert Scale(low=0, high=10).points == 11


@pytest.mark.parametrize(
    ("name", "source"),
    [
        ("score", "incident.score"),
        ("csat", "incident.csat"),
        ("prior_answer", "survey.example-incident-csat.score"),
    ],
)
def test_signals_cannot_read_a_survey_response(name, source) -> None:
    doc = _doc()
    doc["signals"][0].update(name=name, source=source)
    _rejects(doc, "leakage")


def test_a_model_without_experience_terms_is_a_fixed_distribution_and_is_rejected() -> None:
    doc = _doc()
    doc["score"]["terms"] = {}
    _rejects(doc, "at least 1")


@pytest.mark.parametrize(
    ("term", "match"),
    [
        ({"coefficient": 0.0, "effect": "negative"}, "non-zero"),
        ({"coefficient": 0.6, "effect": "negative"}, "disagrees"),
        ({"coefficient": -0.6, "effect": "positive"}, "disagrees"),
        ({"coefficient": math.inf, "effect": "negative"}, "finite"),
    ],
)
def test_score_terms_declare_their_assumed_direction(term, match) -> None:
    doc = _doc()
    doc["score"]["terms"]["resolution_hours"] = term
    _rejects(doc, match)


@pytest.mark.parametrize(
    ("thresholds", "match"),
    [([-1.0, -1.0, 0.0, 1.0], "strictly increasing"), ([-1.0, 0.0, 1.0], "one threshold fewer")],
)
def test_thresholds_fit_the_scale(thresholds, match) -> None:
    doc = _doc()
    doc["score"]["thresholds"] = thresholds
    _rejects(doc, match)


def test_terms_must_name_declared_unique_signals() -> None:
    doc = _doc()
    doc["response"]["terms"]["queue_depth"] = 0.1
    _rejects(doc, "undeclared signals")
    doc = _doc()
    doc["signals"].append(copy.deepcopy(doc["signals"][0]))
    _rejects(doc, "duplicate signal")


@pytest.mark.parametrize(
    ("response", "match"),
    [
        ({"mechanism": "mcar", "base_rate": 0.3, "terms": {"reopened": 0.4}}, "imply mar"),
        ({"mechanism": "mar", "base_rate": 0.3, "terms": {}}, "imply mcar"),
        ({"mechanism": "mar", "base_rate": 0.3, "terms": {"reopened": 0.0}}, "imply mcar"),
        ({"mechanism": "mar", "base_rate": 0.3, "latent_weight": 0.5,
          "terms": {"reopened": 0.4}}, "imply mnar"),
        ({"mechanism": "mnar", "base_rate": 1.0, "latent_weight": 0.5}, "base_rate 1"),
        ({"mechanism": "mcar", "base_rate": 0.0}, "greater than 0"),
    ],
)
def test_non_response_mechanism_must_match_its_parameters(response, match) -> None:
    doc = _doc()
    doc["response"] = response
    _rejects(doc, match)


def test_mechanism_labels_are_accepted_when_consistent() -> None:
    doc = _doc()
    doc["response"] = {"mechanism": "mnar", "base_rate": 0.4, "latent_weight": 0.5}
    assert parse_model(doc).response.mechanism is NonResponseMechanism.MNAR
    doc["response"] = {"mechanism": "mcar", "base_rate": 1.0}
    assert parse_model(doc).response.mechanism is NonResponseMechanism.MCAR


def test_unknown_fields_are_rejected() -> None:
    doc = _doc()
    doc["empirical_source"] = "survey vendor"
    _rejects(doc, "Extra inputs")


@pytest.mark.parametrize(
    ("kind", "scores", "expected"),
    [
        (InstrumentKind.CSAT, [5, 4, 3, 1], 0.5),
        (InstrumentKind.NPS, [10, 9, 8, 6, 0], 0.0),
        (InstrumentKind.NPS, [10, 10, 7, 3], 25.0),
        (InstrumentKind.CES, [7, 5, 3], 5.0),
        (InstrumentKind.ENGAGEMENT, [1, 2], 1.5),
        (InstrumentKind.CSAT, [], None),
    ],
)
def test_metric_value_is_defined_per_instrument(kind, scores, expected) -> None:
    assert metric_value(kind, scores) == expected


def test_metric_value_rejects_scores_from_another_scale() -> None:
    with pytest.raises(SurveyContractError, match="outside 1..5"):
        metric_value(InstrumentKind.CSAT, [9])


def test_model_class_is_reexported() -> None:
    assert isinstance(parse_model(_doc()), BehavioralResponseModel)
