"""Record to Report's period lifecycle gates new postings (#739 PR 2, ADR-0017 section 8)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from sose.accounting import (
    POSTABLE_PERIOD_STATES,
    REFERENCE_CHART,
    AccountingContractError,
    DurablePostingLedger,
    PeriodNotPostable,
    PeriodsMoved,
    R2RPeriodGate,
    RecordOutcome,
    SourceEffect,
    post,
    read_books,
)
from sose.examples.record_to_report.entities import AccountingPeriod
from sose.examples.record_to_report.foundation import seed_reference
from sose.examples.record_to_report.simulation import run_happy_path
from sose.persistence.memory import MemoryPersistence

T0 = datetime(2026, 9, 3, tzinfo=UTC)


def invoice(entity_id: str, amount: int = 1_000, period: str = "2026-09"):
    return post(
        SourceEffect(
            owner_id="org-1", component_id="o2c", domain="order_to_cash",
            entity_type="sales_order", entity_id=entity_id, event="invoice",
            source_event_id=f"{entity_id}:invoice", occurred_at=T0, period=period,
            currency="USD", amount_minor=amount,
        ),
        REFERENCE_CHART,
    )


def gated(store, period_id: str) -> DurablePostingLedger:
    gate = R2RPeriodGate({"2026-09": period_id})
    return DurablePostingLedger(store, REFERENCE_CHART, period_gate=gate)


def test_an_open_r2r_period_accepts_postings() -> None:
    store = MemoryPersistence()
    entities = seed_reference(store, owner_id="r2r")
    assert store.entity("accounting_period", entities.period_id).state == "open"
    assert gated(store, entities.period_id).record(invoice("o-1")) is RecordOutcome.APPLIED


def test_a_period_closed_by_r2r_refuses_new_postings_but_not_exact_replays() -> None:
    store, entities = run_happy_path(owner_id="r2r")
    assert store.entity("accounting_period", entities.period_id).state == "closed"
    with store.transaction() as uow:  # posted before the close, without a gate
        DurablePostingLedger(store, REFERENCE_CHART).record_in(uow, invoice("o-1"))
    ledger = gated(store, entities.period_id)
    with pytest.raises(PeriodNotPostable, match="closed"):
        ledger.record(invoice("o-2"))
    assert ledger.record(invoice("o-1")) is RecordOutcome.DUPLICATE
    assert [entry.source.entity_id for entry in ledger.entries()] == ["o-1"]


@pytest.mark.parametrize("state", ["open", "close_ready", "closed", "reopened"])
def test_only_open_and_reopened_periods_are_postable(state: str) -> None:
    store = MemoryPersistence()
    with store.transaction() as uow:
        uow.save_entity(AccountingPeriod(id="p", state=state, attributes={"period": "2026-09"}))
    ledger = gated(store, "p")
    if state in POSTABLE_PERIOD_STATES:
        assert ledger.record(invoice("o-1")) is RecordOutcome.APPLIED
    else:
        with pytest.raises(PeriodNotPostable, match=state):
            ledger.record(invoice("o-1"))
        assert store.posting_entries() == ()


def test_unbound_missing_or_mislabelled_periods_are_refused() -> None:
    store = MemoryPersistence()
    with store.transaction() as uow:
        uow.save_entity(AccountingPeriod(id="p", state="open", attributes={"period": "2026-08"}))
    with pytest.raises(PeriodNotPostable, match="no Record to Report period"):
        gated(store, "p").record(invoice("o-1", period="2026-10"))
    with pytest.raises(PeriodNotPostable, match="does not exist"):
        gated(store, "absent").record(invoice("o-1"))
    with pytest.raises(AccountingContractError, match="'2026-08', not 2026-09"):
        gated(store, "p").record(invoice("o-1"))
    assert store.posting_entries() == ()


@pytest.mark.parametrize(
    "periods", [{"2026-13": "p"}, {"bad": "p"}, {"2026-09": " "}, {"2026-09": None}]
)
def test_gate_bindings_are_validated(periods) -> None:
    with pytest.raises(AccountingContractError):
        R2RPeriodGate(periods)


def test_gate_keeps_its_bindings_sorted() -> None:
    gate = R2RPeriodGate({"2026-10": "b", "2026-09": "a"})
    assert list(gate.periods) == ["2026-09", "2026-10"]
    assert R2RPeriodGate().periods == {}


def test_read_books_reads_states_and_entries_as_one_view() -> None:
    store = MemoryPersistence()
    with store.transaction() as uow:
        uow.save_entity(AccountingPeriod(id="p", state="open", attributes={"period": "2026-09"}))
    ledger = gated(store, "p")
    ledger.record(invoice("o-1"))
    replayed, states = read_books(ledger, {"2026-09": "p", "2026-10": "absent"})
    assert states == {"2026-09": "open"}
    assert replayed.entries() == ledger.entries()
    assert ledger.persistence is store and ledger.period_gate.periods == {"2026-09": "p"}


class _MovingLedger:
    """A ledger whose replay races an R2R transition of the period every time."""

    def __init__(self, store) -> None:
        self.persistence = store
        self.replays = 0

    def replay(self):
        self.replays += 1
        period = self.persistence.entity("accounting_period", "p")
        with self.persistence.transaction() as uow:
            period.touch(T0)
            uow.save_entity(period)
        return DurablePostingLedger(self.persistence, REFERENCE_CHART).replay()


def test_read_books_rereads_a_period_that_moved_and_gives_up_after_its_attempts() -> None:
    store = MemoryPersistence()
    with store.transaction() as uow:
        uow.save_entity(AccountingPeriod(id="p", state="closed", attributes={"period": "2026-09"}))
    moving = _MovingLedger(store)
    with pytest.raises(PeriodsMoved, match="2 reads"):
        read_books(moving, {"2026-09": "p"}, attempts=2)
    assert moving.replays == 2
    with pytest.raises(ValueError, match="at least 1"):
        read_books(moving, {"2026-09": "p"}, attempts=0)


def test_a_unit_of_work_gate_sees_its_own_period_change() -> None:
    store = MemoryPersistence()
    with store.transaction() as uow:
        uow.save_entity(AccountingPeriod(id="p", state="open", attributes={"period": "2026-09"}))
    with pytest.raises(PeriodNotPostable, match="closed"), store.transaction() as uow:
        uow.save_entity(AccountingPeriod(id="p", state="closed", attributes={"period": "2026-09"}))
        gated(store, "p").record_in(uow, invoice("o-1"))
