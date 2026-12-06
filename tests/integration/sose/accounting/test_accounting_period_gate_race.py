"""Two PostgreSQL writers: a posting and a Record to Report close of its period (#869).

PostgreSQL runs SOSE transactions at READ COMMITTED, and a unit of work reads a
snapshot taken when it begins. Without a lock, a posting whose gate saw the period
``open`` can commit after a concurrent close has committed, so it lands in a period
R2R already closed. Each test drives one interleaving deterministically on two
connections to one namespace: the posting writer and the R2R closer.

- The close commits after the posting's unit of work began but before its gate
  check: the gate must see ``closed`` and refuse.
- The gate check passes first: the close must wait until the posting commits, so
  the posting precedes the close.
"""

from __future__ import annotations

import os
import threading
import time
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from sose.accounting import (
    REFERENCE_CHART,
    DurablePostingLedger,
    PeriodNotPostable,
    R2RPeriodGate,
    RecordOutcome,
    SourceEffect,
    post,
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

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
pytestmark = pytest.mark.skipif(not DSN, reason="SOSE_TEST_POSTGRES_DSN required")
T0 = datetime(2026, 9, 3, tzinfo=UTC)
WAIT_SECONDS = 30.0


def invoice(entity_id: str):
    return post(
        SourceEffect(
            owner_id="org-1", component_id="order_to_cash", domain="order_to_cash",
            entity_type="sales_order", entity_id=entity_id, event="invoice",
            source_event_id=f"{entity_id}:invoice", occurred_at=T0, period="2026-09",
            currency="USD", amount_minor=25_000,
        ),
        REFERENCE_CHART,
    )


class Closer:
    """R2R on its own connection, prepared so that only the period close is left."""

    def __init__(self, store) -> None:
        self.store = store
        self.entities = seed_reference(store, owner_id="r2r")
        _, self.engine = build_runtime(store, owner_id="r2r")
        self.backend = SimPyBackend(origin=ORIGIN)
        self.engine.rebuild_backend(self.backend)
        entities = self.entities
        assert submit_and_post_journal(store, self.engine, self.backend, entities=entities)
        assert reconcile_item(
            store, self.engine, self.backend, entities=entities, outcome="match"
        )
        due_at = schedule_close(
            store, self.engine, self.backend,
            task_id=entities.close_task_id, period_id=entities.period_id,
        )
        self.backend.run_until(due_at)
        assert self.period_state() == "open"

    def period_state(self) -> str:
        return self.store.entity("accounting_period", self.entities.period_id).state

    def close(self) -> bool:
        return reconcile_close(self.store, self.engine, self.backend, entities=self.entities)


@pytest.fixture
def stores():
    from sose.persistence.postgres import PostgresPersistence

    namespace = f"race_{uuid4().hex[:12]}"
    opened = [PostgresPersistence(DSN, namespace=namespace) for _ in range(2)]
    yield opened
    for store in opened:
        store.close()


def _ledger(store, closer: Closer) -> DurablePostingLedger:
    gate = R2RPeriodGate({"2026-09": closer.entities.period_id})
    return DurablePostingLedger(store, REFERENCE_CHART, period_gate=gate)


def test_a_close_committed_after_the_snapshot_is_seen_by_the_gate(stores) -> None:
    poster, closing = stores
    closer = Closer(closing)
    ledger = _ledger(poster, closer)
    entry = invoice("order-1")

    with pytest.raises(PeriodNotPostable, match="closed"), poster.transaction() as uow:
        # The snapshot of this unit of work still has the period open.
        assert uow.get_entity("accounting_period", closer.entities.period_id).state == "open"
        assert closer.close()
        ledger.record_in(uow, entry)

    assert closer.period_state() == "closed"
    assert poster.posting_entries() == ()


def _waiting_on_a_lock(observer, pid: int) -> bool:
    row = observer._connection.execute(
        "SELECT wait_event_type FROM pg_stat_activity WHERE pid = %s", (pid,)
    ).fetchone()
    return row is not None and row[0] == "Lock"


def test_a_close_waits_for_a_posting_that_passed_the_gate(stores) -> None:
    poster, closing = stores
    closer = Closer(closing)
    ledger = _ledger(poster, closer)
    entry = invoice("order-1")
    closer_pid = closing._connection.info.backend_pid
    outcome: list[object] = []

    from sose.persistence.postgres import PostgresPersistence

    observer = PostgresPersistence(DSN, namespace=poster.namespace)
    thread = threading.Thread(target=lambda: outcome.append(closer.close()))
    try:
        with poster.transaction() as uow:
            assert ledger.record_in(uow, entry) is RecordOutcome.APPLIED
            thread.start()
            deadline = time.monotonic() + WAIT_SECONDS
            while thread.is_alive() and not _waiting_on_a_lock(observer, closer_pid):
                assert time.monotonic() < deadline, "the close neither finished nor waited"
                time.sleep(0.01)
            # The close must not commit while a posting that saw the period open is
            # still uncommitted: it waits for this unit of work instead.
            assert thread.is_alive(), "the close committed under an uncommitted posting"
            assert outcome == []
        thread.join(WAIT_SECONDS)
        assert not thread.is_alive()
    finally:
        thread.join(WAIT_SECONDS)
        observer.close()

    assert outcome == [True]
    assert closer.period_state() == "closed"
    assert [record.entry_id for record in poster.posting_entries()] == [entry.entry_id]


def test_the_locked_read_keeps_this_unit_of_work_own_period_change(stores) -> None:
    poster, closing = stores
    closer = Closer(closing)
    ledger = _ledger(poster, closer)
    with pytest.raises(PeriodNotPostable, match="closed"), poster.transaction() as uow:
        period = uow.get_entity("accounting_period", closer.entities.period_id)
        period.state = "closed"
        uow.save_entity(period)
        ledger.record_in(uow, invoice("order-1"))
    assert closer.period_state() == "open"
    with poster.transaction() as uow:
        assert uow.get_entity_for_share("accounting_period", "absent") is None
