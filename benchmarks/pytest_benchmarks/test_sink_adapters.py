"""Analytical sink adapters, kept apart from the local outbox cost (#726, #610 P1).

``test_sink_outbox.py`` times the outbox with an in-process stub sink. This file
times what a real adapter adds, each on its own so that file I/O and remote
services never mix with the local outbox numbers:

- ``jsonl``: ``JSONLAnalyticalSink.publish`` (the reference adapter) of a new
  batch or a replay of the last one, as the file already holds ``history``
  batches. Idempotency scans the whole file; a new batch is appended and
  fsynced. The file is written outside the timing.
- ``warehouse``: ``SnowflakeAnalyticalSink`` and ``DatabricksAnalyticalSink``
  publishing a batch of ``batch`` events through an in-process fake connection
  that only counts statements. This is the local cost of building the
  statements; the network round trips are not timed and no warehouse is
  contacted. The statement count per batch is asserted and recorded, since each
  statement is one round trip against a real warehouse.
- ``postgres``: the outbox ``flush`` of ``TAIL`` new events behind ``history``
  delivered ones on ``PostgresPersistence``. Opt-in: it runs only when
  ``SOSE_BENCHMARK_POSTGRES_DSN`` names a controlled database, in its own
  namespace dropped afterwards. Its numbers include the round trips to the
  server and are not comparable with the local adapters.

Every case records its adapter and cardinalities in ``extra_info``; the JSON
report also carries the commit SHA (``commit_info``) and the runtime and machine
(``machine_info``).
"""
from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from sose.core.events import DomainEvent
from sose.jobs.model import SimulationJobState
from sose.sinks.base import SinkBinding
from sose.sinks.databricks import DatabricksAnalyticalSink
from sose.sinks.jsonl import JSONLAnalyticalSink
from sose.sinks.model import AnalyticalBatch, SinkCheckpoint
from sose.sinks.outbox import SinkOutbox
from sose.sinks.snowflake import SnowflakeAnalyticalSink

QUICK = os.getenv("SOSE_BENCHMARK_MODE", "full") == "quick"
HISTORY = [100, 1_000] if QUICK else [100, 1_000, 10_000]
FILE_BATCHES = [10, 100] if QUICK else [10, 100, 1_000]
BATCH = [1, 100] if QUICK else [1, 100, 1_000]
ROUNDS = 3 if QUICK else 5
TAIL = 10
EVENTS_PER_FILE_BATCH = 10
NOW = datetime(2026, 12, 6, 12, tzinfo=UTC)
OWNER = "sink-adapter-benchmark"
JOB = "job-benchmark"
POSTGRES_DSN = os.getenv("SOSE_BENCHMARK_POSTGRES_DSN", "")


def _event(ordinal: int) -> DomainEvent:
    return DomainEvent(
        owner_id=OWNER, event_id=f"event-{ordinal:07d}", name="changed",
        entity_type="benchmark", entity_id=f"entity-{ordinal % 16}", occurred_at=NOW,
        tick=ordinal, payload={"ordinal": ordinal},
    )


def _batch(index: int, size: int) -> AnalyticalBatch:
    start = index * size
    return AnalyticalBatch(
        batch_id=f"batch-{index:06d}", job_id=JOB, domain_name="benchmark",
        config_revision=1, logical_tick=index, logical_time=NOW,
        from_event_offset=start, to_event_offset=start + size,
        events=tuple(_event(ordinal) for ordinal in range(start, start + size)),
    )


def _lines(path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


@pytest.mark.parametrize("operation", ["new-batch", "replay"])
@pytest.mark.parametrize("history", FILE_BATCHES, ids=lambda size: f"{size}-batches")
def test_jsonl_sink_publish(benchmark, tmp_path, operation, history):
    """``JSONLAnalyticalSink.publish`` as the file holds ``history`` batches."""
    path = tmp_path / "analytics.jsonl"
    sink = JSONLAnalyticalSink(path)
    for index in range(history):
        sink.publish(_batch(index, EVENTS_PER_FILE_BATCH))
    fresh = iter(_batch(history + index, EVENTS_PER_FILE_BATCH) for index in range(ROUNDS))
    replayed = _batch(history - 1, EVENTS_PER_FILE_BATCH)
    published = []

    def publish():
        batch = next(fresh) if operation == "new-batch" else replayed
        sink.publish(batch)
        published.append(batch.batch_id)

    benchmark.pedantic(publish, rounds=ROUNDS, iterations=1)
    assert published
    records = _lines(path)
    ids = [record["batch_id"] for record in records]
    assert len(ids) == len(set(ids))  # idempotent by batch_id
    if operation == "new-batch":
        assert ids[history:] == published
    else:
        assert len(ids) == history and set(published) == {replayed.batch_id}
    assert all(len(record["events"]) == EVENTS_PER_FILE_BATCH for record in records)
    benchmark.extra_info.update(
        sink="JSONLAnalyticalSink", operation=operation, file_batches=history,
        events_per_batch=EVENTS_PER_FILE_BATCH, publishes=len(published),
        file_bytes=path.stat().st_size,
    )


class _CountingCursor:
    """Answers the batch-exists probe from memory and counts every statement."""

    def __init__(self, stored: set[str]) -> None:
        self.stored = stored
        self.statements: list[str] = []
        self._row = None

    def execute(self, statement, params=None) -> None:
        self.statements.append(statement.split(None, 1)[0].upper())
        if statement.lstrip().startswith("SELECT"):
            self._row = (1,) if params[0] in self.stored else None
        elif "batch_id = source.batch_id" in statement:
            self.stored.add(params[0])

    def fetchone(self):
        return self._row

    def close(self) -> None:
        pass


class _CountingConnection:
    def __init__(self, cursor: _CountingCursor) -> None:
        self._cursor = cursor
        self.commits = 0

    def cursor(self) -> _CountingCursor:
        return self._cursor

    def commit(self) -> None:
        self.commits += 1

    def close(self) -> None:
        pass


WAREHOUSES = {
    "snowflake": SnowflakeAnalyticalSink,
    "databricks": DatabricksAnalyticalSink,
}


@pytest.mark.parametrize("operation", ["new-batch", "replay"])
@pytest.mark.parametrize("warehouse", WAREHOUSES)
@pytest.mark.parametrize("batch", BATCH, ids=lambda size: f"{size}-events")
def test_warehouse_sink_statements(benchmark, warehouse, operation, batch):
    """Local statement building of a warehouse publish; no network is contacted."""
    stored: set[str] = set()
    cursor = _CountingCursor(stored)
    connection = _CountingConnection(cursor)
    sink = WAREHOUSES[warehouse](lambda: connection)
    replayed = _batch(0, batch)
    if operation == "replay":
        sink.publish(replayed)
    fresh = iter(_batch(index + 1, batch) for index in range(ROUNDS))
    published = []

    def publish():
        target = next(fresh) if operation == "new-batch" else replayed
        before = len(cursor.statements)
        sink.publish(target)
        published.append(len(cursor.statements) - before)

    benchmark.pedantic(publish, rounds=ROUNDS, iterations=1)
    assert published
    # Two CREATE TABLE IF NOT EXISTS, the batch-exists probe, then one MERGE per
    # event and one for the batch; a replay stops after the probe.
    expected = 3 + batch + 1 if operation == "new-batch" else 3
    assert published == [expected] * len(published)
    new_batches = len(published) if operation == "new-batch" else 1
    assert connection.commits == new_batches
    assert len(stored) == new_batches
    benchmark.extra_info.update(
        sink=sink.__class__.__name__, connection="in-process fake, network not timed",
        operation=operation, batch_events=batch, statements_per_publish=expected,
        publishes=len(published),
    )


def _state() -> SimulationJobState:
    return SimulationJobState(
        job_id=JOB, domain_name="benchmark", config_json="{}", config_revision=1,
        status="ready", initialized=True, logical_time=NOW, next_tick=1, run_count=1,
    )


def _append(persistence, start: int, size: int) -> int:
    with persistence.transaction() as uow:
        for ordinal in range(start, start + size):
            uow.append_event(_event(ordinal))
    return start + size


class _StubSink:
    def __init__(self) -> None:
        self.batches: list[str] = []

    def publish(self, batch: AnalyticalBatch) -> None:
        if batch.batch_id not in self.batches:
            self.batches.append(batch.batch_id)


@pytest.fixture
def postgres():
    if not POSTGRES_DSN:
        pytest.skip("opt-in: set SOSE_BENCHMARK_POSTGRES_DSN to a controlled PostgreSQL")
    import psycopg
    from psycopg import sql

    from sose.persistence.postgres import PostgresPersistence

    namespace = f"bench_{uuid4().hex[:12]}"
    persistence = PostgresPersistence(POSTGRES_DSN, namespace=namespace)
    try:
        yield persistence
    finally:
        persistence._connection.close()
        with psycopg.connect(POSTGRES_DSN, autocommit=True) as connection:
            tables = connection.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname = current_schema() "
                "AND tablename LIKE %s",
                (f"{namespace}\\_%",),
            ).fetchall()
            for (table,) in tables:
                connection.execute(sql.SQL("DROP TABLE IF EXISTS {} CASCADE").format(
                    sql.Identifier(table)))


@pytest.mark.parametrize("history", HISTORY, ids=lambda size: f"{size}-events")
def test_postgres_outbox_flush(benchmark, postgres, history):
    """One outbox ``flush`` of ``TAIL`` new events behind ``history`` delivered ones."""
    appended = [_append(postgres, 0, history)]
    with postgres.transaction() as uow:
        uow.save_sink_checkpoint(SinkCheckpoint(job_id=JOB, sink_name="sink-0",
                                                event_offset=history))
    sink = _StubSink()
    binding = SinkBinding("sink-0", sink)
    outbox = SinkOutbox(postgres)
    delivered = []

    def append_tail():
        appended[0] = _append(postgres, appended[0], TAIL)

    benchmark.pedantic(lambda: delivered.append(outbox.flush(binding, _state())),
                       setup=append_tail, rounds=ROUNDS, iterations=1)
    assert delivered
    assert all(d.status == "delivered" and len(d.batch.events) == TAIL for d in delivered)
    assert sink.batches == [d.batch.batch_id for d in delivered]
    assert postgres.sink_checkpoint(JOB, "sink-0").event_offset == appended[0]
    assert outbox.pending(job_id=JOB, sink_name="sink-0") == ()
    benchmark.extra_info.update(
        persistence_adapter="PostgresPersistence", sink="in-process idempotent stub",
        history_events=history, batch_events=TAIL, flushes=len(delivered),
    )
