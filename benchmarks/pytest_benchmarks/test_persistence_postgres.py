"""PostgreSQL persistence workloads and writer concurrency (#719), opt-in.

PostgreSQL is a network service, so it is kept out of the local adapter
comparisons: these benchmarks only run when ``SOSE_BENCHMARK_POSTGRES_DSN`` names a
database in a controlled environment, and their numbers include the round trips
to that server. Every test works in its own namespace, created and seeded
outside the timing and dropped afterwards.

- The single-entity commit and the point and collection reads use the same
  entities and operations as ``test_persistence_and_lookup.py`` and
  ``test_persistence_batching_and_reads.py``, so they can be read next to the
  local adapters as long as the network cost is kept in mind.
- The concurrency case gives each of ``workers`` threads its own adapter
  instance (its own connection), opened outside the timing. The timed region is
  every worker committing ``COMMITS_PER_WORKER`` single-entity updates to its own
  entities at the same time. Disjoint dirty records must not overwrite each
  other, which is asserted after the run.
"""
from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from itertools import count
from uuid import uuid4

import pytest

DSN = os.getenv("SOSE_BENCHMARK_POSTGRES_DSN", "")
if not DSN:
    pytest.skip("opt-in: set SOSE_BENCHMARK_POSTGRES_DSN to a controlled PostgreSQL",
                allow_module_level=True)

import psycopg
from psycopg import sql

from sose.domain.entity import Entity
from sose.persistence.postgres import PostgresPersistence

QUICK = os.getenv("SOSE_BENCHMARK_MODE", "full") == "quick"
SIZES = [100, 1_000] if QUICK else [100, 1_000, 10_000]
WORKERS = [1, 2, 4] if QUICK else [1, 2, 4, 8]
COMMITS_PER_WORKER = 5 if QUICK else 20
ROUNDS = 3 if QUICK else 7
NOW = datetime(2026, 12, 6, 12, tzinfo=UTC)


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


class _Namespace:
    """One throwaway namespace with every adapter opened on it."""

    def __init__(self) -> None:
        self.name = f"bench_{uuid4().hex[:12]}"
        self.opened: list[PostgresPersistence] = []

    def open(self) -> PostgresPersistence:
        persistence = PostgresPersistence(DSN, namespace=self.name)
        self.opened.append(persistence)
        return persistence

    def drop(self) -> None:
        for persistence in self.opened:
            persistence._connection.close()
        with psycopg.connect(DSN, autocommit=True) as connection:
            tables = connection.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname = current_schema() "
                "AND tablename LIKE %s",
                (f"{self.name}\\_%",),
            ).fetchall()
            for (table,) in tables:
                connection.execute(sql.SQL("DROP TABLE IF EXISTS {} CASCADE").format(
                    sql.Identifier(table)))


@pytest.fixture
def namespace():
    space = _Namespace()
    try:
        yield space
    finally:
        space.drop()


@pytest.mark.parametrize("size", SIZES)
def test_postgres_single_entity_commit(benchmark, namespace, size):
    """One single-entity update transaction as the total state grows."""
    persistence = namespace.open()
    _seed(persistence, size)
    target = _entity_id(size // 2)
    commits = count(1)
    benchmark.pedantic(lambda: _update(persistence, target, next(commits)),
                       rounds=ROUNDS, iterations=1)
    committed = next(commits) - 1
    assert committed >= 1
    assert persistence.entity("benchmark", target).attributes["updates"] == committed
    benchmark.extra_info.update(adapter="PostgresPersistence", entity_count=size,
                                transactions=committed)


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("operation", ["point", "collection"])
def test_postgres_public_read(benchmark, namespace, size, operation):
    """One point or collection read through the adapter, outside a read snapshot."""
    persistence = namespace.open()
    _seed(persistence, size)
    target = _entity_id(size // 2)
    if operation == "point":
        result = benchmark.pedantic(lambda: persistence.entity("benchmark", target),
                                    rounds=ROUNDS, iterations=1)
        assert result is not None and result.id == target
    else:
        result = benchmark.pedantic(persistence.entities, rounds=ROUNDS, iterations=1)
        assert len(result) == size
    benchmark.extra_info.update(adapter="PostgresPersistence", operation=operation,
                                entity_count=size)


@pytest.mark.parametrize("workers", WORKERS)
def test_postgres_concurrent_disjoint_writers(benchmark, namespace, workers):
    """``workers`` connections commit single-entity updates to disjoint entities at once."""
    writers = [namespace.open() for _ in range(workers)]
    _seed(writers[0], workers)
    rounds = count(1)
    pool = ThreadPoolExecutor(max_workers=workers)

    def work(worker: int, round_index: int) -> None:
        for commit in range(COMMITS_PER_WORKER):
            _update(writers[worker], _entity_id(worker), round_index * 1_000 + commit)

    def run_round() -> int:
        round_index = next(rounds)
        list(pool.map(work, range(workers), [round_index] * workers))
        return round_index

    try:
        last_round = benchmark.pedantic(run_round, rounds=ROUNDS, iterations=1)
    finally:
        pool.shutdown()
    assert last_round == next(rounds) - 1
    reader = namespace.open()
    expected = last_round * 1_000 + COMMITS_PER_WORKER - 1
    for worker in range(workers):
        assert reader.entity("benchmark", _entity_id(worker)).attributes["updates"] == expected
    benchmark.extra_info.update(
        adapter="PostgresPersistence",
        workers=workers,
        commits_per_worker=COMMITS_PER_WORKER,
        transactions_per_round=workers * COMMITS_PER_WORKER,
    )
