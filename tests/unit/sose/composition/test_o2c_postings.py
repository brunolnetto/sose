"""O2C source adapters: the period comes from the composition's R2R binding (#869)."""

from __future__ import annotations

from dataclasses import replace

import pytest

from sose.accounting import (
    REFERENCE_CHART,
    AccountingContractError,
    DurablePostingLedger,
    PeriodNotPostable,
    RecordOutcome,
    reconcile,
)
from sose.backends.simpy import SimPyBackend
from sose.composition.o2c_postings import (
    O2CPostingPersistence,
    bound_period,
    is_o2c_source_event,
    o2c_source,
    o2c_source_effects,
    record_o2c_postings,
    settlement_journal_period,
)
from sose.domain.entity import Entity
from sose.examples.order_to_cash.simulation import (
    ORIGIN,
    build_runtime,
    collect_receivable,
    reconcile_credit,
    reconcile_fulfillment,
    schedule_due,
    seed_reference,
    ship_invoice_and_ensure_receivable,
)
from sose.examples.record_to_report.entities import AccountingPeriod
from sose.persistence.memory import MemoryPersistence

OWNER = "o2c-postings"


def _period(store, *, period_id="r2r-period", label="2026-09", state="open") -> str:
    with store.transaction() as uow:
        uow.save_entity(AccountingPeriod(
            id=period_id, state=state, attributes={"period": label},
        ))
    return period_id


def _run_o2c(store, *, collect: bool = True):
    entities = seed_reference(store, owner_id=OWNER)
    _, engine = build_runtime(store, owner_id=OWNER)
    backend = SimPyBackend(origin=ORIGIN)
    engine.rebuild_backend(backend)
    assert reconcile_credit(store, engine, entities=entities)
    assert reconcile_fulfillment(store, engine, backend, entities=entities)
    ship_invoice_and_ensure_receivable(store, engine, entities=entities)
    if collect:
        backend.run_until(schedule_due(store, engine, backend, entities=entities))
        assert collect_receivable(store, engine, entities=entities)
    return entities


def _wrapped(store, period_id):
    return O2CPostingPersistence(
        store, chart=REFERENCE_CHART, period_source=bound_period(period_id)
    )


def test_invoice_and_collection_post_in_the_bound_r2r_period() -> None:
    store = MemoryPersistence()
    period_id = _period(store, label="2026-11")
    _run_o2c(_wrapped(store, period_id))

    entries = DurablePostingLedger(store, REFERENCE_CHART).entries()
    assert sorted((e.source.entity_type, e.source.event) for e in entries) == [
        ("receivable", "collect"), ("sales_order", "invoice"),
    ]
    # The label of the bound R2R period, never one derived from the logical time.
    assert {entry.source.period for entry in entries} == {"2026-11"}
    assert {entry.source.amount_minor for entry in entries} == {25_000}
    assert {entry.source.owner_id for entry in entries} == {OWNER}
    effects = o2c_source_effects(
        store, chart=REFERENCE_CHART, period_source=bound_period(period_id)
    )
    assert reconcile(effects, DurablePostingLedger(store, REFERENCE_CHART).replay()).ok


def test_postings_change_no_domain_record() -> None:
    plain, posted = MemoryPersistence(), MemoryPersistence()
    _period(plain)
    _run_o2c(plain)
    _run_o2c(_wrapped(posted, _period(posted)))
    assert posted.events() == plain.events()
    assert posted.entities() == plain.entities()
    assert plain.posting_entries() == ()
    assert len(posted.posting_entries()) == 2


@pytest.mark.parametrize("state", ["close_ready", "closed"])
def test_a_period_r2r_holds_closed_rolls_the_transition_back(state: str) -> None:
    store = MemoryPersistence()
    wrapped = _wrapped(store, _period(store, state=state))
    with pytest.raises(PeriodNotPostable, match=state):
        _run_o2c(wrapped, collect=False)
    order = next(e for e in store.entities() if e.entity_type == "sales_order")
    assert order.state == "shipped"
    assert not any(
        event.payload.get("trigger") == "invoice" for event in store.events()
    )
    assert store.posting_entries() == ()


def test_a_missing_r2r_period_refuses_the_transition() -> None:
    store = MemoryPersistence()
    with pytest.raises(PeriodNotPostable, match="does not exist"):
        _run_o2c(_wrapped(store, "absent"), collect=False)
    assert store.posting_entries() == ()


def _invoice_event(store):
    return next(event for event in store.events() if is_o2c_source_event(event))


def test_unavailable_amount_is_not_posted_and_unknown_currency_is_refused() -> None:
    store = MemoryPersistence()
    period_id = _period(store)
    entities = _run_o2c(store, collect=False)
    event = _invoice_event(store)
    order = store.entity("sales_order", entities.order_id)
    with store.transaction() as uow:
        uow.save_entity(replace(order, attributes={"currency": "USD"}))
        source = o2c_source(
            uow, event, chart=REFERENCE_CHART, period_source=bound_period(period_id)
        )
        assert source is not None and source.effect.amount_minor is None
        assert record_o2c_postings(
            uow, [event], persistence=store, chart=REFERENCE_CHART,
            period_source=bound_period(period_id),
        ) == ()
        uow.save_entity(replace(order, attributes={"amount": 250.0, "currency": "EUR"}))
        with pytest.raises(AccountingContractError, match="'EUR' is not in chart"):
            o2c_source(uow, event, chart=REFERENCE_CHART, period_source=bound_period(period_id))


def test_other_events_are_not_sources_and_a_vanished_entity_is_refused() -> None:
    store = MemoryPersistence()
    period_id = _period(store)
    _run_o2c(store, collect=False)
    event = _invoice_event(store)
    source = bound_period(period_id)
    assert not is_o2c_source_event(replace(event, name="entity.attributes_updated"))
    assert not is_o2c_source_event(replace(event, payload={"trigger": "ship"}))
    with store.transaction() as uow:
        assert o2c_source(
            uow, replace(event, payload={"trigger": "ship"}),
            chart=REFERENCE_CHART, period_source=source,
        ) is None
        with pytest.raises(AccountingContractError, match="does not exist"):
            o2c_source(
                uow, replace(event, entity_id="gone"),
                chart=REFERENCE_CHART, period_source=source,
            )


def test_recording_twice_is_a_duplicate() -> None:
    store = MemoryPersistence()
    period_id = _period(store)
    _run_o2c(store, collect=False)
    event = _invoice_event(store)
    arguments = {
        "persistence": store, "chart": REFERENCE_CHART,
        "period_source": bound_period(period_id),
    }
    with store.transaction() as uow:
        assert record_o2c_postings(uow, [event], **arguments) == (RecordOutcome.APPLIED,)
    with store.transaction() as uow:
        assert record_o2c_postings(uow, [event], **arguments) == (RecordOutcome.DUPLICATE,)


@pytest.mark.parametrize("period_id", ["", " ", None])
def test_a_period_binding_needs_an_id(period_id) -> None:
    with pytest.raises(AccountingContractError, match="period id"):
        bound_period(period_id)


def test_the_wrapper_delegates_everything_else() -> None:
    store = MemoryPersistence()
    wrapped = _wrapped(store, "p")
    assert wrapped.wrapped is store
    assert wrapped.posting_entries == store.posting_entries


class _Uow:
    def __init__(self, *, binding=None, journal=None) -> None:
        self._binding, self._journal = binding, journal

    def get_customer_settlement_binding(self, kind, entity_id):
        assert kind == "order"
        return self._binding

    def get_entity(self, entity_type, entity_id):
        assert entity_type == "journal_entry"
        return self._journal


class _Binding:
    journal_id = "journal-1"


class _Journal:
    def __init__(self, attributes) -> None:
        self.attributes = attributes


def test_settlement_journal_period_follows_binding_journal_and_period() -> None:
    uow = _Uow(binding=_Binding(), journal=_Journal({"period_id": "period-9"}))
    sales_order = Entity(id="order-1", entity_type="sales_order", state="invoiced")
    receivable = Entity(
        id="receivable-1", entity_type="receivable", attributes={"order_id": "order-1"}
    )
    assert settlement_journal_period(uow, sales_order) == "period-9"
    assert settlement_journal_period(uow, receivable) == "period-9"


@pytest.mark.parametrize(
    ("uow", "message"),
    [
        (_Uow(), "no settlement binding"),
        (_Uow(binding=_Binding()), "names no accounting period"),
        (_Uow(binding=_Binding(), journal=_Journal({})), "names no accounting period"),
    ],
)
def test_settlement_journal_period_never_invents_a_period(uow, message) -> None:
    # A receivable without an order id is unbound even if the store has a binding.
    attributes = {} if message == "no settlement binding" else {"order_id": "order-1"}
    receivable = Entity(id="receivable-1", entity_type="receivable", attributes=attributes)
    with pytest.raises(PeriodNotPostable, match=message):
        settlement_journal_period(uow, receivable)
