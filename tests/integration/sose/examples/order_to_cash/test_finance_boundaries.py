"""#1077: Order to Cash bills by card through Cards & Payments and is journaled by Record to Report."""
from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace

import pytest

from sose.accounting.reference import REFERENCE_CHART
from sose.composition.boundary import BoundaryService
from sose.composition.model import DeliveryStatus
from sose.examples.cards_payments import payment_intake
from sose.examples.cards_payments.payment_contract import (
    OUTCOME_CONTRACT_NAME,
    REQUEST_CONTRACT_NAME,
    RequestSource,
    publish_payment_outcomes,
    publish_payment_requests,
    request_message,
)
from sose.examples.order_to_cash import card_billing
from sose.examples.order_to_cash_finance import _sources, check_finance_references
from sose.examples.record_to_report import posting_intake
from sose.examples.record_to_report.postable_fact import (
    CONTRACT_NAME as POSTABLE,
)
from sose.examples.record_to_report.postable_fact import (
    PostableSource,
    postable_fact_message,
    publish_postable_facts,
)
from sose.persistence.memory import MemoryPersistence
from sose.sinks.canonical_export.producer import export_job
from tests.support.order_to_cash_finance import START, run
from tests.support.storefront import data, of_type


@pytest.fixture(scope="module")
def authorized():
    store = MemoryPersistence()
    return store, run(store)


def _messages(store, contract: str) -> list:
    with store.transaction() as uow:
        return [(d, uow.get_boundary_message(d.message_id)) for d in uow.boundary_deliveries()
                if d.contract_name == contract]


def _event(store, event_id: str):
    return next(e for e in store.events() if e.event_id == event_id)


def _transition(store, entity_id: str, trigger: str):
    return next(e for e in store.events() if e.name == "entity.state_transition" and e.entity_id == entity_id
                and e.payload["trigger"] == trigger)


def _at(text: str) -> datetime:
    return datetime.fromisoformat(text)


def test_the_invoice_and_the_collection_are_journaled_in_the_period_of_their_instant(authorized):
    store, _ = authorized
    (order,), (receivable,) = of_type(store, "sales_order"), of_type(store, "receivable")
    assert (order.state, receivable.state) == ("invoiced", "collected")
    periods = {p.attributes["period"]: p for p in of_type(store, "accounting_period")}
    assert sorted(periods) == ["2026-08", "2026-09"] and {p.state for p in periods.values()} == {"open"}
    journals = {j.attributes["source_event"]: j for j in of_type(store, "journal_entry")}
    assert sorted(journals) == ["collect", "invoice"]
    for event, entity, label in (("invoice", order, "2026-08"), ("collect", receivable, "2026-09")):
        journal = journals[event]
        assert journal.state == "posted" and journal.attributes["rejection_reason"] is None
        assert journal.attributes["period"] == label and journal.attributes["period_id"] == periods[label].id
        assert journal.attributes["source_entity_id"] == entity.id
        assert journal.attributes["amount_minor"] == 25000 and journal.attributes["currency"] == "USD"
        source = _transition(store, entity.id, event)
        assert journal.attributes["source_event_id"] == source.event_id
        assert _at(journal.attributes["occurred_at"]) == source.occurred_at
    entries = {record.entry_id: record.entry() for record in store.posting_entries()}
    assert sorted(entries) == sorted(j.attributes["posting_entry_id"] for j in journals.values())
    for journal in journals.values():
        entry = entries[journal.attributes["posting_entry_id"]]
        assert entry.rule_id == journal.attributes["rule_id"]
        assert (entry.source.period, entry.source.owner_id) == (journal.attributes["period"], "order_to_cash")


def test_the_due_receivable_is_paid_by_card_and_collected_on_the_authorization(authorized):
    store, _ = authorized
    (receivable,), (payment,) = of_type(store, "receivable"), of_type(store, "card_payment")
    assert payment.state == "authorized"
    assert payment.attributes["request_id"] == receivable.id
    assert payment.attributes["requester_domain"] == "order_to_cash"
    assert payment.attributes["amount_minor"] == 25000
    assert receivable.attributes["payment_id"] == payment.id
    assert receivable.attributes["payment_outcome"] == "authorized"


def test_causes_come_before_their_effects_across_the_three_domains(authorized):
    store, _ = authorized
    (receivable,), (payment,) = of_type(store, "receivable"), of_type(store, "card_payment")
    ((_, request),) = _messages(store, REQUEST_CONTRACT_NAME)
    ((_, outcome),) = _messages(store, OUTCOME_CONTRACT_NAME)
    due = _transition(store, receivable.id, "mark_due")
    decision = _transition(store, payment.id, "authorize")
    collect = _transition(store, receivable.id, "collect")
    assert request.causation_id == due.event_id and request.produced_at == due.occurred_at
    assert outcome.causation_id == decision.event_id
    assert due.occurred_at <= decision.occurred_at <= collect.occurred_at
    assert collect.occurred_at > outcome.produced_at  # consumed at the next Order to Cash tick
    for _, fact in _messages(store, POSTABLE):
        journal = store.entity("journal_entry", posting_intake.journal_id(fact.message_id))
        assert _event(store, fact.causation_id).occurred_at == fact.produced_at
        assert _at(journal.attributes["received_at"]) >= fact.produced_at
        (submit,) = [e for e in store.events() if e.entity_id == journal.id and e.payload.get("trigger") == "submit"]
        assert submit.occurred_at >= fact.produced_at


def test_every_message_is_delivered_once_and_publishing_again_changes_nothing(authorized):
    store, current = authorized
    for contract, count in ((REQUEST_CONTRACT_NAME, 1), (OUTCOME_CONTRACT_NAME, 1), (POSTABLE, 2)):
        deliveries = _messages(store, contract)
        assert len(deliveries) == count
        assert {d.status for d, _ in deliveries} == {DeliveryStatus.CONSUMED}
    request, postable = _sources(2)
    o2c_time = current.o2c.state().logical_time
    before = data(store)
    assert publish_payment_requests(store, request, owner_id="order_to_cash", until=o2c_time) == ()
    assert publish_payment_outcomes(store, owner_id="cards_payments",
                                    until=current.cards.state().logical_time) == ()
    for source in postable:
        assert publish_postable_facts(store, source, owner_id="order_to_cash", until=o2c_time) == ()
    assert data(store) == before


def test_a_declined_payment_leaves_the_receivable_overdue_and_only_the_invoice_journaled():
    store = MemoryPersistence()
    run(store, decline_probability=1.0)
    (receivable,), (payment,) = of_type(store, "receivable"), of_type(store, "card_payment")
    assert payment.state == "declined"
    assert receivable.state == "overdue" and receivable.attributes["payment_outcome"] == "declined"
    assert [j.attributes["source_event"] for j in of_type(store, "journal_entry")] == ["invoice"]
    assert not of_type(store, "collection_case")


def _foreign_fact(domain: str, entity_type: str, event: str, amount_minor):
    entity = SimpleNamespace(id=f"{entity_type}-{amount_minor}", entity_type=entity_type)
    transition = SimpleNamespace(event_id=f"event-{amount_minor}", correlation_id="c", owner_id="other",
                                 occurred_at=START, payload={"trigger": event})
    source = PostableSource(domain=domain, entity_type=entity_type, event=event,
                            amount=lambda _entity: (amount_minor, "USD"))
    return _external(postable_fact_message(entity, transition, source=source))


def _external(message):
    """The message of a producer outside this store: its cause is not a durable event here."""
    return replace(message, causation_id=None, causation_kind=None)


def test_the_journal_and_the_payments_take_any_producer_and_refuse_what_they_cannot_post():
    """A fact the chart does not map, or without an amount, is journaled and rejected; a request
    from another billing domain is decided and its outcome goes back to that domain."""
    store = MemoryPersistence()
    current = run(store, triggers=1)
    service = BoundaryService(store)
    for message in (_foreign_fact("subscription_saas", "subscription", "renew", 900),
                    _foreign_fact("order_to_cash", "sales_order", "invoice", None)):
        service.publish(message)
    invoice = SimpleNamespace(id="invoice-7", entity_type="invoice", attributes={})
    billed = SimpleNamespace(event_id="issue-7", correlation_id="c", owner_id="saas", payload={"trigger": "issue"},
                             occurred_at=START)
    service.publish(_external(request_message(invoice, billed, source=RequestSource(
        domain="subscription_saas", entity_type="invoice", event="issue", amount=lambda _e: (4990, "USD")))))
    current.run_trigger("t1")
    rejected = {j.attributes["source_entity_id"]: j for j in of_type(store, "journal_entry")
                if j.attributes["source_owner_id"] == "other"}
    assert {k: (j.state, j.attributes["rejection_reason"]) for k, j in rejected.items()} == {
        "subscription-900": ("rejected", "unmapped"), "sales_order-None": ("rejected", "unavailable")}
    assert all(j.attributes["posting_entry_id"] is None and j.attributes["period"] == "2026-08"
               for j in rejected.values())
    payment = store.entity("card_payment", payment_intake.payment_id("subscription_saas", "invoice-7"))
    assert payment.state == "authorized" and payment.attributes["requester_entity_type"] == "invoice"
    outcomes = [m for _, m in _messages(store, OUTCOME_CONTRACT_NAME) if m.destination_domain == "subscription_saas"]
    assert [json.loads(m.payload_json)["outcome"] for m in outcomes] == ["authorized"]


def _export(current, root) -> dict[str, list[dict]]:
    rows: dict[str, list[dict]] = {}
    for job in current.jobs:
        result = export_job(job, root / job.job_id, charts=(REFERENCE_CHART,))
        for entry in result.manifest.datasets:
            if entry.schema.kind in ("entity", "posting_entry"):
                name = entry.schema.entity_type or entry.schema.kind
                lines = (result.path / entry.path).read_text(encoding="utf-8").splitlines()
                rows.setdefault(name, []).extend(json.loads(line) for line in lines)
    return rows


def test_every_cross_domain_reference_of_the_export_resolves(authorized, tmp_path):
    _, current = authorized
    rows = _export(current, tmp_path)
    assert len(rows["journal_entry"]) == 2 and len(rows["posting_entry"]) == 4  # two lines per entry
    assert {row["owner_id"] for row in rows["posting_entry"]} == {"order_to_cash"}
    assert all(row["posting_entry_id"] and row["rejection_reason"] is None for row in rows["journal_entry"])
    assert check_finance_references(rows) == {}
    broken = {**rows, "card_payment": [{**row, "request_id": "nope"} for row in rows["card_payment"]]}
    assert check_finance_references(broken) == {"card_payment.request_id": [rows["card_payment"][0]["entity_id"]]}


def test_a_restarted_sqlite_run_equals_a_continuous_run(authorized, tmp_path):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    continuous, _ = authorized
    path = tmp_path / "order_to_cash_finance.sqlite"

    def reopen(store):
        store.close()
        return SQLiteIncrementalPersistence(path)

    durable = run(SQLiteIncrementalPersistence(path), restart_with=reopen).persistence
    try:
        assert len(of_type(durable, "journal_entry")) == 2
        assert data(durable) == data(continuous)
        assert durable.boundary_protocol_snapshot() == continuous.boundary_protocol_snapshot()
        assert durable.posting_entries() == continuous.posting_entries()
    finally:
        durable.close()


_CONSUMERS = {"payment": (payment_intake, "request_payment"), "outcome": (card_billing, "settle_payment"),
              "journal": (posting_intake, "journal_fact")}


@pytest.mark.parametrize("consumer", sorted(_CONSUMERS))
def test_a_crash_after_a_consumption_leaves_the_history_of_an_uncrashed_run(authorized, monkeypatch, consumer):
    """The transition that follows a consumption is durable work scheduled with it, so the
    recovered trigger fires it at the same instant as the uncrashed run."""
    clean, _ = authorized
    module, name = _CONSUMERS[consumer]
    original = getattr(module, name)
    crashed = []

    def interrupted(persistence, engine, *args):
        if not crashed:
            crashed.append(True)

            def crash(item):
                raise RuntimeError("crash after the consumption committed")
            engine.dispatch_scheduled = crash
        original(persistence, engine, *args)

    def on_trigger(current, trigger_id):
        try:
            current.run_trigger(trigger_id)
        except RuntimeError as error:
            assert "crash after the consumption" in str(error)
            monkeypatch.setattr(module, name, original)
            current.run_trigger(trigger_id, recover=True)

    monkeypatch.setattr(module, name, interrupted)
    store = MemoryPersistence()
    run(store, on_trigger=on_trigger)
    assert crashed
    assert data(store) == data(clean)
    assert store.posting_entries() == clean.posting_entries()


def test_the_intakes_refuse_fields_they_would_ignore():
    from sose.examples.cards_payments.definition import definition as cards
    from sose.examples.order_to_cash.definition import definition as o2c
    from sose.examples.record_to_report.definition import definition as r2r

    for definition, config, field in ((r2r, {"posting_intake": {}, "amount": 5.0}, "amount"),
                                      (cards, {"payment_intake": {}, "currency": "EUR"}, "currency"),
                                      (o2c, {"card_billing": {}, "auto_collect": False}, "auto_collect")):
        with pytest.raises(ValueError, match=f"ignores {field}"):
            definition.parse_config(config)
