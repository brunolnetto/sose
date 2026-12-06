"""Workload-mode contract of the Sales Pipeline domain (#732): chart, attributes, checks."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from sose.examples.catalog import metric_domain_catalog
from sose.examples.sales_pipeline import identity
from sose.examples.sales_pipeline import vocabulary as v
from sose.examples.sales_pipeline import workload_invariants as checks
from sose.examples.sales_pipeline.config import SalesPipelineConfig
from sose.examples.sales_pipeline.statecharts import LeadChart, OpportunityChart
from sose.examples.sales_pipeline.workload import (
    DEFAULTS,
    STEPS,
    assigned_rep,
    deal_attributes,
    is_settled,
    workload_support,
)
from sose.examples.sales_pipeline.workload_chart import CASE_TYPE, SalesWorkloadDealChart
from sose.workload.spec import WorkloadSpec

AT = datetime(2026, 1, 5, 9, tzinfo=UTC)


def _states(chart) -> set[str]:
    return {state.id for state in chart.states}


def test_the_deal_chart_joins_the_canonical_lead_and_opportunity_charts():
    lead = _states(LeadChart) - {"converted"}
    assert _states(SalesWorkloadDealChart) == lead | _states(OpportunityChart) | {"pending"}
    assert "pending" not in _states(LeadChart) | _states(OpportunityChart)
    assert metric_domain_catalog().get(v.DOMAIN_NAME).workload is workload_support


def test_support_describes_four_weighted_decision_points():
    described = workload_support.describe()
    assert described["case_entity_type"] == CASE_TYPE
    assert described["decision_points"] == {
        "close": {"candidates": ["lose", "win"], "weights": {"lose": 1.0, "win": 1.0},
                  "bounds": {}},
        "negotiation": {"candidates": ["lose", "negotiate"],
                        "weights": {"lose": 1.0, "negotiate": 2.0}, "bounds": {}},
        "proposal": {"candidates": ["lose", "propose"], "weights": {"lose": 1.0, "propose": 3.0},
                     "bounds": {}},
        "qualification": {"candidates": ["disqualify", "qualify"],
                          "weights": {"disqualify": 0.4, "qualify": 0.6}, "bounds": {}},
    }


@pytest.mark.parametrize(("workload", "message"), [
    ({"attributes": {"rep": {"kind": "constant", "value": "rep-1"}}}, "does not accept"),
    ({"attributes": {"loss_reason": {"kind": "uniform", "low": 0, "high": 1}}}, "accepts"),
    ({"decisions": {"renewal": {"win": 1.0}}}, "no decision point"),
    ({"decisions": {"close": {"sign": 1.0}}}, "no candidate events"),
])
def test_a_workload_that_does_not_fit_the_domain_is_refused(workload, message):
    spec = WorkloadSpec.model_validate({"arrival": {"kind": "schedule", "at": ["PT0S"]},
                                        **workload})
    with pytest.raises(ValueError, match=message):
        workload_support.validate(spec, domain=v.DOMAIN_NAME)


def test_deal_attributes_complete_and_normalize_the_draws():
    assert deal_attributes({}) == DEFAULTS
    drawn = deal_attributes({"amount_minor": 1_234_567.6, "discount_bp": "1500",
                             "term_months": "24", "loss_reason": "price"})
    assert drawn == {**DEFAULTS, "amount_minor": 1_234_568, "discount_bp": 1500,
                     "term_months": 24, "loss_reason": "price"}


@pytest.mark.parametrize(("attributes", "message"), [
    ({"amount_minor": True}, "is a number"),
    ({"amount_minor": 0}, "outside"),
    ({"discount_bp": 10_000}, "outside"),
    ({"term_months": "0"}, "outside"),
    ({"loss_reason": "weather"}, "not one of"),
    ({"disqualification_reason": "too_big"}, "not one of"),
])
def test_bad_deal_attributes_are_refused(attributes, message):
    with pytest.raises(ValueError, match=message):
        deal_attributes(attributes)


def test_reps_are_assigned_round_robin_and_settlement_is_explicit():
    config = SalesPipelineConfig()
    deals = [SimpleNamespace(attributes={"workload_index": index}) for index in range(3)]
    assert [assigned_rep(config, deal) for deal in deals] == ["rep-1", "rep-2", "rep-1"]
    assert is_settled(SimpleNamespace(state="disqualified", attributes={}))
    assert not is_settled(SimpleNamespace(state="closed_won", attributes={}))
    assert is_settled(SimpleNamespace(state="closed_lost", attributes={"released_at": "x"}))
    assert not is_settled(SimpleNamespace(state="proposal", attributes={"released_at": "x"}))
    assert STEPS["pending"](None, None) is False and STEPS["disqualified"](None, None) is False


@pytest.mark.parametrize("value", [None, 7, "not-a-date"])
def test_convert_needs_an_expected_close_date(value):
    assert SalesWorkloadDealChart.has_opportunity(None, expected_close_at=value) is False
    assert SalesWorkloadDealChart.has_opportunity(None, expected_close_at=AT.isoformat())


@pytest.mark.parametrize(
    ("guard", "refused", "accepted"),
    [
        ("contract_is_signed",
         ({"contract_id": "c-1", "contract_signed": False},
          {"contract_id": None, "contract_signed": True},
          {"contract_id": "", "contract_signed": True}, {}),
         {"contract_id": "c-1", "contract_signed": True}),
        ("has_rep", ({"rep": None}, {"rep": ""}, {"rep": 3}), {"rep": "rep-1"}),
        ("has_disqualification", ({"reason": "price"}, {}), {"reason": "no_budget"}),
        ("has_loss_reason", ({"reason": "no_budget"}, {}), {"reason": "price"}),
    ],
)
def test_each_deal_guard_refuses_a_missing_or_invalid_argument(guard, refused, accepted):
    check = getattr(SalesWorkloadDealChart, guard)
    assert [check(None, **kwargs) for kwargs in refused] == [False] * len(refused)
    assert check(None, **accepted) is True


def _store(*, reservations=(), definitions=(), entities=(), demands=(), events=()):
    return SimpleNamespace(
        resource_reservations=lambda: list(reservations),
        resource_definitions=lambda: list(definitions),
        resource_demands=lambda: list(demands),
        entities=lambda: list(entities), events=lambda: list(events),
        entity=lambda entity_type, entity_id: next(
            (e for e in entities if (e.entity_type, e.id) == (entity_type, entity_id)), None),
    )


def test_capacity_and_holding_violations_are_reported():
    rep = v.rep_resource("rep-1")
    store = _store(
        reservations=[SimpleNamespace(resource_name=rep, request_id="a"),
                      SimpleNamespace(resource_name=rep, request_id="b")],
        definitions=[SimpleNamespace(name=rep, capacity=1),
                     SimpleNamespace(name="other", capacity=0)],
        entities=[SimpleNamespace(entity_type=CASE_TYPE, id="d", state="proposal",
                                  attributes={"rep": "rep-1"})],
    )
    ok, detail = checks.capacity_respected(store)
    assert ok is False and "exceed capacity 1" in detail
    ok, detail = checks.open_deals_hold_their_rep(store)
    assert ok is False and "without its rep's capacity" in detail


def _event(trigger, to_state, at, from_state="x", entity_id="d"):
    return SimpleNamespace(name="entity.state_transition", entity_type=CASE_TYPE,
                           entity_id=entity_id, occurred_at=at,
                           payload={"trigger": trigger, "from_state": from_state,
                                    "to_state": to_state})


def _observation(entity, *transitions):
    case = SimpleNamespace(index=0, case_id="d", entity=entity, transitions=transitions)
    return SimpleNamespace(cases=(case,))


def test_two_terminal_transitions_are_reported():
    deal = SimpleNamespace(state="closed_lost", attributes={})
    observation = _observation(deal, _event("lose", "closed_lost", AT),
                               _event("lose", "closed_lost", AT))
    ok, detail = checks.single_terminal(observation)
    assert ok is False and "2 terminal transitions" in detail


def test_a_win_before_its_signature_is_reported():
    contract_id = identity.contract_id("d")
    contract = SimpleNamespace(entity_type=v.CONTRACT, id=contract_id, state="signed",
                               attributes={})
    signed = SimpleNamespace(name="entity.state_transition", entity_type=v.CONTRACT,
                             entity_id=contract_id, occurred_at=AT + timedelta(days=1),
                             payload={"trigger": "sign"})
    deal = SimpleNamespace(state="closed_won", attributes={"contract_id": contract_id})
    observation = _observation(deal, _event("win", "closed_won", AT))
    ok, detail = checks.outcomes_follow_contracts(
        _store(entities=[contract], events=[signed]), observation)
    assert ok is False and "won before or without its contract" in detail
