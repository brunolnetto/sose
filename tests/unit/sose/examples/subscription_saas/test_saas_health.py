"""#747: lifecycle health is a derived composite with assumed weights, not a survey draw."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest

import sose.examples.subscription_saas.survey as survey_module
from sose.examples.subscription_saas.experience import ENDED
from sose.examples.subscription_saas.health import (
    COMPONENTS,
    HEALTH_MODEL,
    health,
    load_health_model,
    parse_health_model,
)
from sose.examples.subscription_saas.survey import NPS_MODEL, experience_metrics, load_model
from sose.persistence.memory import MemoryPersistence
from sose.survey import SurveyContractError, parse_model
from tests.unit.sose.examples.subscription_saas.test_saas_survey_adapter import (
    END,
    SEED,
    _change,
    _sub,
)

MODEL = load_health_model()


def _doc() -> dict:
    return json.loads(MODEL.model_dump_json())


def test_packaged_model_is_a_versioned_assumed_derived_composite():
    assert HEALTH_MODEL == "saas-lifecycle-health-v1.json"
    assert (MODEL.kind, MODEL.parameter_status, MODEL.model_version) == ("derived_composite", "assumed", "1.0")
    assert {c.name: c.weight for c in MODEL.components} == {
        "retained": 0.5, "no_cancellation_request": 0.3, "provisioning": 0.2}
    assert "ASSUMED" in MODEL.rationale and "not an observation" in MODEL.rationale
    result = health(MODEL, [_sub(0)])
    assert (result.kind, result.parameter_status, result.observed) == ("derived_composite", "assumed", False)
    assert result.parameters_hash == MODEL.parameters_hash


@pytest.mark.parametrize(("kwargs", "components", "score"), [
    ({"lags": ()}, (1.0, 1.0, 1.0), 100.0),
    ({"lags": (1.0, 2.0)}, (1.0, 1.0, 0.5), 90.0),
    ({"lags": (9.0,)}, (1.0, 1.0, 0.0), 80.0),
    ({"requests": 1, "withdrawals": 1}, (1.0, 0.0, 0.875), 67.5),
    ({"requests": 1}, (0.0, 0.0, 0.875), 17.5),
    ({"requests": 2, "withdrawals": 1, "lags": (5.0,)}, (0.0, 0.0, 0.0), 0.0),
])
def test_components_and_score_by_hand(kwargs, components, score):
    (result,) = health(MODEL, [_sub(0, **kwargs)]).scores
    assert tuple(result.components[name] for name in ("retained", "no_cancellation_request", "provisioning")) \
        == components
    assert result.score == pytest.approx(score)
    assert 0.0 <= result.score <= 100.0


def test_a_switch_not_committed_counts_its_wait_so_far():
    open_change = _change("sub-0000", 1, lag=None)
    sub = _sub(0, changes=(open_change,))
    waited = (END - open_change.applied_at) / timedelta(hours=1)
    assert waited > 4.0
    assert health(MODEL, [sub]).scores[0].components["provisioning"] == 0.0


def test_ended_subscriptions_have_no_health_and_identity_is_not_needed():
    subs = [_sub(0, ended=True, requests=1), _sub(1, customer=None)]
    assert subs[0].state == ENDED
    result = health(MODEL, subs)
    assert (result.subscriptions, result.ended) == (2, 1)
    assert [s.subscription_id for s in result.scores] == ["sub-0001"]
    assert result.mean == result.scores[0].score
    assert health(MODEL, [subs[0]]).mean is None


@pytest.mark.parametrize("name", ["nps", "csat", "score", "product_usage", "billing_failures"])
def test_a_component_outside_the_persisted_lifecycle_is_refused(name):
    doc = _doc()
    doc["components"][0]["name"] = name
    with pytest.raises(SurveyContractError, match="unknown health component"):
        parse_health_model(json.dumps(doc))


@pytest.mark.parametrize(("mutate", "message"), [
    (lambda d: d["components"][0].update(weight=0.4), "sum to 1"),
    (lambda d: d["components"].append(dict(d["components"][0])), "duplicate"),
    (lambda d: d["components"][2].pop("cap"), "needs cap"),
    (lambda d: d["components"][0].update(cap=1.0), "takes no cap"),
    (lambda d: d.update(parameter_status="calibrated"), "parameter_status"),
    (lambda d: d.update(kind="observation"), "kind"),
])
def test_invalid_documents_are_refused(mutate, message):
    doc = _doc()
    mutate(doc)
    with pytest.raises(SurveyContractError, match=message):
        parse_health_model(json.dumps(doc))


def test_health_is_independent_of_survey_responses_and_seed(monkeypatch):
    """Health never reads a draw: other seeds or survey models leave it unchanged, and
    other health weights leave the survey records unchanged."""
    subs = tuple(_sub(i, customer=f"c{i}", lags=(i % 5,), requests=int(i % 3 > 0),
                      withdrawals=int(i % 3 == 1)) for i in range(60))
    monkeypatch.setattr(survey_module, "subscription_experiences", lambda store, observed_until: subs)
    doc = _doc()
    doc["components"][0]["weight"], doc["components"][1]["weight"] = 0.6, 0.2
    reweighted = parse_health_model(json.dumps(doc))
    nps_doc = json.loads(load_model(NPS_MODEL).canonical_json())
    nps_doc["model_version"], nps_doc["score"]["terms"]["tenure_days"]["coefficient"] = "1.1", 2.0

    def run(seed, **models):
        return experience_metrics(None, start_at=END, observed_until=END, root_seed=seed, **models)

    base = run(SEED)
    assert base.nps.responses and base.csat.responses
    for other in (run(SEED + 1), run(SEED, nps_model=parse_model(nps_doc))):
        assert other.health == base.health
    assert run(SEED + 1).nps.responses != base.nps.responses
    other = run(SEED, health_model=reweighted)
    assert (other.csat, other.nps) == (base.csat, base.nps)
    assert [s.components for s in other.health.scores] == [s.components for s in base.health.scores]
    assert [s.score for s in other.health.scores] != [s.score for s in base.health.scores]
    assert set(COMPONENTS) == {"retained", "no_cancellation_request", "provisioning"}


def test_negative_seed_is_refused():
    with pytest.raises(SurveyContractError, match="non-negative"):
        experience_metrics(MemoryPersistence(), start_at=END, observed_until=END, root_seed=-1)
