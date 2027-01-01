"""#1077: the shared postable-fact and payment contracts refuse what they cannot carry."""
from __future__ import annotations

import json
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from sose.examples.cards_payments.payment_contract import RequestSource, request_message
from sose.examples.cards_payments.payment_intake import _Request
from sose.examples.order_to_cash.card_billing import _Outcome
from sose.examples.order_to_cash_finance import OrderToCashFinance
from sose.examples.record_to_report.postable_fact import PostableSource, postable_fact_message
from sose.examples.record_to_report.posting_intake import period_label
from sose.persistence.memory import MemoryPersistence

AT = datetime(2026, 9, 1, tzinfo=UTC)
ENTITY = SimpleNamespace(id="e-1", entity_type="invoice", attributes={})
TRANSITION = SimpleNamespace(event_id="ev-1", correlation_id="c", owner_id="o", occurred_at=AT,
                             payload={"trigger": "issue"})


def test_a_postable_source_names_a_known_value_status_and_a_positive_integer_amount():
    with pytest.raises(ValueError, match="value_status"):
        PostableSource(domain="d", entity_type="invoice", event="issue", amount=lambda e: (1, "USD"),
                       value_status="guessed")
    for amount in (0, 1.5):
        source = PostableSource(domain="d", entity_type="invoice", event="issue", amount=lambda e, a=amount: (a, "USD"))
        with pytest.raises(ValueError, match="positive integer or None"):
            postable_fact_message(ENTITY, TRANSITION, source=source)


def test_a_payment_request_needs_a_positive_integer_amount():
    source = RequestSource(domain="d", entity_type="invoice", event="issue", amount=lambda e: (None, "USD"))
    with pytest.raises(ValueError, match="positive amount_minor"):
        request_message(ENTITY, TRANSITION, source=source)
    message = SimpleNamespace(payload=lambda: {"request_id": "r", "amount_minor": 0})
    with pytest.raises(ValueError, match="no positive amount_minor"):
        _Request(engine=None, config=None)(message, uow=None)


def _outcome(**change):
    payload = {"request_id": "r-1", "outcome": "authorized", "requester_entity_type": "receivable", **change}
    return SimpleNamespace(message_id="m-1", payload=lambda: payload)


@pytest.mark.parametrize("change, stored, match", [
    ({}, None, "names no receivable"),
    ({"requester_entity_type": "invoice"}, SimpleNamespace(state="due"), "names no receivable"),
    ({"outcome": "pending"}, SimpleNamespace(state="due"), "neither authorized nor declined"),
    ({}, SimpleNamespace(state="collected"), "needs it due"),
])
def test_order_to_cash_refuses_an_outcome_it_cannot_apply(change, stored, match):
    uow = SimpleNamespace(get_entity=lambda entity_type, entity_id: stored)
    with pytest.raises(ValueError, match=match):
        _Outcome(engine=None)(_outcome(**change), uow)


def test_the_period_is_the_utc_month_of_the_instant():
    assert period_label(datetime.fromisoformat("2026-09-01T01:00:00+03:00")) == "2026-08"


def test_the_composition_refuses_a_currency_outside_the_chart():
    current = OrderToCashFinance(MemoryPersistence())
    with pytest.raises(ValueError, match="not in chart sose.reference"):
        current.initialize(o2c_config={"currency": "EUR"})
    current.initialize()
    assert json.loads(current.o2c.state().config_json)["card_billing"] == {}
