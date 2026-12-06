"""#747: the Subscription SaaS survey adapter over hand-built experiences (no simulation).

The integration tests read the experiences from real runs. These tests pin the
binding to the #745 contract: respondent unit and population, signals,
determinism, labels, and that scores depend on the experience (mutation tests).
"""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime, timedelta

import pytest

import sose.examples.subscription_saas.survey as survey_module
from sose.examples.subscription_saas.experience import PlanChangeExperience, SubscriptionExperience
from sose.examples.subscription_saas.survey import (
    CSAT_MODEL,
    CSAT_SIGNALS,
    NPS_MODEL,
    NPS_SIGNALS,
    accounts,
    csat,
    load_model,
    model_table,
    nps,
    signals_for,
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

CSAT, NPS = load_model(CSAT_MODEL), load_model(NPS_MODEL)
SEED = 20261206
T0 = datetime(2027, 3, 1, 9, tzinfo=UTC)
END = T0 + timedelta(days=20)
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def _change(sub: str, ordinal: int = 1, *, lag: float | None = 0.5, applied: bool = True,
            cancelled: bool = False) -> PlanChangeExperience:
    effective = T0 + timedelta(days=ordinal)
    return PlanChangeExperience(
        change_id=f"{sub}-change-{ordinal}", subscription_id=sub, ordinal=ordinal, from_plan="basic",
        to_plan="pro", effective_at=effective, applied_at=effective if applied else None,
        cancelled_at=effective if cancelled else None,
        provisioned_at=effective + timedelta(hours=lag) if applied and lag is not None else None,
    )


def _sub(index: int, *, customer: str | None = "acme", lags=(0.5,), requests: int = 0,
         withdrawals: int = 0, ended: bool = False, start_days: float = 0.0,
         changes=None) -> SubscriptionExperience:
    sid = f"sub-{index:04d}"
    return SubscriptionExperience(
        subscription_id=sid, customer_id=customer, term_start_at=T0 + timedelta(days=start_days),
        observed_until=END, cancellation_requests=requests, cancellation_withdrawals=withdrawals,
        ended_at=END - timedelta(days=1) if ended else None,
        plan_changes=changes if changes is not None else tuple(
            _change(sid, n + 1, lag=lag) for n, lag in enumerate(lags)),
    )


GOOD, BAD = 0.1, 3.0


def _population(size: int = 2000) -> list[SubscriptionExperience]:
    """One account per subscription; half waited GOOD, half BAD hours for their switch."""
    return [_sub(i, customer=f"c{i}", lags=(BAD if i % 2 else GOOD,), start_days=(i % 40) / 4)
            for i in range(size)]


def _by_hand_csat(change: PlanChangeExperience) -> dict[str, float]:
    return {"provisioning_hours": (change.provisioned_at - change.applied_at).total_seconds() / 3600}


def _by_hand_nps(subs) -> dict[str, float]:
    waits = [(c.provisioned_at - c.applied_at).total_seconds() / 3600
             for s in subs for c in s.plan_changes if c.applied_at]
    return {"provisioning_hours": max(waits, default=0.0),
            "tenure_days": max((END - s.term_start_at).total_seconds() / 86400 for s in subs)}


def _favourable_z(model, result, favourable: set[int]) -> float:
    """Observed favourable answers vs. the model's expectation given the realized signals
    (MECHANISTIC; MCAR/MAR response depends on signals only, not on the score)."""
    observed = expected = variance = 0.0
    for response in result.responses:
        if response.status is ResponseStatus.NON_RESPONSE:
            continue
        probabilities = model.category_probabilities(response.signals)
        p = sum(probabilities[score - model.instrument.scale.low] for score in favourable)
        observed += response.score in favourable
        expected += p
        variance += p * (1 - p)
    return (observed - expected) / math.sqrt(variance)


def _honest_z(model, population, result, favourable, by_hand) -> float:
    """As ``_favourable_z`` but with signals recomputed by hand from the experience."""
    units = {u.change_id if model is CSAT else u.subscriptions[0].subscription_id: u for u in population}
    observed = expected = variance = 0.0
    for response in result.responses:
        if response.score is None:
            continue
        probabilities = model.category_probabilities(by_hand(units[response.subject.case_id]))
        p = sum(probabilities[s - model.instrument.scale.low] for s in favourable)
        observed, expected, variance = observed + (response.score in favourable), expected + p, variance + p * (1 - p)
    return (observed - expected) / math.sqrt(variance)


def test_packaged_models_are_assumed_versioned_and_bound_to_persisted_entities():
    for model, kind, points, entity, trigger in (
        (CSAT, InstrumentKind.CSAT, 5, "saas_change_request", "plan_change.provisioned"),
        (NPS, InstrumentKind.NPS, 11, "saas_subscription", "relationship.window_end"),
    ):
        assert model.parameter_status == "assumed" and model.model_version == "1.0"
        assert model.instrument.kind is kind and model.instrument.scale.points == points
        population = model.instrument.population
        assert (population.domain, population.entity_type, population.trigger) == (
            "subscription_saas", entity, trigger)
        assert {signal.name for signal in model.signals} <= model_table(model).keys()
        assert "ASSUMED" in model.rationale
    assert CSAT.response.mechanism is NonResponseMechanism.MAR
    assert NPS.response.mechanism is NonResponseMechanism.MCAR
    # Retention is an outcome, not a delivered experience; usage and billing are not persisted.
    names = {signal.name for model in (CSAT, NPS) for signal in model.signals}
    assert not any(word in name for name in names
                   for word in ("cancel", "churn", "retain", "usage", "billing", "payment", "health"))


def test_signals_are_read_from_the_experience_only():
    subs = [_sub(1, lags=(0.25, 2.0), start_days=3), _sub(2, lags=(), start_days=1)]
    for change in subs[0].plan_changes:
        assert signals_for(CSAT, CSAT_SIGNALS, change) == _by_hand_csat(change)
    (account,), _ = accounts(subs)
    assert signals_for(NPS, NPS_SIGNALS, account) == _by_hand_nps(subs) == {
        "provisioning_hours": 2.0, "tenure_days": 19.0}


def test_a_signal_the_domain_does_not_persist_is_refused():
    doc = json.loads(NPS.canonical_json())
    doc["signals"][1] = {**doc["signals"][1], "name": "product_usage_minutes"}
    doc["score"]["terms"]["product_usage_minutes"] = doc["score"]["terms"].pop("tenure_days")
    with pytest.raises(SurveyContractError, match=r"does not persist signals \['product_usage_minutes'\]"):
        nps(parse_model(doc), [_sub(0)], root_seed=SEED)
    doc = json.loads(CSAT.canonical_json())
    doc["instrument"]["population"]["entity_type"] = "saas_entitlement"
    with pytest.raises(SurveyContractError, match="no Subscription SaaS survey population"):
        csat(parse_model(doc), [_sub(0)], root_seed=SEED)


def test_csat_population_is_provisioned_changes_of_identified_accounts():
    subs = [
        _sub(0, changes=(_change("sub-0000", 1, lag=1.0), _change("sub-0000", 2, applied=False))),
        _sub(1, changes=(_change("sub-0001", 1, lag=None),)),  # applied, switch not committed yet
        _sub(2, changes=(_change("sub-0002", 1, applied=False, cancelled=True),)),
        _sub(3, customer=None),
        _sub(4, lags=()),
    ]
    result = csat(CSAT, subs, root_seed=SEED)
    coverage = result.coverage
    assert (coverage.units, coverage.eligible, coverage.unavailable) == (5, 1, 0)
    assert coverage.excluded == {"pending": 2, "cancelled": 1, "without_customer": 1}
    assert [r.subject.case_id for r in result.responses] == ["sub-0000-change-1"]
    assert coverage.responded + coverage.non_response == 1 and coverage.exact


def test_nps_respondent_is_the_account_not_the_subscription():
    subs = [
        _sub(0, customer="acme", start_days=2), _sub(1, customer="acme", start_days=0, lags=(2.0,)),
        _sub(2, customer="globex"), _sub(3, customer=None), _sub(4, customer="initech", ended=True),
        _sub(5, customer="globex", ended=True),
    ]
    result = nps(NPS, sorted(subs, key=lambda s: (s.term_start_at, s.subscription_id)), root_seed=SEED)
    coverage = result.coverage
    assert (coverage.units, coverage.eligible) == (6, 2)
    assert coverage.excluded == {"without_customer": 1, "churned": 2, "merged": 1}
    assert coverage.units == sum(coverage.excluded.values()) + coverage.eligible
    by_account = {r.subject.respondent_id: r for r in result.responses}
    assert set(by_account) == {"acme", "globex"}
    # One record for acme's two subscriptions: the earliest is the case, signals aggregate both.
    assert by_account["acme"].subject.case_id == "sub-0001"
    assert by_account["acme"].signals == {"provisioning_hours": 2.0, "tenure_days": 20.0}
    # globex's ended subscription is not part of its current experience.
    assert by_account["globex"].subject.case_id == "sub-0002"
    assert {r.observed_at_us for r in result.responses} == {(END - EPOCH) // timedelta(microseconds=1)}


def test_unknown_experience_is_unavailable_and_the_metric_is_not_exact():
    subs = [_sub(0, customer="a"), _sub(1, customer="b", changes=(_change("sub-0001", 1, lag=None),))]
    result = nps(NPS, subs, root_seed=SEED)
    assert (result.coverage.eligible, result.coverage.unavailable, len(result.responses)) == (2, 1, 1)
    assert not result.coverage.exact and result.metric is None
    assert result.summary is not None and result.summary.eligible == 1


def test_no_customer_identity_means_no_population():
    subs = [_sub(i, customer=None) for i in range(4)]
    for model, survey in ((CSAT, csat), (NPS, nps)):
        result = survey(model, subs, root_seed=SEED)
        assert result.responses == () and result.summary is None and result.metric is None
        assert (result.coverage.excluded["without_customer"], result.coverage.eligible) == (4, 0)
        assert result.coverage.response_rate is None


def test_cancellation_is_not_an_nps_signal():
    """Health reads cancellation; NPS must not (it would mix churn with declared sentiment)."""
    calm, leaving = _sub(0), _sub(0, requests=1)
    assert nps(NPS, [calm], root_seed=SEED).responses == nps(NPS, [leaving], root_seed=SEED).responses


def test_records_point_to_the_experience_model_and_seed_and_are_labeled_synthetic():
    sub = _sub(7, lags=(1.5,))
    (record,) = csat(CSAT, [sub], root_seed=SEED).responses
    change = sub.plan_changes[0]
    assert record.subject.model_dump() == {"respondent_id": "acme", "domain": "subscription_saas",
                                           "entity_type": "saas_change_request",
                                           "case_id": change.change_id, "wave": 0}
    assert record.observed_at_us == (change.provisioned_at - EPOCH) // timedelta(microseconds=1)
    provenance = record.provenance
    assert (provenance.synthetic, provenance.parameter_status, provenance.root_seed) == (True, "assumed", SEED)
    assert (provenance.model_id, provenance.parameters_hash) == ("saas-plan-change-csat", CSAT.parameters_hash)
    result = csat(CSAT, [sub], root_seed=SEED)
    assert (result.evidence, result.parameter_status) == ("synthetic", "assumed")
    for kind in (GroundTruthKind.EMPIRICAL, GroundTruthKind.ANALYTICAL):
        with pytest.raises(SurveyContractError):
            check_claim_kind(kind)


def test_same_seed_same_records_regardless_of_order_and_another_seed_differs():
    population = _population(200)
    for model, survey in ((CSAT, csat), (NPS, nps)):
        first = survey(model, population, root_seed=SEED)
        again = survey(model, list(reversed(population)), root_seed=SEED)
        assert sorted(r.model_dump_json() for r in first.responses) == sorted(
            r.model_dump_json() for r in again.responses)
        other = survey(model, population, root_seed=SEED + 1)
        assert [r.score for r in other.responses] != [r.score for r in first.responses]


def test_metrics_are_the_contract_headlines_over_respondents():
    population = _population(600)
    result = csat(CSAT, population, root_seed=SEED)
    scores = [r.score for r in result.responses if r.score is not None]
    assert result.metric == sum(score >= 4 for score in scores) / len(scores)
    assert result.coverage.response_rate == result.summary.response_rate == len(scores) / 600
    result = nps(NPS, population, root_seed=SEED)
    scores = [r.score for r in result.responses if r.score is not None]
    assert all(0 <= score <= 10 for score in scores)
    assert result.metric == 100.0 * (sum(s >= 9 for s in scores) - sum(s <= 6 for s in scores)) / len(scores)


@pytest.mark.parametrize(("model", "survey", "favourable"), [(CSAT, csat, {4, 5}), (NPS, nps, {9, 10})])
def test_scores_follow_the_experience_mechanistically(model, survey, favourable):
    population = _population(4000)
    result = survey(model, population, root_seed=SEED)
    assert abs(_favourable_z(model, result, favourable)) < 4.0
    quick = [r.score for r in result.responses if r.score is not None and r.signals["provisioning_hours"] == GOOD]
    slow = [r.score for r in result.responses if r.score is not None and r.signals["provisioning_hours"] == BAD]
    assert sum(quick) / len(quick) - sum(slow) / len(slow) > 0.8


def test_mar_non_response_follows_the_experience():
    result = csat(CSAT, _population(), root_seed=SEED)
    for wait in (GOOD, BAD):
        group = [r for r in result.responses if r.signals["provisioning_hours"] == wait]
        expected = CSAT.response_probability(group[0].signals)
        observed = sum(r.status is ResponseStatus.RESPONDED for r in group) / len(group)
        assert abs(observed - expected) < 4 * math.sqrt(expected * (1 - expected) / len(group))


def test_mutation_score_drawn_from_a_fixed_experience_is_detected(monkeypatch):
    """A score independent of the experience (every draw sees a quick switch) fails."""
    real = survey_module.respond

    def fixed_experience(model, *, signals, **kwargs):
        return real(model, signals={**signals, "provisioning_hours": 0.0}, **kwargs)

    monkeypatch.setattr(survey_module, "respond", fixed_experience)
    population = [_change(f"s{i}", 1, lag=BAD if i % 2 else GOOD) for i in range(4000)]
    subs = [_sub(i, customer=f"c{i}", changes=(change,)) for i, change in enumerate(population)]
    result = csat(CSAT, subs, root_seed=SEED)
    assert _honest_z(CSAT, population, result, {4, 5}, _by_hand_csat) > 4.0


def test_mutation_signals_not_read_from_the_experience_are_detected(monkeypatch):
    monkeypatch.setitem(NPS_SIGNALS, "provisioning_hours", lambda account: 0.0)
    population = _population(4000)
    found, _ = accounts(population)
    result = nps(NPS, population, root_seed=SEED)
    assert _honest_z(NPS, found, result, {9, 10}, lambda a: _by_hand_nps(a.subscriptions)) > 4.0


def test_mutation_surveying_subscriptions_without_an_account_is_detected(monkeypatch):
    monkeypatch.setattr(survey_module, "accounts", lambda experiences: (
        tuple(survey_module.AccountExperience(customer_id=s.customer_id, subscriptions=(s,),
                                              observed_until=END) for s in experiences), {}))
    with pytest.raises(ValueError, match="respondent_id"):
        nps(NPS, [_sub(0, customer=None)], root_seed=SEED)
