"""#1079: units of the digital-chain contracts, intakes and referential check."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from sose.examples.boundary_intake import IntakeEffects
from sose.examples.commerce_run.references import DanglingReferenceError, LastTick
from sose.examples.digital_service import check_digital_references, trace_leads
from sose.examples.product_usage import subscription_intake
from sose.examples.product_usage.definition import definition as product_definition
from sose.examples.product_usage.subscription_intake import SubscriptionIntake, usage_plan
from sose.examples.sales_pipeline.definition import definition as sales_definition
from sose.examples.sales_pipeline.intake_config import MarketingIntake
from sose.examples.sales_pipeline.marketing_intake import plan
from sose.examples.subscription_saas.definition import definition as subscription_definition
from sose.examples.subscription_saas.sales_intake import SalesIntake, tenure
from sose.persistence.memory import MemoryPersistence

T0 = datetime(2027, 6, 7, 9, tzinfo=UTC)


def _at(hours: int) -> str:
    return (T0 + timedelta(hours=hours)).isoformat()


@pytest.mark.parametrize(("definition", "block"), [
    (sales_definition, "marketing_intake"), (subscription_definition, "sales_intake"),
    (product_definition, "subscription_intake")])
def test_an_unset_intake_is_omitted_and_a_set_one_serializes(definition, block):
    assert block not in definition.default_config().model_dump(mode="json")
    assert definition.parse_config({block: {}}).model_dump(mode="json")[block]


@pytest.mark.parametrize(("model", "fields", "message"), [
    (MarketingIntake, {"decision_delay_min": "P3D", "decision_delay_max": "P1D"}, "decision_delay_min"),
    (MarketingIntake, {"amount_min_minor": 9, "amount_max_minor": 1}, "amount_min_minor"),
    (SalesIntake, {"tenure_min": "P9D", "tenure_max": "P1D"}, "tenure_min"),
    (SubscriptionIntake, {"uses_min": 5, "uses_max": 1}, "uses_min"),
])
def test_an_intake_refuses_an_inverted_window(model, fields, message):
    with pytest.raises(ValidationError, match=message):
        model.model_validate(fields)


@pytest.mark.parametrize(("definition", "config", "message"), [
    (sales_definition, {"marketing_intake": {}, "subscriptions": {"owner": "billing"}}, "subscriptions"),
    (sales_definition, {"marketing_intake": {}, "forecast": {}}, "forecast"),
    (subscription_definition, {"sales_intake": {}, "auto_progress_plan_change": False}, "auto_progress"),
    (product_definition, {"subscription_intake": {}, "auto_progress": False}, "auto_progress"),
])
def test_an_intake_refuses_a_combination_that_would_do_nothing(definition, config, message):
    with pytest.raises(ValidationError, match=message):
        definition.parse_config(config)


def test_the_draws_are_keyed_by_the_upstream_fact_only():
    intake = MarketingIntake(win_probability=0.5, amount_min_minor=5, amount_max_minor=5)
    drawn = [plan(intake, lead_id=f"lead-{n}", seed=3) for n in range(40)]
    assert drawn == [plan(intake, lead_id=f"lead-{n}", seed=3) for n in range(40)]
    assert {d["amount_minor"] for d in drawn} == {5}
    assert {d["won"] for d in drawn} == {True, False}
    assert all((d["loss_reason"] is None) == d["won"] for d in drawn)
    assert tenure(SalesIntake(churn_probability=0.0), opportunity_id="o", seed=1) is None
    window = SalesIntake(churn_probability=1.0, tenure_min="P1D", tenure_max="P2D")
    assert timedelta(days=1) <= tenure(window, opportunity_id="o", seed=1) <= timedelta(days=2)
    days = usage_plan(SubscriptionIntake(usage_days=30, uses_min=2, uses_max=3), subscription_id="s", seed=9)
    assert 0 < len(days) < 30 and {uses for _day, uses in days} == {2, 3}


class _Engine:
    owner_id = "product_usage"


def test_withdrawing_a_command_that_is_not_pending_is_a_miss():
    store = MemoryPersistence()
    with store.transaction() as uow:
        assert IntakeEffects(_Engine(), "prefix").withdraw(uow, "entity", "record") is False


def test_a_churn_before_its_grant_breaks_causal_order():
    class _Message:
        message_id, correlation_id = "m", "c"

        def payload(self):
            return {"subscription_id": "s"}

    intake = subscription_intake._Intake(_Engine(), SubscriptionIntake(), seed=1)
    with MemoryPersistence().transaction() as uow, pytest.raises(RuntimeError, match="causal order"):
        intake.revoke(_Message(), uow)


def _rows(**states) -> dict[str, list[dict]]:
    """A one-lead chain: lead, opportunity, subscription, entitlement and one use, in ``states``."""
    rows = {
        "marketing_lead": [{"entity_id": "L", "state": states.get("lead", "sql"), "updated_at": _at(0)}],
        "sales_inbound_opportunity": [{"entity_id": "O", "state": states.get("opportunity", "closed_won"),
                                       "marketing_lead_id": "L", "updated_at": _at(6)}],
        "saas_inbound_subscription": [{"entity_id": "S", "state": states.get("subscription", "active"),
                                       "opportunity_id": "O", "marketing_lead_id": "L", "updated_at": _at(12)}],
        "product_entitlement": [{"entity_id": "E", "state": states.get("entitlement", "active"),
                                 "subscription_id": "S", "opportunity_id": "O", "marketing_lead_id": "L",
                                 "updated_at": _at(18)}],
        "product_entitled_use": [{"entity_id": "U", "state": "recorded", "entitlement_id": "E",
                                  "subscription_id": "S", "uses": 4, "updated_at": _at(24)}],
    }
    for entity_type in states.get("drop", ()):
        rows[entity_type] = []
    return rows


def test_a_complete_chain_resolves_and_is_traced():
    assert check_digital_references(_rows())["dangling"] == 0
    assert trace_leads(_rows()) == {"L": {"opportunity": ("O", "closed_won"), "subscription": ("S", "active"),
                                          "entitlement": ("E", "active"), "uses": 4}}
    assert trace_leads(_rows(lead="rejected")) == {}


@pytest.mark.parametrize(("rows", "rule"), [
    (_rows(drop=("marketing_lead",)), "sales_inbound_opportunity.marketing_lead_id"),
    (_rows(opportunity="closed_lost"), "lost sales_inbound_opportunity not subscribed"),
    (_rows(subscription="churned"), "churned saas_inbound_subscription revoked"),
    (_rows(subscription="churned", entitlement="revoked"), "product_entitled_use not after revocation"),
    (_rows(drop=("saas_inbound_subscription", "product_entitlement", "product_entitled_use")),
     "won sales_inbound_opportunity subscribed"),
])
def test_a_broken_chain_is_a_dangling_reference(rows, rule):
    report = check_digital_references(rows, strict=False)
    assert report["rules"][rule]["dangling"]
    with pytest.raises(DanglingReferenceError, match="do not resolve"):
        check_digital_references(rows)


def test_a_fact_of_the_last_tick_may_wait_for_its_consumer():
    rows = _rows(drop=("saas_inbound_subscription", "product_entitlement", "product_entitled_use"))
    last_tick = LastTick(start=T0 + timedelta(hours=3), cut=T0 + timedelta(hours=9))
    report = check_digital_references(rows, last_tick=last_tick)
    assert report["dangling"] == 0
    assert report["waiting"] == {"won_in_the_last_tick": ["O"]}


def test_a_delivery_another_owner_holds_is_left_alone():
    from types import SimpleNamespace

    from sose.composition.boundary import BoundaryService
    from sose.composition.model import BoundaryMessage
    from sose.examples.boundary_handoff import consume_due, due_deliveries

    store, contract = MemoryPersistence(), ("marketing_funnel.lead_accepted", 1)
    service = BoundaryService(store)
    service.publish(BoundaryMessage.create(
        contract_name=contract[0], contract_version=1, source_domain="marketing_funnel", source_identity="L",
        destination_domain="sales_pipeline", occurrence_key="accept", correlation_id="c", causation_id=None,
        produced_at=T0, payload={"marketing_lead_id": "L"}))
    [(_, delivery)] = due_deliveries(store, T0, domain="sales_pipeline", contract=contract,
                                        source_domain="marketing_funnel")
    assert service.claim_delivery(delivery_id=delivery.delivery_id, owner_id="other", now=T0,
                                  lease_duration=timedelta(days=1), destination_domain="sales_pipeline",
                                  accepted_contracts=frozenset({contract})) is not None
    engine = SimpleNamespace(owner_id="sales", context=SimpleNamespace(clock=SimpleNamespace(now=T0)))
    assert consume_due(store, engine, domain="sales_pipeline", source_domain="marketing_funnel",
                       handlers={contract: lambda message, uow: "effect"}, duration=timedelta(hours=1)) == 0
