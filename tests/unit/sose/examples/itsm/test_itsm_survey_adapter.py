"""#746: the ITSM survey adapter over synthetic experiences (no simulation needed).

The experiences here are hand-built ``IncidentExperience`` values; the
integration tests read them from real workload runs. These tests pin the
binding to the #745 contract: population, signals, determinism, labels, and
that the score depends on the experience (mutation tests).
"""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime, timedelta

import pytest

import sose.examples.itsm.survey as survey_module
from sose.examples.itsm.experience import IncidentExperience
from sose.examples.itsm.survey import (
    CES_MODEL,
    CSAT_MODEL,
    SIGNALS,
    SurveyCoverage,
    load_model,
    signals_for,
    survey,
)
from sose.organizational.domain_reference_ground_truth import GroundTruthKind
from sose.survey import (
    InstrumentKind,
    NonResponseMechanism,
    ResponseStatus,
    SurveyContractError,
    check_claim_kind,
    parse_model,
)

CSAT, CES = load_model(CSAT_MODEL), load_model(CES_MODEL)
SEED = 20261206
T0 = datetime(2026, 5, 1, tzinfo=UTC)


def _experience(index: int, *, hours: float = 1.0, escalated: bool = False, reopened: bool = False,
                breached: bool = False, contacts: int | None = 1, customer: str | None = "acme",
                closed: bool = True) -> IncidentExperience:
    arrived = T0 + timedelta(minutes=index)
    resolved = arrived + timedelta(hours=hours)
    return IncidentExperience(
        incident_id=f"inc-{index}", customer_id=customer, arrived_at=arrived,
        first_response_at=arrived + timedelta(minutes=5), resolved_at=resolved,
        closed_at=resolved if closed else None, escalated=escalated, reopened=reopened,
        sla_breached=breached, contacts=contacts,
    )


GOOD = {"hours": 0.5}
BAD = {"hours": 8.0, "escalated": True, "reopened": True, "breached": True, "contacts": 4}


def _population(size: int = 2000) -> list[IncidentExperience]:
    """Half good, half bad experiences, interleaved."""
    return [_experience(i, customer=f"c{i % 37}", **(BAD if i % 2 else GOOD)) for i in range(size)]


def _expected_signals(model, experience: IncidentExperience) -> dict[str, float]:
    """Signals recomputed by hand from the experience, independently of ``SIGNALS``."""
    by_hand = {
        "resolution_hours": (experience.resolved_at - experience.arrived_at) / timedelta(hours=1),
        "escalated": float(experience.escalated), "reopened": float(experience.reopened),
        "sla_breached": float(experience.sla_breached), "repeat_contacts": experience.contacts - 1.0,
    }
    return {signal.name: by_hand[signal.name] for signal in model.signals}


def _top_box_z(model, experiences, result, favourable: set[int]) -> float:
    """Observed favourable answers among respondents vs. the model's expectation given the
    experience (MECHANISTIC; MAR response depends on signals only, not on the score)."""
    by_case = {e.incident_id: e for e in experiences}
    observed = expected = variance = 0.0
    for response in result.responses:
        if response.status is ResponseStatus.NON_RESPONSE:
            continue
        probabilities = model.category_probabilities(_expected_signals(model, by_case[response.subject.case_id]))
        p = sum(probabilities[score - model.instrument.scale.low] for score in favourable)
        observed += response.score in favourable
        expected += p
        variance += p * (1 - p)
    return (observed - expected) / math.sqrt(variance)


def test_packaged_models_are_assumed_versioned_and_bound_to_the_workload_incident():
    for model, kind, points in ((CSAT, InstrumentKind.CSAT, 5), (CES, InstrumentKind.CES, 7)):
        assert model.parameter_status == "assumed" and model.model_version == "1.0"
        assert model.instrument.kind is kind and model.instrument.scale.points == points
        population = model.instrument.population
        assert (population.domain, population.entity_type, population.trigger) == (
            "itsm", "itsm_workload_incident", "incident.closed")
        assert {signal.name for signal in model.signals} <= SIGNALS.keys()
        assert "ASSUMED" in model.rationale
    assert CSAT.response.mechanism is NonResponseMechanism.MAR
    assert CES.response.mechanism is NonResponseMechanism.MCAR
    # CES does not assume that elapsed time equals effort; FCR is not a signal of either.
    assert "resolution_hours" not in {signal.name for signal in CES.signals}
    assert not any("fcr" in signal.name or "first_contact" in signal.name
                   for model in (CSAT, CES) for signal in model.signals)


def test_signals_are_read_from_the_experience_only():
    bad = _experience(1, **BAD)
    assert signals_for(CSAT, bad) == {"resolution_hours": 8.0, "escalated": 1.0, "reopened": 1.0,
                                      "sla_breached": 1.0}
    assert signals_for(CES, bad) == {"repeat_contacts": 3.0, "escalated": 1.0, "reopened": 1.0}
    for experience in _population(20):
        for model in (CSAT, CES):
            assert signals_for(model, experience) == _expected_signals(model, experience)


def test_a_signal_the_domain_does_not_persist_is_refused():
    doc = json.loads(CSAT.canonical_json())
    doc["signals"][0] = {**doc["signals"][0], "name": "mood"}
    doc["score"]["terms"]["mood"] = doc["score"]["terms"].pop("resolution_hours")
    with pytest.raises(SurveyContractError, match=r"does not persist signals \['mood'\]"):
        survey(parse_model(doc), [_experience(0)], root_seed=SEED)


def test_population_coverage_and_unavailable_signals():
    experiences = [
        _experience(0), _experience(1, closed=False), _experience(2, customer=None, contacts=None),
        _experience(3, contacts=None), _experience(4, **BAD),
    ]
    csat = survey(CSAT, experiences, root_seed=SEED)
    ces = survey(CES, experiences, root_seed=SEED)
    assert csat.coverage == SurveyCoverage(
        incidents=5, open=1, without_customer=1, eligible=3, unavailable=0,
        responded=csat.coverage.responded, non_response=3 - csat.coverage.responded)
    assert [r.subject.case_id for r in csat.responses] == ["inc-0", "inc-3", "inc-4"]
    # Incident 3's contacts are not linked: no CES record and no imputed value.
    assert (ces.coverage.eligible, ces.coverage.unavailable, len(ces.responses)) == (3, 1, 2)
    assert not ces.coverage.exact and ces.metric is None
    assert ces.summary is not None and ces.summary.eligible == 2


def test_no_customer_identity_means_no_population():
    experiences = [_experience(i, customer=None, contacts=None) for i in range(5)]
    for model in (CSAT, CES):
        result = survey(model, experiences, root_seed=SEED)
        assert result.responses == () and result.summary is None and result.metric is None
        assert (result.coverage.without_customer, result.coverage.eligible) == (5, 0)
        assert result.coverage.response_rate is None


def test_records_point_to_the_experience_model_and_seed_and_are_labeled_synthetic():
    experience = _experience(7, **BAD)
    (record,) = survey(CSAT, [experience], root_seed=SEED).responses
    assert record.subject.case_id == "inc-7" and record.subject.respondent_id == "acme"
    assert record.subject.entity_type == "itsm_workload_incident" and record.subject.wave == 0
    assert record.observed_at_us == (experience.closed_at - datetime(1970, 1, 1, tzinfo=UTC)) // timedelta(
        microseconds=1)
    provenance = record.provenance
    assert (provenance.synthetic, provenance.parameter_status) == (True, "assumed")
    assert (provenance.model_id, provenance.model_version) == ("itsm-workload-csat", "1.0")
    assert provenance.parameters_hash == CSAT.parameters_hash and provenance.root_seed == SEED
    result = survey(CSAT, [experience], root_seed=SEED)
    assert (result.evidence, result.parameter_status) == ("synthetic", "assumed")
    for kind in (GroundTruthKind.EMPIRICAL, GroundTruthKind.ANALYTICAL):
        with pytest.raises(SurveyContractError):
            check_claim_kind(kind)


def test_same_seed_same_records_regardless_of_order_and_another_seed_differs():
    population = _population(200)
    first = survey(CSAT, population, root_seed=SEED)
    again = survey(CSAT, list(reversed(population)), root_seed=SEED)
    assert sorted(r.model_dump_json() for r in first.responses) == sorted(
        r.model_dump_json() for r in again.responses)
    other = survey(CSAT, population, root_seed=SEED + 1)
    assert [r.score for r in other.responses] != [r.score for r in first.responses]


def test_metrics_are_the_contract_headlines_over_respondents():
    population = _population(400)
    csat, ces = survey(CSAT, population, root_seed=SEED), survey(CES, population, root_seed=SEED)
    scores = [r.score for r in csat.responses if r.score is not None]
    assert csat.metric == sum(score >= 4 for score in scores) / len(scores)
    ces_scores = [r.score for r in ces.responses if r.score is not None]
    assert ces.metric == sum(ces_scores) / len(ces_scores)
    assert csat.coverage.response_rate == csat.summary.response_rate == len(scores) / 400


@pytest.mark.parametrize(("model", "favourable"), [(CSAT, {4, 5}), (CES, {6, 7})])
def test_scores_follow_the_experience_mechanistically(model, favourable):
    population = _population()
    result = survey(model, population, root_seed=SEED)
    assert abs(_top_box_z(model, population, result, favourable)) < 4.0
    good = [r.score for r in result.responses if r.score is not None and r.signals["reopened"] == 0]
    bad = [r.score for r in result.responses if r.score is not None and r.signals["reopened"] == 1]
    assert sum(good) / len(good) - sum(bad) / len(bad) > 1.0


def test_mar_non_response_follows_the_experience():
    population = _population()
    result = survey(CSAT, population, root_seed=SEED)
    for flag in (0.0, 1.0):
        group = [r for r in result.responses if r.signals["reopened"] == flag]
        expected = CSAT.response_probability(group[0].signals)
        observed = sum(r.status is ResponseStatus.RESPONDED for r in group) / len(group)
        assert abs(observed - expected) < 4 * math.sqrt(expected * (1 - expected) / len(group))


def test_mutation_score_drawn_from_a_fixed_experience_is_detected(monkeypatch):
    """A score independent of the experience (every draw sees a good experience) fails."""
    real = survey_module.respond

    def fixed_experience(model, *, signals, **kwargs):
        return real(model, signals=dict.fromkeys(signals, 0.0), **kwargs)

    monkeypatch.setattr(survey_module, "respond", fixed_experience)
    population = _population()
    result = survey(CSAT, population, root_seed=SEED)
    assert _top_box_z(CSAT, population, result, {4, 5}) > 4.0


def test_mutation_signals_not_read_from_the_experience_are_detected(monkeypatch):
    monkeypatch.setitem(SIGNALS, "reopened", lambda experience: 0.0)
    bad = _experience(1, **BAD)
    assert signals_for(CSAT, bad) != _expected_signals(CSAT, bad)
    # One dropped signal is a smaller effect: a larger population still detects it.
    population = _population(8000)
    assert _top_box_z(CSAT, population, survey(CSAT, population, root_seed=SEED), {4, 5}) > 4.0


def test_mutation_surveying_incidents_without_a_customer_is_detected(monkeypatch):
    monkeypatch.setattr(IncidentExperience, "has_customer", property(lambda self: True))
    with pytest.raises(ValueError, match="respondent_id"):
        survey(CSAT, [_experience(0, customer=None)], root_seed=SEED)
