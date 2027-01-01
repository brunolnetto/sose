"""#1079: units of the digital-chain contracts, intakes and referential check."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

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
    assert definition.parse_config({block: {"source_job_id": "producer"}}).model_dump(mode="json")[block]
    with pytest.raises(ValidationError, match="source_job_id"):
        definition.parse_config({block: {}})


@pytest.mark.parametrize(("model", "fields", "message"), [
    (MarketingIntake, {"decision_delay_min": "P3D", "decision_delay_max": "P1D"}, "decision_delay_min"),
    (MarketingIntake, {"amount_min_minor": 9, "amount_max_minor": 1}, "amount_min_minor"),
    (SalesIntake, {"tenure_min": "P9D", "tenure_max": "P1D"}, "tenure_min"),
    (SubscriptionIntake, {"uses_min": 5, "uses_max": 1}, "uses_min"),
])
def test_an_intake_refuses_an_inverted_window(model, fields, message):
    with pytest.raises(ValidationError, match=message):
        model.model_validate({"source_job_id": "j", **fields})


@pytest.mark.parametrize(("definition", "config", "message"), [
    (sales_definition, {"marketing_intake": {"source_job_id": "j"}, "subscriptions": {"owner": "billing"}}, "subscriptions"),
    (sales_definition, {"marketing_intake": {"source_job_id": "j"}, "forecast": {}}, "forecast"),
    (subscription_definition, {"sales_intake": {"source_job_id": "j"}, "auto_progress_plan_change": False}, "auto_progress"),
    (product_definition, {"subscription_intake": {"source_job_id": "j"}, "auto_progress": False}, "auto_progress"),
])
def test_an_intake_refuses_a_combination_that_would_do_nothing(definition, config, message):
    with pytest.raises(ValidationError, match=message):
        definition.parse_config(config)


def test_the_draws_are_keyed_by_the_upstream_fact_only():
    intake = MarketingIntake(source_job_id="j", win_probability=0.5, amount_min_minor=5, amount_max_minor=5)
    drawn = [plan(intake, lead_id=f"lead-{n}", seed=3) for n in range(40)]
    assert drawn == [plan(intake, lead_id=f"lead-{n}", seed=3) for n in range(40)]
    assert {d["amount_minor"] for d in drawn} == {5}
    assert {d["won"] for d in drawn} == {True, False}
    assert all((d["loss_reason"] is None) == d["won"] for d in drawn)
    assert tenure(SalesIntake(source_job_id="j", churn_probability=0.0), opportunity_id="o", seed=1) is None
    window = SalesIntake(source_job_id="j", churn_probability=1.0, tenure_min="P1D", tenure_max="P2D")
    assert timedelta(days=1) <= tenure(window, opportunity_id="o", seed=1) <= timedelta(days=2)
    days = usage_plan(SubscriptionIntake(source_job_id="j", usage_days=30, uses_min=2, uses_max=3), subscription_id="s", seed=9)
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
            return {"subscription_id": "s", "churned_at": T0.isoformat()}

    config = SimpleNamespace(subscription_intake=SubscriptionIntake(source_job_id="j"), random_seed=1,
                             tick_step=timedelta(hours=1))
    intake = subscription_intake._Intake(_Engine(), config)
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
                                 "revoked_at": _at(18) if states.get("entitlement") == "revoked" else None,
                                 "updated_at": _at(30)}],
        "product_entitled_use": [{"entity_id": "U", "state": "recorded", "entitlement_id": "E",
                                  "subscription_id": "S", "uses": 4, "used_at": _at(24), "updated_at": _at(30)}],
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


LEADS = ("marketing_funnel.lead_accepted", 1)


def _publish(store, lead: str, *, owner: str, at: datetime):
    from sose.composition.boundary import BoundaryService
    from sose.composition.model import BoundaryMessage
    from sose.examples.boundary_handoff import SOURCE_OWNER, owner_occurrence

    return BoundaryService(store).publish(BoundaryMessage.create(
        contract_name=LEADS[0], contract_version=1, source_domain="marketing_funnel", source_identity=lead,
        destination_domain="sales_pipeline", occurrence_key=owner_occurrence(owner, "accept"), correlation_id="c",
        causation_id=None, produced_at=at, payload={SOURCE_OWNER: owner, "marketing_lead_id": lead}))


def _consume(store, consumed: list, *, source_owner=None) -> int:
    from sose.examples.boundary_handoff import consume_due

    engine = SimpleNamespace(owner_id="sales", context=SimpleNamespace(clock=SimpleNamespace(now=T0)))

    def handler(message, uow):
        consumed.append(message.payload()["marketing_lead_id"])
        return "effect"

    return consume_due(store, engine, domain="sales_pipeline", source_domain="marketing_funnel",
                       handlers={LEADS: handler}, duration=timedelta(hours=1), source_owner=source_owner)


def test_a_delivery_another_owner_holds_stops_the_pass_so_nothing_overtakes_it():
    from sose.composition.boundary import BoundaryService

    store, consumed = MemoryPersistence(), []
    first = _publish(store, "L1", owner="marketing", at=T0 - timedelta(hours=2))
    _publish(store, "L2", owner="marketing", at=T0 - timedelta(hours=1))
    assert BoundaryService(store).claim_delivery(
        delivery_id=first.delivery_id, owner_id="other", now=T0, lease_duration=timedelta(days=1),
        destination_domain="sales_pipeline", accepted_contracts=frozenset({LEADS})) is not None
    assert _consume(store, consumed) == 0
    assert consumed == []


def test_an_intake_reads_only_the_messages_of_its_own_producer():
    store, consumed = MemoryPersistence(), []
    _publish(store, "L", owner="org_a.marketing", at=T0)
    _publish(store, "L", owner="org_b.marketing", at=T0)  # same lead id, another organization: another message
    assert _consume(store, consumed, source_owner="org_b.marketing") == 1
    assert _consume(store, consumed, source_owner="org_b.marketing") == 0
    assert _consume(store, consumed, source_owner="org_a.marketing") == 1
    assert consumed == ["L", "L"]
