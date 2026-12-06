"""Read cache states, reopen recovery and history growth of file adapters (#719).

Every adapter here is opened on the same file by two instances: a reader and an
independent writer, as two processes would. The workloads are identical for all
adapters, so the numbers are comparable; what differs is what each adapter does
to stay fresh (``SQLiteIncrementalPersistence`` checks a revision and
``SQLitePersistence`` checks ``PRAGMA data_version`` before reloading (#842),
DuckDB reloads, the JSONL journal replays its history).

- ``test_persistence_read_cache_state`` times one point read by the reader in
  three states. ``warm``: nothing was committed since its previous read.
  ``invalidated``: the writer committed one update to another entity just before,
  outside the timing. ``reopen``: a new instance is opened on the file and does
  its first read, which is the recovery cost of a restarted process; the previous
  instance is closed outside the timing.
- ``test_persistence_history_growth`` keeps the live state fixed and grows the
  number of committed transactions behind it, then times a reopen, a point read
  or one more single-entity commit. The journal grows with history; the SQLite
  and DuckDB stores keep one row per record. Seeding is excluded from timing.

``extra_info`` carries the adapter and the cardinalities; pytest-benchmark adds
the commit SHA, the Python runtime and the machine to the JSON report.
"""
from __future__ import annotations

import os
from datetime import UTC, datetime
from itertools import count
from pathlib import Path

import pytest

from sose.domain.entity import Entity
from sose.persistence.duckdb import DuckDBPersistence
from sose.persistence.jsonl_journal import JSONLJournalPersistence
from sose.persistence.sqlite import SQLitePersistence
from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

QUICK = os.getenv("SOSE_BENCHMARK_MODE", "full") == "quick"
SIZES = [100, 1_000] if QUICK else [100, 1_000, 10_000]
HISTORY = [10, 100] if QUICK else [10, 100, 1_000]
LIVE_ENTITIES = 100
ROUNDS = 3 if QUICK else 7
NOW = datetime(2026, 12, 6, 12, tzinfo=UTC)

FILE_ADAPTERS = (
    pytest.param(SQLitePersistence, ".sqlite3", id="sqlite-snapshot"),
    pytest.param(SQLiteIncrementalPersistence, ".sqlite3", id="sqlite-incremental"),
    pytest.param(JSONLJournalPersistence, ".jsonl", id="jsonl-journal"),
    pytest.param(DuckDBPersistence, ".duckdb", id="duckdb"),
)


def _close(persistence) -> None:
    close = getattr(persistence, "close", None)
    if callable(close):
        close()


def _storage_bytes(path: Path) -> int:
    companions = (path, Path(f"{path}-wal"), Path(f"{path}-shm"), Path(f"{path}.wal"))
    return sum(item.stat().st_size for item in companions if item.exists())


def _entity_id(index: int) -> str:
    return f"entity-{index:06d}"


def _seed(persistence, size: int) -> None:
    with persistence.transaction() as uow:
        for index in range(size):
            uow.save_entity(Entity(
                id=_entity_id(index), entity_type="benchmark", state="ready",
                attributes={"ordinal": index, "updates": 0},
                created_at=NOW, updated_at=NOW, version=1,
            ))


def _update(persistence, entity_id: str, updates: int) -> None:
    with persistence.transaction() as uow:
        entity = uow.get_entity("benchmark", entity_id)
        assert entity is not None
        entity.attributes["updates"] = updates
        entity.version += 1
        uow.save_entity(entity)


class _ReadCacheCase:
    """A reader and an independent writer on one file, plus the reopen history."""

    def __init__(self, factory, path: Path, size: int) -> None:
        self.factory, self.path, self.size = factory, path, size
        self.target = _entity_id(size // 2)
        self.writer_target = _entity_id(0)
        self.external_commits = 0
        self.timed_reads = 0
        self.opened: list[object] = []
        self.writer = self._open()
        _seed(self.writer, size)
        self.reader = self._open()
        assert self.reader.entity("benchmark", self.target) is not None

    def _open(self):
        persistence = self.factory(self.path)
        self.opened.append(persistence)
        return persistence

    def read(self, reader=None):
        self.timed_reads += 1
        return (reader or self.reader).entity("benchmark", self.target)

    def setup_warm(self):
        return (), {}

    def setup_invalidated(self):
        self.external_commits += 1
        _update(self.writer, self.writer_target, self.external_commits)
        return (), {}

    def setup_reopen(self):
        _close(self.reader)
        return (), {}

    def reopen_and_read(self):
        self.reader = self._open()
        return self.read()

    def close(self) -> None:
        for persistence in self.opened:
            _close(persistence)


CACHE_STATES = ("warm", "invalidated", "reopen")


@pytest.mark.parametrize("factory,suffix", FILE_ADAPTERS)
@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("cache_state", CACHE_STATES)
def test_persistence_read_cache_state(benchmark, tmp_path, factory, suffix, size, cache_state):
    """One point read when nothing changed, after an external commit, or after reopen."""
    case = _ReadCacheCase(factory, tmp_path / f"cache{suffix}", size)
    target = case.reopen_and_read if cache_state == "reopen" else case.read
    try:
        result = benchmark.pedantic(target, setup=getattr(case, f"setup_{cache_state}"),
                                    rounds=ROUNDS, iterations=1)
        assert result is not None and result.id == case.target
        assert case.timed_reads >= 1
        if cache_state == "invalidated":
            assert case.external_commits == case.timed_reads
        writer_view = case.reader.entity("benchmark", case.writer_target)
        assert writer_view is not None
        assert writer_view.attributes["updates"] == case.external_commits
        benchmark.extra_info.update(
            adapter=factory.__name__,
            cache_state=cache_state,
            entity_count=size,
            external_commits=case.external_commits,
            instances_opened=len(case.opened),
            storage_bytes=_storage_bytes(case.path),
        )
    finally:
        case.close()


HISTORY_OPERATIONS = ("reopen", "point-read", "append-commit")


@pytest.mark.parametrize("factory,suffix", FILE_ADAPTERS)
@pytest.mark.parametrize("history", HISTORY)
@pytest.mark.parametrize("operation", HISTORY_OPERATIONS)
def test_persistence_history_growth(benchmark, tmp_path, factory, suffix, history, operation):
    """Fixed live state behind a growing number of committed transactions."""
    path = tmp_path / f"history{suffix}"
    opened = [factory(path)]
    store = opened[0]
    target = _entity_id(LIVE_ENTITIES // 2)
    commits = count(history + 1)
    try:
        _seed(store, LIVE_ENTITIES)
        for updates in range(1, history + 1):
            _update(store, _entity_id(updates % LIVE_ENTITIES), updates)
        storage_before = _storage_bytes(path)

        def reopen():
            opened.append(factory(path))
            return opened[-1].entity("benchmark", target)

        def append_commit():
            updates = next(commits)
            _update(store, target, updates)
            return updates

        timed = {
            "reopen": reopen,
            "point-read": lambda: store.entity("benchmark", target),
            "append-commit": append_commit,
        }[operation]
        result = benchmark.pedantic(timed, rounds=ROUNDS, iterations=1)

        appended = next(commits) - history - 1
        assert len(store.entities()) == LIVE_ENTITIES
        if operation == "append-commit":
            assert appended >= 1
            assert store.entity("benchmark", target).attributes["updates"] == result
        else:
            assert appended == 0
            assert result is not None and result.id == target
        if isinstance(store, JSONLJournalPersistence):
            assert store.journal_transaction_count() == 1 + history + appended
        benchmark.extra_info.update(
            adapter=factory.__name__,
            operation=operation,
            live_entities=LIVE_ENTITIES,
            committed_transactions=1 + history,
            storage_bytes_before=storage_before,
            storage_bytes_per_transaction=storage_before / (1 + history),
        )
    finally:
        for persistence in opened:
            _close(persistence)
