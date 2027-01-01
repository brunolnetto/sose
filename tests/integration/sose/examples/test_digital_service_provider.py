"""#1079: a digital service provider runs end to end, linked only by boundary messages."""
from __future__ import annotations

from collections import Counter

import pytest

from sose.composition.model import DeliveryStatus
from sose.examples.digital_service import check_digital_references, trace_leads
from sose.examples.marketing_funnel.lead_handoff import publish_accepted_leads
from sose.examples.product_usage import subscription_intake
from sose.examples.product_usage.subscription_intake import ENTITLED_USE, ENTITLEMENT
from sose.examples.sales_pipeline.marketing_intake import INBOUND_OPPORTUNITY
from sose.examples.subscription_saas.sales_intake import INBOUND_SUBSCRIPTION
from sose.persistence.memory import MemoryPersistence
from tests.support.digital_service import (
    SHORT,
    SHORT_TRIGGERS,
    export_rows,
    initialize,
    organization,
    run,
)
from tests.support.storefront import data, of_type

CONTRACTS = ("marketing_funnel.lead_accepted", "sales_pipeline.contract_won",
             "subscription_saas.subscription_activated", "subscription_saas.subscription_churned")


@pytest.fixture(scope="module")
def reference(tmp_path_factory):
    store = MemoryPersistence()
    current = run(store)
    rows, last_tick = export_rows(current, tmp_path_factory.mktemp("digital"))
    return store, current, rows, last_tick


def test_the_export_resolves_and_traces_a_lead_to_a_used_active_subscription(reference):
    _, _, rows, last_tick = reference
    report = check_digital_references(rows, last_tick=last_tick)
    assert report["dangling"] == 0 and report["checked"] > 50
    traces = trace_leads(rows)
    used = [trace for trace in traces.values()
            if trace["subscription"][1] == "active" and trace["entitlement"][1] == "active" and trace["uses"]]
    assert used, traces


def test_a_lost_opportunity_is_the_failure_path_and_hands_nothing_on(reference):
    _, _, rows, _ = reference
    lost = [trace for trace in trace_leads(rows).values() if trace["opportunity"][1] == "closed_lost"]
    assert lost and all(trace["subscription"] == (None, None) for trace in lost)
    reasons = {row["loss_reason"] for row in rows[INBOUND_OPPORTUNITY] if row["state"] == "closed_lost"}
    assert reasons and None not in reasons


def test_a_churn_revokes_the_entitlement_and_withdraws_the_use_not_yet_recorded(reference):
    store, _, rows, _ = reference
    revoked = [row for row in rows[ENTITLEMENT] if row["state"] == "revoked"]
    assert revoked and all(row["revocation_message_id"] for row in revoked)
    churned = {row["entity_id"] for row in rows[INBOUND_SUBSCRIPTION] if row["state"] == "churned"}
    assert {row["subscription_id"] for row in revoked} == churned
    withdrawn = [use for use in of_type(store, ENTITLED_USE)
                 if use.attributes["entitlement_id"] in {row["entity_id"] for row in revoked}
                 and use.state == "pending"]
    assert withdrawn, "the churn came before the last planned use"
    pending_work = {store.command(work.command_id).entity_id for work in store.scheduled_work()}
    assert not pending_work & {use.id for use in withdrawn}


def test_every_message_is_published_once_and_consumed_once(reference):
    store, current, _, _ = reference
    snapshot = store.boundary_protocol_snapshot()
    with store.transaction() as uow:
        messages = Counter(message.contract_name for message in uow.boundary_messages())
        deliveries = list(uow.boundary_deliveries())
    assert set(messages) == set(CONTRACTS)
    assert len(deliveries) == sum(messages.values())
    assert all(delivery.status is DeliveryStatus.CONSUMED for delivery in deliveries)
    until = current.marketing.state().logical_time
    assert publish_accepted_leads(store, owner_id=current.marketing.job_id, until=until) == ()
    assert store.boundary_protocol_snapshot() == snapshot


def test_a_consumer_may_not_set_its_own_tick_grid():
    with pytest.raises(ValueError, match="sales_config takes the marketing funnel's tick grid"):
        organization(MemoryPersistence()).initialize(sales_config={"tick_step": "P1D"})


def test_a_restarted_sqlite_run_equals_a_continuous_run(tmp_path):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    continuous = MemoryPersistence()
    run(continuous, profile=SHORT, triggers=SHORT_TRIGGERS)
    path = tmp_path / "digital_service.sqlite"

    def reopen(store):
        store.close()
        return SQLiteIncrementalPersistence(path)

    durable = run(SQLiteIncrementalPersistence(path), profile=SHORT, triggers=SHORT_TRIGGERS,
                  restart_with=reopen, restart_every=3).persistence
    try:
        assert [e.state for e in of_type(durable, ENTITLEMENT)] == ["revoked"]
        assert data(durable) == data(continuous)
        assert durable.boundary_protocol_snapshot() == continuous.boundary_protocol_snapshot()
    finally:
        durable.close()


def _churn_tick(store) -> int:
    """The trigger whose product tick consumed the churn (the revoke runs at the next one)."""
    return next(event.tick for event in store.events()
                if event.entity_type == ENTITLEMENT and event.payload.get("trigger") == "revoke") - 1


def _arm(monkeypatch, where: str) -> None:
    """Crash the next churn consumption: inside its transaction, or after it committed."""
    original = subscription_intake._Intake.revoke
    original_reconcile = subscription_intake.reconcile_intake

    def crashing(self, message, uow):
        effect = original(self, message, uow)
        if where == "inside":
            raise RuntimeError("crash inside the consumption")
        return effect

    def crash_after(*args):
        original_reconcile(*args)
        raise RuntimeError("crash after the consumption committed")

    monkeypatch.setattr(subscription_intake._Intake, "revoke", crashing)
    if where == "after":
        monkeypatch.setattr("sose.examples.product_usage.definition.reconcile_intake", crash_after)


def _crash_run(monkeypatch, crash_at: int | None, where: str):
    store = MemoryPersistence()
    current = initialize(organization(store), SHORT)
    for index in range(SHORT_TRIGGERS):
        if index != crash_at:
            current.run_trigger(f"t{index}")
            continue
        _arm(monkeypatch, where)
        with pytest.raises(RuntimeError, match="crash"):
            current.run_trigger(f"t{index}")
        monkeypatch.undo()
        current.product.run_trigger(trigger_id=f"t{index}:product", recover=True)
    return store


@pytest.mark.parametrize("where", ["inside", "after"])
def test_a_crash_at_the_churn_consumption_leaves_the_history_of_an_uncrashed_run(monkeypatch, where):
    clean = _crash_run(monkeypatch, None, where)
    crashed = _crash_run(monkeypatch, _churn_tick(clean), where)
    assert [e.state for e in of_type(clean, ENTITLEMENT)] == ["revoked"]
    assert data(crashed) == data(clean)
    assert crashed.boundary_protocol_snapshot() == clean.boundary_protocol_snapshot()
