"""Seeded draws, non-response, summaries and claim kinds of the response contract (#745)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from sose.organizational.domain_reference_ground_truth import GroundTruthKind
from sose.survey import (
    ResponseStatus,
    Subject,
    SurveyContractError,
    SurveyResponse,
    check_claim_kind,
    draw_key,
    parse_model,
    respond,
    response_id,
    summarize,
)

EXAMPLES = Path(__file__).resolve().parents[4] / "docs/architecture/examples/behavioral-response"
MODEL = parse_model((EXAMPLES / "example-csat-v1.model.json").read_bytes())
GOOD = {"resolution_hours": 1.0, "escalated": False, "reopened": False, "sla_breached": False}
BAD = {"resolution_hours": 40.0, "escalated": True, "reopened": True, "sla_breached": True}
SEED = 20261206


def _subject(case: str = "inc-1", wave: int = 0) -> Subject:
    return Subject(
        respondent_id=f"requester-{case}", domain="itsm", entity_type="incident",
        case_id=case, wave=wave,
    )


def _variant(**changes) -> object:
    doc = json.loads(MODEL.canonical_json())
    for key, value in changes.items():
        doc[key] = value
    return parse_model(doc)


def _draw(model, case: str, signals=GOOD, seed: int = SEED) -> SurveyResponse:
    return respond(model, root_seed=seed, subject=_subject(case), signals=signals, observed_at_us=0)


def test_the_v1_example_responses_are_reproduced_byte_for_byte() -> None:
    lines = (EXAMPLES / "example-csat-v1.responses.jsonl").read_text().splitlines()
    for line in lines:
        record = SurveyResponse.model_validate_json(line)
        assert record.provenance.parameters_hash == MODEL.parameters_hash
        assert record.provenance.synthetic is True
        assert record.provenance.parameter_status == "assumed"
        again = respond(
            MODEL, root_seed=record.provenance.root_seed, subject=record.subject,
            signals=record.signals, observed_at_us=record.observed_at_us,
        )
        assert again.model_dump_json() == line


def test_draws_depend_on_identity_not_on_call_order() -> None:
    cases = [f"inc-{index}" for index in range(20)]
    forward = {case: _draw(MODEL, case) for case in cases}
    backward = {case: _draw(MODEL, case) for case in reversed(cases)}
    assert forward == backward
    assert len({record.response_id for record in forward.values()}) == len(cases)


def test_another_seed_or_wave_gives_other_draws() -> None:
    cases = [f"inc-{index}" for index in range(40)]
    assert [_draw(MODEL, c) for c in cases] != [_draw(MODEL, c, seed=SEED + 1) for c in cases]
    assert draw_key(MODEL, _subject(wave=0)) != draw_key(MODEL, _subject(wave=1))


def test_parameter_versions_share_common_random_numbers() -> None:
    complete = _variant(response={"mechanism": "mcar", "base_rate": 1.0})
    bumped = _variant(model_version="1.1", response={"mechanism": "mcar", "base_rate": 1.0})
    assert draw_key(complete, _subject()) == draw_key(bumped, _subject())
    assert response_id(complete, _subject()) != response_id(bumped, _subject())
    for case in (f"inc-{index}" for index in range(30)):
        assert _draw(complete, case).score == _draw(bumped, case).score


def test_worse_experience_shifts_the_expected_distribution_down() -> None:
    good, bad = MODEL.category_probabilities(GOOD), MODEL.category_probabilities(BAD)
    assert sum(good) == pytest.approx(1.0) and sum(bad) == pytest.approx(1.0)
    assert all(p >= 0 for p in good + bad)
    cumulative = [(sum(good[: i + 1]), sum(bad[: i + 1])) for i in range(len(good))]
    assert all(g <= b + 1e-12 for g, b in cumulative)
    assert good[-1] > bad[-1]


def test_observed_scores_agree_with_the_mechanistic_expectation() -> None:
    complete = _variant(response={"mechanism": "mcar", "base_rate": 1.0})
    scores = [_draw(complete, f"inc-{i}", signals=BAD).score for i in range(4000)]
    for index, expected in enumerate(complete.category_probabilities(BAD)):
        observed = scores.count(index + 1) / len(scores)
        assert observed == pytest.approx(expected, abs=0.03)


def test_mar_non_response_follows_observed_experience() -> None:
    assert MODEL.response_probability(BAD) > MODEL.response_probability(GOOD)
    bad = summarize([_draw(MODEL, f"inc-{i}", signals=BAD) for i in range(2000)])
    good = summarize([_draw(MODEL, f"inc-{i}", signals=GOOD) for i in range(2000)])
    assert bad.response_rate == pytest.approx(MODEL.response_probability(BAD), abs=0.04)
    assert good.response_rate == pytest.approx(MODEL.response_probability(GOOD), abs=0.04)


def test_mcar_and_complete_response_probabilities() -> None:
    assert _variant(response={"mechanism": "mcar", "base_rate": 0.25}).response_probability(
        GOOD
    ) == pytest.approx(0.25)
    assert _variant(response={"mechanism": "mcar", "base_rate": 1.0}).response_probability(
        BAD
    ) == 1.0


def test_mnar_respondents_are_selected_on_latent_satisfaction() -> None:
    complete = _variant(response={"mechanism": "mcar", "base_rate": 1.0})
    selective = _variant(response={"mechanism": "mnar", "base_rate": 0.3, "latent_weight": 1.5})
    with pytest.raises(SurveyContractError, match="latent"):
        selective.response_probability(GOOD)
    cases = [f"inc-{i}" for i in range(2000)]
    everyone = [_draw(complete, case, signals=BAD) for case in cases]
    answered = [_draw(selective, case, signals=BAD) for case in cases]
    for full, partial in zip(everyone, answered, strict=True):
        assert partial.score in (None, full.score)
    full_mean = summarize(everyone).metric
    respondent_mean = summarize(answered).metric
    assert respondent_mean > full_mean


def test_unavailable_or_undeclared_signals_are_never_imputed() -> None:
    missing = {k: v for k, v in GOOD.items() if k != "reopened"}
    with pytest.raises(SurveyContractError, match=r"unavailable \['reopened'\]"):
        _draw(MODEL, "inc-1", signals=missing)
    with pytest.raises(SurveyContractError, match=r"undeclared \['csat_last_month'\]"):
        _draw(MODEL, "inc-1", signals={**GOOD, "csat_last_month": 4.0})


@pytest.mark.parametrize(
    ("change", "match"),
    [
        ({"resolution_hours": float("nan")}, "not finite"),
        ({"resolution_hours": -1.0}, ">= 0"),
        ({"escalated": 2}, "0 or 1"),
    ],
)
def test_signal_values_are_validated(change, match) -> None:
    with pytest.raises(SurveyContractError, match=match):
        _draw(MODEL, "inc-1", signals={**GOOD, **change})


def test_signals_are_clipped_and_ratios_may_be_negative() -> None:
    long, longer = MODEL.signals[0].normalize(1000.0), MODEL.signals[0].normalize(10_000.0)
    assert long == longer == 3.0
    doc = json.loads(MODEL.canonical_json())
    doc["signals"][0]["kind"] = "ratio"
    assert parse_model(doc).signals[0].normalize(-8.0) == -2.0


@pytest.mark.parametrize(("field", "value"), [("domain", "o2c"), ("entity_type", "change")])
def test_subjects_outside_the_population_are_rejected(field, value) -> None:
    subject = _subject().model_copy(update={field: value})
    with pytest.raises(SurveyContractError, match="population"):
        respond(MODEL, root_seed=SEED, subject=subject, signals=GOOD, observed_at_us=0)


def test_a_response_record_keeps_score_and_status_consistent() -> None:
    record = json.loads(_draw(MODEL, "inc-1").model_dump_json())
    record.update(status="non_response", score=3)
    with pytest.raises(ValueError, match="no score"):
        SurveyResponse.model_validate(record)
    record.update(status="responded", score=6)
    with pytest.raises(ValueError, match=r"1\.\.5"):
        SurveyResponse.model_validate(record)
    record.update(score=None)
    with pytest.raises(ValueError, match=r"1\.\.5"):
        SurveyResponse.model_validate(record)
    record.update(score=5, provenance={**record["provenance"], "synthetic": False})
    with pytest.raises(ValueError, match="synthetic"):
        SurveyResponse.model_validate(record)


def test_summary_counts_non_response_and_does_not_impute_it() -> None:
    records = [_draw(MODEL, f"inc-{i}") for i in range(50)]
    summary = summarize(records)
    responded = [r for r in records if r.status is ResponseStatus.RESPONDED]
    assert summary.eligible == 50
    assert summary.responded == len(responded)
    assert summary.response_rate == len(responded) / 50
    assert summary.non_response_imputed is False


def test_summary_refuses_mixed_instruments_or_versions() -> None:
    with pytest.raises(SurveyContractError, match="nothing"):
        summarize([])
    bumped = _variant(model_version="1.1")
    with pytest.raises(SurveyContractError, match="not interchangeable"):
        summarize([_draw(MODEL, "inc-1"), _draw(bumped, "inc-2")])


@pytest.mark.parametrize("kind", [GroundTruthKind.MECHANISTIC, "invariant"])
def test_mechanistic_and_invariant_claims_are_allowed(kind) -> None:
    assert check_claim_kind(kind) in {GroundTruthKind.MECHANISTIC, GroundTruthKind.INVARIANT}


@pytest.mark.parametrize(
    "kind",
    [GroundTruthKind.EMPIRICAL, GroundTruthKind.ANALYTICAL, GroundTruthKind.REFERENCE_SIMULATION],
)
def test_empirical_and_other_claims_are_rejected(kind) -> None:
    with pytest.raises(SurveyContractError, match="not supported"):
        check_claim_kind(kind)
