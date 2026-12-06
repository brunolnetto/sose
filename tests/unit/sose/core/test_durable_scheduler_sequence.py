"""#842 finding 1: ``DurableScheduler`` assigns sequences without copying the backlog.

The sequence of new work stays ``max(this owner's pending sequence) + 1`` from the
writing UoW's snapshot. It is not a persisted counter: that would add a durable
collection and change the canonical bytes (#702). These tests pin the value on
every adapter (staged writes, other owners, drained backlogs, reopened stores) and
guard that ``schedule()``/``schedule_in()`` no longer enumerate the pending work.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from sose.core.durable import DurableScheduler
from sose.core.events import Command
from sose.core.runtime import ScheduledWork
from sose.persistence.duckdb import DuckDBPersistence
from sose.persistence.jsonl_journal import JSONLJournalPersistence
from sose.persistence.memory import MemoryPersistence
from sose.persistence.sqlite import SQLitePersistence
from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

ORIGIN = datetime(2026, 1, 1, tzinfo=UTC)
OWNER = "organization-a"
FOREIGN = "organization-b"
DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")


def _postgres_factory():
    from sose.persistence.postgres import PostgresPersistence

    namespace = f"seq842_{uuid4().hex[:12]}"
    return lambda path: PostgresPersistence(DSN, namespace=namespace)


ADAPTERS = [
    pytest.param(lambda: (lambda path: MemoryPersistence()), False, id="memory"),
    pytest.param(lambda: SQLitePersistence, True, id="sqlite-snapshot"),
    pytest.param(lambda: SQLiteIncrementalPersistence, True, id="sqlite-incremental"),
    pytest.param(lambda: DuckDBPersistence, True, id="duckdb"),
    pytest.param(lambda: JSONLJournalPersistence, True, id="jsonl-journal"),
    pytest.param(
        _postgres_factory, True, id="postgres",
        marks=pytest.mark.skipif(not DSN, reason="SOSE_TEST_POSTGRES_DSN required"),
    ),
]


def _command(command_id: str, *, owner: str = OWNER) -> Command:
    return Command(
        command_id, "advance", "demo", command_id, ORIGIN + timedelta(hours=1), owner_id=owner,
    )


def _scan(store, owner: str) -> int:
    """The pre-#842 definition: a full read of the pending work."""
    return max((work.sequence for work in store.scheduled_work() if work.owner_id == owner),
               default=0)


def _close(store) -> None:
    close = getattr(store, "close", None)
    if callable(close):
        close()


@pytest.mark.parametrize(("factory", "reopens"), ADAPTERS)
def test_sequences_match_the_full_scan_across_owners_drains_and_restarts(
    factory, reopens, tmp_path,
):
    open_store = factory()
    path = tmp_path / "store.db"
    store = open_store(path)
    try:
        own = DurableScheduler(store, owner_id=OWNER)
        foreign = DurableScheduler(store, owner_id=FOREIGN)
        # A foreign owner far ahead must not leak into this owner's sequence.
        for index in range(5):
            foreign.schedule(_command(f"foreign-{index}", owner=FOREIGN))
        first = [own.schedule(_command(f"own-{index}")) for index in range(3)]
        assert [work.sequence for work in first] == [1, 2, 3]
        with store.transaction(owner_id=OWNER) as uow:
            assert uow.max_scheduled_sequence(owner_id=OWNER) == 3 == _scan(store, OWNER)
            assert uow.max_scheduled_sequence(owner_id=FOREIGN) == 5 == _scan(store, FOREIGN)
            assert uow.max_scheduled_sequence(owner_id="nobody") == 0

        # Cancelling the head reuses its sequence, exactly as max(pending) + 1 did.
        assert own.cancel(first[-1].work_id)
        assert own.schedule(_command("own-after-cancel")).sequence == 3

        if reopens:
            _close(store)
            store = open_store(path)
            own = DurableScheduler(store, owner_id=OWNER)
        assert own.schedule(_command("own-after-restart")).sequence == _scan(store, OWNER) == 4

        # A drained backlog restarts at 1: the canonical sequence semantics.
        for item in own.pending():
            assert own.cancel(item.work.work_id)
        assert own.schedule(_command("own-after-drain")).sequence == 1
        assert _scan(store, FOREIGN) == 5
    finally:
        _close(store)


def test_staged_writes_count_inside_the_same_unit_of_work():
    store = MemoryPersistence()
    scheduler = DurableScheduler(store, owner_id=OWNER)
    with store.transaction(owner_id=OWNER) as uow:
        staged = scheduler.schedule_in(uow, (_command("a"), _command("b")))
        assert uow.max_scheduled_sequence(owner_id=OWNER) == 2
        uow.delete_scheduled_work(staged[1].work_id)
        uow.delete_command("b")
        assert uow.max_scheduled_sequence(owner_id=OWNER) == 1
        assert [work.sequence for work in scheduler.schedule_in(uow, (_command("c"),))] == [2]
    assert [work.sequence for work in store.scheduled_work()] == [1, 2]


def test_schedule_and_schedule_in_do_not_enumerate_the_backlog(monkeypatch):
    """The regression guard of finding 1: no deep copy of every pending item."""
    from sose.persistence import memory_uow_core

    store = MemoryPersistence()
    scheduler = DurableScheduler(store, owner_id=OWNER)
    scheduler.schedule(_command("seed"))

    def refuse(self):
        raise AssertionError("schedule() enumerated the whole pending backlog")

    monkeypatch.setattr(memory_uow_core.CoreRecordsUnitOfWorkMixin, "scheduled_work", refuse)
    assert scheduler.schedule(_command("next")).sequence == 2
    with store.transaction(owner_id=OWNER) as uow:
        assert [work.sequence for work in scheduler.schedule_in(uow, (_command("last"),))] == [3]


def test_units_of_work_without_the_read_fall_back_to_the_scan():
    """Third-party units of work that predate ``max_scheduled_sequence`` still work."""

    class LegacyUnitOfWork:
        def __init__(self, works):
            self._works = works
            self.saved = []

        def scheduled_work(self):
            return tuple(self._works)

        def get_command(self, command_id):
            return None

        def save_command(self, command):
            self.saved.append(command)

        def save_scheduled_work(self, work):
            self.saved.append(work)

    def work(sequence: int, owner: str) -> ScheduledWork:
        return ScheduledWork(
            work_id=f"work-{owner}-{sequence}", due_at=ORIGIN, priority=100,
            sequence=sequence, command_id=f"command-{sequence}", owner_id=owner,
        )

    uow = LegacyUnitOfWork([work(4, OWNER), work(9, FOREIGN)])
    scheduler = DurableScheduler(MemoryPersistence(), owner_id=OWNER)
    scheduled = scheduler.schedule_in(uow, (_command("x"),))
    assert [item.sequence for item in scheduled] == [5]
    assert [item.sequence for item in DurableScheduler(
        MemoryPersistence(), owner_id="empty",
    ).schedule_in(LegacyUnitOfWork([]), (_command("y", owner="empty"),))] == [1]
