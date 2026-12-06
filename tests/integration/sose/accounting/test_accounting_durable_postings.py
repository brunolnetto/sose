"""Durable postings across restarts and concurrent writers, and R2R's period gate (#739 PR 2).

Runs on SQLite incremental and PostgreSQL. A restarted adapter replays the stored
entries to the same balances and trial balance; an identical duplicate is a no-op
and a changed one is rejected, also when two writers race on one identity.
"""

from __future__ import annotations

import os
import threading
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from sose.accounting import (
    REFERENCE_CHART,
    DurablePostingLedger,
    PeriodNotPostable,
    PostingConflict,
    PostingLedger,
    PostingRecord,
    R2RPeriodGate,
    RecordOutcome,
    SourceEffect,
    ValueStatus,
    post,
    reconcile,
)
from sose.backends.simpy import SimPyBackend
from sose.examples.record_to_report.simulation import (
    ORIGIN,
    build_runtime,
    reconcile_close,
    reconcile_item,
    schedule_close,
    seed_reference,
    submit_and_post_journal,
)
from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
NEEDS_POSTGRES = pytest.mark.skipif(not DSN, reason="SOSE_TEST_POSTGRES_DSN required")
T0 = datetime(2026, 9, 3, tzinfo=UTC)


def effect(domain, entity_type, entity_id, event, amount, **overrides) -> SourceEffect:
    fields = {
        "owner_id": "org-1", "component_id": domain, "domain": domain,
        "entity_type": entity_type, "entity_id": entity_id, "event": event,
        "source_event_id": f"{entity_id}:{event}", "occurred_at": T0,
        "period": "2026-09", "currency": "USD", "amount_minor": amount,
    }
    return SourceEffect(**{**fields, **overrides})


EFFECTS = [
    effect("order_to_cash", "sales_order", "order-1", "invoice", 25_000),
    effect("order_to_cash", "receivable", "receivable-1", "collect", 25_000),
    effect("order_to_cash", "sales_order", "order-2", "invoice", 10_050, period="2026-10"),
    effect("credit_loans", "loan", "loan-1", "disburse", 120_000, owner_id="org-2"),
    effect("credit_loans", "loan_payment", "payment-1", "post", 11_000, owner_id="org-2"),
    effect("order_to_cash", "sales_order", "order-3", "invoice", 700,
           value_status=ValueStatus.ASSUMED),
]
ENTRIES = [post(e, REFERENCE_CHART) for e in EFFECTS]


def changed(index: int, amount: int):
    return post(EFFECTS[index].model_copy(update={"amount_minor": amount}), REFERENCE_CHART)


def expected_ledger() -> PostingLedger:
    ledger = PostingLedger(REFERENCE_CHART)
    ledger.record_all(ENTRIES)
    return ledger


@pytest.fixture(params=[
    "sqlite-incremental",
    pytest.param("postgres", marks=NEEDS_POSTGRES),
])
def opener(request, tmp_path):
    """Opens a new adapter instance (a new connection) on one shared store."""
    opened = []
    if request.param == "postgres":
        from sose.persistence.postgres import PostgresPersistence

        namespace = f"acct_{uuid4().hex[:12]}"

        def open_store():
            opened.append(PostgresPersistence(DSN, namespace=namespace))
            return opened[-1]
    else:
        path = tmp_path / "postings.sqlite3"

        def open_store():
            opened.append(SQLiteIncrementalPersistence(path))
            return opened[-1]

    yield open_store
    for store in opened:
        store.close()


def test_replay_after_restart_gives_identical_balances(opener) -> None:
    writer = opener()
    DurablePostingLedger(writer, REFERENCE_CHART).record_all(reversed(ENTRIES))
    writer.close()

    replayed = DurablePostingLedger(opener(), REFERENCE_CHART).replay()
    expected = expected_ledger()
    assert replayed.entries() == expected.entries()
    assert replayed.balances() == expected.balances()
    assert replayed.trial_balance() == expected.trial_balance()
    assert reconcile(EFFECTS, replayed) == reconcile(EFFECTS, expected)
    assert reconcile(EFFECTS, replayed).ok


def test_idempotency_and_conflicts_hold_across_restarts(opener) -> None:
    first = opener()
    DurablePostingLedger(first, REFERENCE_CHART).record_all(ENTRIES)
    count = first.persisted_record_count()
    first.close()

    restarted = opener()
    ledger = DurablePostingLedger(restarted, REFERENCE_CHART)
    assert ledger.record_all(ENTRIES) == {
        RecordOutcome.APPLIED: 0, RecordOutcome.DUPLICATE: len(ENTRIES),
    }
    with pytest.raises(PostingConflict):
        ledger.record(changed(0, 1))
    assert restarted.persisted_record_count() == count
    restarted.close()

    assert DurablePostingLedger(opener(), REFERENCE_CHART).get(ENTRIES[0].entry_id) == ENTRIES[0]


def _race(stores, entries):
    """Record one entry per store from concurrent threads; return outcomes or errors."""
    barrier = threading.Barrier(len(stores))
    results: list[object] = [None] * len(stores)

    def run(index: int) -> None:
        ledger = DurablePostingLedger(stores[index], REFERENCE_CHART)
        barrier.wait()
        try:
            results[index] = ledger.record(entries[index])
        except Exception as error:  # the assertions below name the expected type
            results[index] = error

    threads = [threading.Thread(target=run, args=(i,)) for i in range(len(stores))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return results


def test_concurrent_writers_of_one_identity_keep_exactly_one_content(opener) -> None:
    stores = [opener(), opener()]
    contenders = [changed(0, 100), changed(0, 200)]
    results = _race(stores, contenders)

    assert sorted(type(result).__name__ for result in results) == [
        "PostingConflict", "RecordOutcome",
    ]
    winner = contenders[results.index(RecordOutcome.APPLIED)]
    assert DurablePostingLedger(opener(), REFERENCE_CHART).entries() == (winner,)


@NEEDS_POSTGRES
@pytest.mark.parametrize("same_content", [False, True])
def test_postgres_writers_past_their_snapshot_check_meet_at_the_primary_key(
    same_content: bool,
) -> None:
    """Both writers see no entry in their snapshot; the insert decides (ADR-0017 section 6)."""
    from sose.persistence.postgres import PostgresPersistence

    namespace = f"acct_{uuid4().hex[:12]}"
    stores = [PostgresPersistence(DSN, namespace=namespace) for _ in range(2)]
    contenders = [changed(0, 100), changed(0, 100 if same_content else 200)]
    barrier = threading.Barrier(2)
    errors: list[BaseException | None] = [None, None]

    def run(index: int) -> None:
        ledger = DurablePostingLedger(stores[index], REFERENCE_CHART)
        try:
            with stores[index].transaction() as uow:
                assert ledger.record_in(uow, contenders[index]) is RecordOutcome.APPLIED
                barrier.wait()
        except PostingConflict as error:
            errors[index] = error

    threads = [threading.Thread(target=run, args=(i,)) for i in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    try:
        stored = DurablePostingLedger(stores[0], REFERENCE_CHART).entries()
        assert len(stored) == 1
        if same_content:
            assert errors == [None, None]
            assert stored == (contenders[0],)
        else:
            assert sum(error is not None for error in errors) == 1
            assert stored == (contenders[errors.index(None)],)
        assert stores[1].posting_entries() == (PostingRecord.of(stored[0]),)
    finally:
        for store in stores:
            store.close()


def _close_r2r_period(store, entities) -> None:
    _, engine = build_runtime(store, owner_id="r2r")
    backend = SimPyBackend(origin=ORIGIN)
    engine.rebuild_backend(backend)
    assert submit_and_post_journal(store, engine, backend, entities=entities)
    assert reconcile_item(store, engine, backend, entities=entities, outcome="match")
    due_at = schedule_close(
        store, engine, backend,
        task_id=entities.close_task_id, period_id=entities.period_id,
    )
    backend.run_until(due_at)
    assert reconcile_close(store, engine, backend, entities=entities)


def test_r2r_period_close_stops_new_postings_durably(opener) -> None:
    store = opener()
    entities = seed_reference(store, owner_id="r2r")
    gate = R2RPeriodGate({"2026-09": entities.period_id})
    ledger = DurablePostingLedger(store, REFERENCE_CHART, period_gate=gate)
    september = [entry for entry in ENTRIES if entry.source.period == "2026-09"]
    first, late = september[0], september[1]
    assert ledger.record(first) is RecordOutcome.APPLIED

    _close_r2r_period(store, entities)
    assert store.entity("accounting_period", entities.period_id).state == "closed"
    with pytest.raises(PeriodNotPostable, match="closed"):
        ledger.record(late)
    store.close()

    restarted = DurablePostingLedger(opener(), REFERENCE_CHART, period_gate=gate)
    with pytest.raises(PeriodNotPostable, match="closed"):
        restarted.record(late)
    assert restarted.record(first) is RecordOutcome.DUPLICATE
    assert restarted.replay().entries() == (first,)
    assert restarted.replay().trial_balance() == _single(first).trial_balance()


def _single(entry) -> PostingLedger:
    ledger = PostingLedger(REFERENCE_CHART)
    ledger.record(entry)
    return ledger


@NEEDS_POSTGRES
def test_postgres_refuses_to_delete_a_posting_entry() -> None:
    from sose.persistence.postgres import PostgresPersistence

    store = PostgresPersistence(DSN, namespace=f"acct_{uuid4().hex[:12]}")
    try:
        DurablePostingLedger(store, REFERENCE_CHART).record(ENTRIES[0])
        with pytest.raises(ValueError, match="append-only"), store.transaction() as uow:
            # The unit of work has no delete for postings; forge one at the record level.
            uow._working.posting_entries.pop(ENTRIES[0].entry_id)
            uow._mark_dirty("posting_entries", ENTRIES[0].entry_id)
        assert store.posting_entry(ENTRIES[0].entry_id) == PostingRecord.of(ENTRIES[0])
    finally:
        store.close()
