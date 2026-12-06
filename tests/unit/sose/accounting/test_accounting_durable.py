"""Durable posting entries on SOSE persistence and their replay (#739 PR 2, ADR-0017)."""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime

import pytest

from sose.accounting import (
    REFERENCE_CHART,
    AccountingContractError,
    DurablePostingLedger,
    PostingConflict,
    PostingLedger,
    PostingRecord,
    RecordOutcome,
    SourceEffect,
    ValueStatus,
    post,
    reconcile,
)
from sose.accounting.durable import check_same_content
from sose.domain.entity import Entity
from sose.persistence.duckdb import DuckDBPersistence
from sose.persistence.jsonl_journal import JSONLJournalPersistence
from sose.persistence.memory import MemoryPersistence
from sose.persistence.sqlite import SQLitePersistence
from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

T0 = datetime(2026, 9, 3, tzinfo=UTC)


def effect(domain, entity_type, entity_id, event, amount, **overrides) -> SourceEffect:
    fields = {
        "owner_id": "org-1",
        "component_id": domain,
        "domain": domain,
        "entity_type": entity_type,
        "entity_id": entity_id,
        "event": event,
        "source_event_id": f"{entity_id}:{event}",
        "occurred_at": T0,
        "period": "2026-09",
        "currency": "USD",
        "amount_minor": amount,
    }
    return SourceEffect(**{**fields, **overrides})


def multi_domain_effects() -> list[SourceEffect]:
    return [
        effect("order_to_cash", "sales_order", "order-1", "invoice", 25_000),
        effect("order_to_cash", "receivable", "receivable-1", "collect", 25_000),
        effect("order_to_cash", "sales_order", "order-2", "invoice", 10_050, period="2026-10"),
        effect("credit_loans", "loan", "loan-1", "disburse", 120_000),
        effect("credit_loans", "loan_payment", "payment-1", "post", 11_000),
        effect("order_to_cash", "sales_order", "order-3", "invoice", 700,
               value_status=ValueStatus.ASSUMED),
    ]


def entries(effects=None):
    return [post(e, REFERENCE_CHART) for e in (effects or multi_domain_effects())]


def in_memory(effects=None) -> PostingLedger:
    ledger = PostingLedger(REFERENCE_CHART)
    ledger.record_all(entries(effects))
    return ledger


def test_identical_duplicate_is_a_no_op_and_conflict_is_rejected() -> None:
    store = MemoryPersistence()
    ledger = DurablePostingLedger(store, REFERENCE_CHART)
    first = entries()[0]
    assert ledger.chart is REFERENCE_CHART
    assert ledger.record(first) is RecordOutcome.APPLIED
    assert ledger.record(first) is RecordOutcome.DUPLICATE
    changed = post(multi_domain_effects()[0].model_copy(update={"amount_minor": 1}),
                   REFERENCE_CHART)
    assert changed.entry_id == first.entry_id
    with pytest.raises(PostingConflict):
        ledger.record(changed)
    assert store.posting_entries() == (PostingRecord.of(first),)
    assert ledger.get(first.entry_id) == first
    assert ledger.get("missing") is None


def test_later_chart_minor_is_a_duplicate_keeping_the_first_version() -> None:
    store = MemoryPersistence()
    ledger = DurablePostingLedger(store, REFERENCE_CHART)
    first = entries()[0]
    ledger.record(first)
    minor = REFERENCE_CHART.model_copy(update={"version": "1.1"})
    again = post(multi_domain_effects()[0], minor)
    assert again.chart_version == "1.1"
    assert ledger.record(again) is RecordOutcome.DUPLICATE
    assert ledger.get(first.entry_id).chart_version == REFERENCE_CHART.version


def test_record_all_counts_and_stops_at_the_first_conflict_keeping_earlier() -> None:
    store = MemoryPersistence()
    ledger = DurablePostingLedger(store, REFERENCE_CHART)
    batch = entries()
    assert ledger.record_all(batch + batch[:2]) == {
        RecordOutcome.APPLIED: len(batch), RecordOutcome.DUPLICATE: 2,
    }
    fresh = effect("order_to_cash", "sales_order", "order-9", "invoice", 5)
    conflicting = post(multi_domain_effects()[1].model_copy(update={"amount_minor": 3}),
                       REFERENCE_CHART)
    late = effect("order_to_cash", "sales_order", "order-10", "invoice", 6)
    with pytest.raises(PostingConflict):
        ledger.record_all([post(fresh, REFERENCE_CHART), conflicting,
                           post(late, REFERENCE_CHART)])
    stored = {record.entry_id for record in store.posting_entries()}
    assert post(fresh, REFERENCE_CHART).entry_id in stored
    assert post(late, REFERENCE_CHART).entry_id not in stored


def test_entries_outside_the_chart_projection_are_refused() -> None:
    ledger = DurablePostingLedger(MemoryPersistence(), REFERENCE_CHART)
    other = REFERENCE_CHART.model_copy(update={"chart_id": "other.chart"})
    with pytest.raises(AccountingContractError, match="ledger uses"):
        ledger.record(post(multi_domain_effects()[0], other))


def test_record_in_commits_and_rolls_back_with_the_callers_unit_of_work() -> None:
    store = MemoryPersistence()
    ledger = DurablePostingLedger(store, REFERENCE_CHART)
    first, second = entries()[:2]
    with pytest.raises(RuntimeError, match="domain write failed"):
        with store.transaction() as uow:
            uow.save_entity(Entity(id="order-1", entity_type="sales_order", state="invoiced"))
            assert ledger.record_in(uow, first) is RecordOutcome.APPLIED
            raise RuntimeError("domain write failed")
    assert store.posting_entries() == ()
    assert store.entity("sales_order", "order-1") is None
    with store.transaction() as uow:
        ledger.record_in(uow, first)
        ledger.record_in(uow, second)
        assert ledger.record_in(uow, first) is RecordOutcome.DUPLICATE
    assert len(store.posting_entries()) == 2


def test_unit_of_work_rejects_conflicts_and_foreign_values() -> None:
    store = MemoryPersistence()
    first = PostingRecord.of(entries()[0])
    with store.transaction() as uow:
        uow.save_posting_entry(first)
        uow.save_posting_entry(first)
        assert uow.get_posting_entry(first.entry_id) == first
        assert uow.posting_entries() == (first,)
    with pytest.raises(PostingConflict), store.transaction() as uow:
        uow.save_posting_entry(dataclasses.replace(first, content_hash="sha256:other"))
    with pytest.raises(TypeError, match="PostingRecord"), store.transaction() as uow:
        uow.save_posting_entry(entries()[0])
    assert store.posting_entry(first.entry_id) == first


def test_records_compare_only_the_same_identity() -> None:
    a, b = (PostingRecord.of(entry) for entry in entries()[:2])
    with pytest.raises(ValueError, match="different identities"):
        check_same_content(a, b)


def test_a_record_that_disagrees_with_its_entry_is_refused() -> None:
    record = PostingRecord.of(entries()[0])
    assert record.entry() == entries()[0]
    for change in ({"content_hash": "sha256:x"}, {"chart_major": 2}, {"entry_id": "other"}):
        with pytest.raises(AccountingContractError, match="does not match"):
            dataclasses.replace(record, **change).entry()


def test_replay_gives_the_same_balances_trial_balance_and_reconciliation() -> None:
    store = MemoryPersistence()
    ledger = DurablePostingLedger(store, REFERENCE_CHART)
    ledger.record_all(reversed(entries()))
    replayed = ledger.replay()
    expected = in_memory()
    assert replayed.entries() == expected.entries() == ledger.entries()
    assert replayed.balances() == expected.balances()
    assert replayed.trial_balance() == expected.trial_balance()
    assert reconcile(multi_domain_effects(), replayed) == reconcile(
        multi_domain_effects(), expected
    )
    assert reconcile(multi_domain_effects(), replayed).ok


def test_replay_keeps_only_this_chart_major() -> None:
    store = MemoryPersistence()
    other = REFERENCE_CHART.model_copy(update={"chart_id": "other.chart"})
    major = REFERENCE_CHART.model_copy(update={"version": "2.0"})
    DurablePostingLedger(store, REFERENCE_CHART).record_all(entries())
    DurablePostingLedger(store, other).record(post(multi_domain_effects()[0], other))
    DurablePostingLedger(store, major).record(post(multi_domain_effects()[0], major))
    assert len(store.posting_entries()) == len(entries()) + 2
    assert DurablePostingLedger(store, REFERENCE_CHART).replay().entries() == (
        in_memory().entries()
    )
    assert len(DurablePostingLedger(store, other).entries()) == 1


@pytest.mark.parametrize(
    "factory",
    [
        lambda path: SQLiteIncrementalPersistence(path / "inc.sqlite3"),
        lambda path: SQLitePersistence(path / "snapshot.sqlite3"),
        lambda path: DuckDBPersistence(path / "store.duckdb"),
        lambda path: JSONLJournalPersistence(path / "journal.jsonl"),
    ],
    ids=["sqlite-incremental", "sqlite-snapshot", "duckdb", "jsonl-journal"],
)
def test_file_backed_adapters_replay_identically_after_restart(tmp_path, factory) -> None:
    first = factory(tmp_path)
    DurablePostingLedger(first, REFERENCE_CHART).record_all(entries())
    close = getattr(first, "close", None)
    if close is not None:
        close()
    reopened = factory(tmp_path)
    ledger = DurablePostingLedger(reopened, REFERENCE_CHART)
    replayed = ledger.replay()
    assert replayed.balances() == in_memory().balances()
    assert replayed.trial_balance() == in_memory().trial_balance()
    target = entries()[0]
    assert reopened.posting_entry(target.entry_id) == PostingRecord.of(target)
    assert ledger.record(target) is RecordOutcome.DUPLICATE
    changed = post(multi_domain_effects()[0].model_copy(update={"amount_minor": 2}),
                   REFERENCE_CHART)
    with pytest.raises(PostingConflict):
        ledger.record(changed)
    assert ledger.get(target.entry_id) == target
