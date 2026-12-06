"""Write batching and point/collection reads outside a read snapshot (#719).

Complements ``test_persistence_transactions.py`` (dirty-set scaling inside one
transaction) and ``test_persistence_snapshots.py`` (reads inside an explicit
``read_snapshot()``):

- Batching writes the same ``batch`` entities into a fresh, empty store either in
  one transaction or in one transaction per entity. Opening the store is round
  setup and is not timed; the timed region is the writes and their commits.
- Point and collection reads go through the adapter's public read API, outside a
  read snapshot, on a store seeded once outside the timing. Each read refreshes
  what the adapter considers committed (a journal replay, a revision check or a
  database load) and returns detached copies. The copy semantics are asserted and
  the allocation peak of one untimed read is recorded with ``tracemalloc``.

``extra_info`` carries the adapter and the cardinalities; pytest-benchmark adds
the commit SHA, the Python runtime and the machine to the JSON report.
"""
from __future__ import annotations

import os
import tracemalloc
from datetime import UTC, datetime
from itertools import count
from pathlib import Path

import pytest

from sose.domain.entity import Entity
from sose.persistence.duckdb import DuckDBPersistence
from sose.persistence.jsonl_journal import JSONLJournalPersistence
from sose.persistence.memory import MemoryPersistence
from sose.persistence.sqlite import SQLitePersistence
from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

QUICK = os.getenv("SOSE_BENCHMARK_MODE", "full") == "quick"
BATCH_SIZES = [10, 100] if QUICK else [10, 100, 1_000]
READ_SIZES = [100, 1_000] if QUICK else [100, 1_000, 10_000]
ROUNDS = 3 if QUICK else 7
NOW = datetime(2026, 12, 6, 12, tzinfo=UTC)

ADAPTERS = (
    pytest.param(MemoryPersistence, None, id="memory"),
    pytest.param(SQLitePersistence, ".sqlite3", id="sqlite-snapshot"),
    pytest.param(SQLiteIncrementalPersistence, ".sqlite3", id="sqlite-incremental"),
    pytest.param(JSONLJournalPersistence, ".jsonl", id="jsonl-journal"),
    pytest.param(DuckDBPersistence, ".duckdb", id="duckdb"),
)


def _adapter_name(factory) -> str:
    return factory.__name__


def _open(factory, path: Path | None):
    return factory() if path is None else factory(path)


def _close(persistence) -> None:
    close = getattr(persistence, "close", None)
    if callable(close):
        close()


def _storage_bytes(path: Path | None) -> int:
    if path is None:
        return 0
    companions = (path, Path(f"{path}-wal"), Path(f"{path}-shm"), Path(f"{path}.wal"))
    return sum(item.stat().st_size for item in companions if item.exists())


def _entity(index: int) -> Entity:
    return Entity(
        id=f"entity-{index:06d}",
        entity_type="benchmark",
        state="ready",
        attributes={"ordinal": index, "tags": ["a", "b"], "metadata": {"source": "bench"}},
        created_at=NOW,
        updated_at=NOW,
        version=1,
    )


def _write_in_one_transaction(persistence, batch: int) -> None:
    with persistence.transaction() as uow:
        for index in range(batch):
            uow.save_entity(_entity(index))


def _write_one_transaction_each(persistence, batch: int) -> None:
    for index in range(batch):
        with persistence.transaction() as uow:
            uow.save_entity(_entity(index))


WRITERS = {
    "one-transaction": (_write_in_one_transaction, lambda batch: 1),
    "transaction-per-entity": (_write_one_transaction_each, lambda batch: batch),
}


@pytest.mark.parametrize("factory,suffix", ADAPTERS)
@pytest.mark.parametrize("batch", BATCH_SIZES)
@pytest.mark.parametrize("mode", list(WRITERS))
def test_persistence_write_batching(benchmark, tmp_path, factory, suffix, batch, mode):
    """Write ``batch`` entities into an empty store, batched or one commit each."""
    write, transactions = WRITERS[mode]
    rounds = count()
    opened: list[tuple[object, Path | None]] = []

    def fresh_store():
        round_index = next(rounds)
        path = None if suffix is None else tmp_path / f"round-{round_index}{suffix}"
        persistence = _open(factory, path)
        opened.append((persistence, path))
        return (persistence,), {}

    try:
        benchmark.pedantic(lambda persistence: write(persistence, batch),
                           setup=fresh_store, rounds=ROUNDS, iterations=1)
        assert opened, "the benchmark ran no round"
        for persistence, _ in opened:
            stored = persistence.entities()
            assert [entity.id for entity in stored] == [_entity(i).id for i in range(batch)]
            if isinstance(persistence, JSONLJournalPersistence):
                assert persistence.journal_transaction_count() == transactions(batch)
        benchmark.extra_info.update(
            adapter=_adapter_name(factory),
            mode=mode,
            entities_written=batch,
            transactions=transactions(batch),
            measured_rounds=len(opened),
            storage_bytes=_storage_bytes(opened[-1][1]),
        )
    finally:
        for persistence, _ in opened:
            _close(persistence)


def _seed(persistence, size: int) -> None:
    with persistence.transaction() as uow:
        for index in range(size):
            uow.save_entity(_entity(index))


def _point_read(persistence, size: int):
    return persistence.entity("benchmark", f"entity-{size // 2:06d}")


def _collection_read(persistence, size: int):
    return persistence.entities()


READERS = {"point": _point_read, "collection": _collection_read}


def _allocation_peak(read, persistence, size: int) -> int:
    tracemalloc.start()
    try:
        read(persistence, size)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return peak


def _assert_detached_copies(persistence, read, size: int) -> None:
    """Reads return copies: mutating one result never reaches the store."""
    first = read(persistence, size)
    second = read(persistence, size)
    sample, again = (first, second) if read is _point_read else (first[0], second[0])
    assert sample == again
    assert sample is not again
    sample.attributes["ordinal"] = -1
    fresh = read(persistence, size)
    fresh_sample = fresh if read is _point_read else fresh[0]
    assert fresh_sample.attributes["ordinal"] != -1


@pytest.mark.parametrize("factory,suffix", ADAPTERS)
@pytest.mark.parametrize("size", READ_SIZES)
@pytest.mark.parametrize("operation", list(READERS))
def test_persistence_public_read(benchmark, tmp_path, factory, suffix, size, operation):
    """One point or collection read through the adapter, outside a read snapshot."""
    path = None if suffix is None else tmp_path / f"reads{suffix}"
    persistence = _open(factory, path)
    read = READERS[operation]
    calls = count()
    try:
        _seed(persistence, size)

        def timed_read():
            next(calls)
            return read(persistence, size)

        result = benchmark.pedantic(timed_read, rounds=ROUNDS, iterations=1)
        assert next(calls) >= 1
        if operation == "point":
            assert result is not None and result.id == f"entity-{size // 2:06d}"
        else:
            assert len(result) == size
        _assert_detached_copies(persistence, read, size)
        benchmark.extra_info.update(
            adapter=_adapter_name(factory),
            operation=operation,
            entity_count=size,
            entities_returned=1 if operation == "point" else size,
            allocation_peak_bytes=_allocation_peak(read, persistence, size),
            storage_bytes=_storage_bytes(path),
        )
    finally:
        _close(persistence)
