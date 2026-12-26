from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Self

import duckdb

from .duckdb_schema import SCHEMA_VERSION as _SCHEMA_VERSION
from .duckdb_schema import checked_schema_row_exists, refuse_unsupported_file
from .duckdb_versions import stamp_record_versions
from .memory import (
    MemoryPersistence,
    MemoryUnitOfWork,
    _State,
    fork_state,
    tracked_transaction_depth,
)
from .records import StateRecord, changes_for_dirty_records, records_to_state


class DuckDBPersistence(MemoryPersistence):
    """DuckDB-backed record-level persistence using the shared SOSE delta model."""

    def __init__(self, path: str | Path = ":memory:") -> None:
        super().__init__()
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)

        refuse_unsupported_file(self.path, "DuckDBPersistence")
        self._connection = duckdb.connect(self.path)
        try:
            stamped = checked_schema_row_exists(self._connection, "DuckDBPersistence")
        except BaseException:
            self._connection.close()
            raise
        self._connection.execute(
            """
            CREATE TABLE IF NOT EXISTS sose_record_meta (
                singleton INTEGER PRIMARY KEY,
                schema_version INTEGER NOT NULL
            )
            """
        )
        self._connection.execute(
            """
            CREATE TABLE IF NOT EXISTS sose_record (
                collection VARCHAR NOT NULL,
                record_key VARCHAR NOT NULL,
                position BIGINT NOT NULL,
                payload VARCHAR NOT NULL,
                PRIMARY KEY (collection, record_key)
            )
            """
        )
        if not stamped:
            self._connection.execute(
                "INSERT INTO sose_record_meta VALUES (1, ?)",
                [_SCHEMA_VERSION],
            )
        # After the read-only checks above: stamps the codec row and schema 2 (#993).
        stamp_record_versions(self._connection, "DuckDBPersistence")
        self._refresh_from_db()

    def close(self) -> None:
        self._connection.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def _load_state_from_db(self) -> _State:
        rows = self._connection.execute(
            """
            SELECT collection, record_key, position, payload
            FROM sose_record
            ORDER BY collection, position, record_key
            """
        ).fetchall()
        records = (
            StateRecord(
                collection=str(collection),
                key=str(record_key),
                position=int(position),
                payload=str(payload),
            )
            for collection, record_key, position, payload in rows
        )
        return records_to_state(records)

    def _refresh_from_db(self) -> None:
        self._state = self._load_state_from_db()

    def _snapshot_state(self) -> _State:
        self._connection.execute("BEGIN TRANSACTION")
        try:
            return self._load_state_from_db()
        finally:
            self._connection.execute("ROLLBACK")

    def _apply_changes(self, before: _State, after: _State, dirty_records) -> int:
        changes = changes_for_dirty_records(before, after, dirty_records)
        for change in changes:
            if change.operation == "delete":
                self._connection.execute(
                    """
                    DELETE FROM sose_record
                    WHERE collection = ? AND record_key = ?
                    """,
                    [change.collection, change.key],
                )
            elif change.operation == "upsert":
                assert change.position is not None
                assert change.payload is not None
                self._connection.execute(
                    """
                    DELETE FROM sose_record
                    WHERE collection = ? AND record_key = ?
                    """,
                    [change.collection, change.key],
                )
                self._connection.execute(
                    """
                    INSERT INTO sose_record(
                        collection,
                        record_key,
                        position,
                        payload
                    )
                    VALUES (?, ?, ?, ?)
                    """,
                    [
                        change.collection,
                        change.key,
                        change.position,
                        change.payload,
                    ],
                )
            else:  # pragma: no cover - closed record operation set
                raise RuntimeError(f"unknown state record operation: {change.operation}")
        return len(changes)

    def boundary_protocol_snapshot(self):
        """Read the latest committed DuckDB/DuckLake data in one SQL snapshot.

        DuckLake inherits this method. No UnitOfWork commit, DML or durable
        writer claim occurs: ROLLBACK closes the read-only logical snapshot.
        The process-local cache is restored after observing the DB contents.
        """
        before = self._state
        self._connection.execute("BEGIN TRANSACTION")
        try:
            self._refresh_from_db()
            return super().boundary_protocol_snapshot()
        finally:
            self._connection.execute("ROLLBACK")
            self._state = before

    @tracked_transaction_depth
    @contextmanager
    def transaction(self, *, owner_id: str | None = None) -> Iterator[MemoryUnitOfWork]:
        if owner_id is not None and not owner_id:
            raise ValueError("owner_id must not be empty")
        # Join only a transaction opened in this same context (thread or task):
        # the per-context depth counts this scope too. A call from another
        # context issues BEGIN on the shared connection and DuckDB refuses it.
        if self.transaction_depth > 1:
            with self._joined_transaction() as uow:
                yield uow
            return
        self._connection.execute("BEGIN TRANSACTION")
        self._refresh_from_db()
        before = self._state
        try:
            uow = MemoryUnitOfWork(fork_state(self._state), self)
            yield uow
            if not uow._closed:
                uow.commit()
            self._apply_changes(
                before,
                self._state,
                uow.dirty_records,
            )
            self._connection.execute("COMMIT")
        except Exception:
            self._connection.execute("ROLLBACK")
            self._state = before
            raise

    @contextmanager
    def _joined_transaction(self) -> Iterator[MemoryUnitOfWork]:
        """Read scope nested in this connection's open SQL transaction (#953).

        DuckDB refuses a nested ``BEGIN`` and has no savepoints, so a nested
        ``transaction()`` joins the outer one: it forks the state the outer
        transaction started from (the outer has not applied its changes yet),
        exactly what a nested MemoryPersistence transaction observes. It must
        stay read-only: its writes could neither commit nor roll back apart
        from the outer transaction, so a write is refused rather than merged.
        """
        before = self._state
        try:
            uow = MemoryUnitOfWork(fork_state(before), self)
            yield uow
            if uow.dirty_records:
                raise RuntimeError(
                    "DuckDB cannot write in a nested transaction: it has no savepoints"
                )
            if not uow._closed:
                uow.commit()
        finally:
            # The outer transaction owns the cached state it will commit from.
            self._state = before

    def persisted_record_count(self) -> int:
        row = self._connection.execute("SELECT COUNT(*) FROM sose_record").fetchone()
        return 0 if row is None else int(row[0])

    def _fresh(self) -> None:
        self._refresh_from_db()

    def job_state(self, job_id: str):
        self._fresh()
        return super().job_state(job_id)

    def domain_delivery(self, mutation_id: str):
        self._fresh()
        return super().domain_delivery(mutation_id)

    def domain_deliveries(self):
        self._fresh()
        return super().domain_deliveries()

    def sink_delivery(self, delivery_id: str):
        self._fresh()
        return super().sink_delivery(delivery_id)

    def sink_deliveries(self, *, job_id=None, sink_name=None):
        self._fresh()
        return super().sink_deliveries(job_id=job_id, sink_name=sink_name)

    def sink_checkpoint(self, job_id: str, sink_name: str):
        self._fresh()
        return super().sink_checkpoint(job_id, sink_name)

    def sink_checkpoints(self, *, job_id=None):
        self._fresh()
        return super().sink_checkpoints(job_id=job_id)

    def business_effect(self, effect_id: str):
        self._fresh()
        return super().business_effect(effect_id)

    def business_effects(self):
        self._fresh()
        return super().business_effects()

    def posting_entry(self, entry_id: str):
        self._fresh()
        return super().posting_entry(entry_id)

    def posting_entries(self):
        self._fresh()
        return super().posting_entries()

    def job_states(self):
        self._fresh()
        return super().job_states()

    def committed_tick(self, *, owner_id: str) -> int:
        self._fresh()
        return super().committed_tick(owner_id=owner_id)

    def events(self):
        self._fresh()
        return super().events()

    def events_from(self, start: int):
        self._fresh()
        return super().events_from(start)

    def count_events(self, *, owner_id: str) -> int:
        self._fresh()
        return super().count_events(owner_id=owner_id)

    def entity(self, entity_type: str, entity_id: str):
        self._fresh()
        return super().entity(entity_type, entity_id)

    def command(self, command_id: str):
        self._fresh()
        return super().command(command_id)

    def missing_command_ids(self, command_ids):
        self._fresh()
        return super().missing_command_ids(command_ids)

    def scheduled_work(self):
        self._fresh()
        return super().scheduled_work()

    def due_scheduled_work(self, at):
        self._fresh()
        return tuple(work for work in super().scheduled_work() if work.due_at <= at)

    def simulation_position(self, *, owner_id: str):
        self._fresh()
        return super().simulation_position(owner_id=owner_id)

    def scenario_state(self, *, owner_id: str):
        self._fresh()
        return super().scenario_state(owner_id=owner_id)

    def resource_definitions(self):
        self._fresh()
        return super().resource_definitions()

    def resource_demands(self):
        self._fresh()
        return super().resource_demands()

    def resource_reservations(self):
        self._fresh()
        return super().resource_reservations()

    def resource_release_intents(self):
        self._fresh()
        return super().resource_release_intents()

    def resource_occupancies(self):
        self._fresh()
        return super().resource_occupancies()

    def preemptive_occupancies(self):
        self._fresh()
        return super().preemptive_occupancies()

    def store_definitions(self):
        self._fresh()
        return super().store_definitions()

    def store_items(self):
        self._fresh()
        return super().store_items()

    def store_put_intents(self):
        self._fresh()
        return super().store_put_intents()

    def store_get_requests(self):
        self._fresh()
        return super().store_get_requests()

    def store_get_results(self):
        self._fresh()
        return super().store_get_results()

    def container_definitions(self):
        self._fresh()
        return super().container_definitions()

    def container_states(self):
        self._fresh()
        return super().container_states()

    def container_operation_intents(self):
        self._fresh()
        return super().container_operation_intents()

    def container_operation_results(self):
        self._fresh()
        return super().container_operation_results()

    def preemptive_resource_definitions(self):
        self._fresh()
        return super().preemptive_resource_definitions()

    def preemptive_resource_demands(self):
        self._fresh()
        return super().preemptive_resource_demands()

    def preemptive_resource_reservations(self):
        self._fresh()
        return super().preemptive_resource_reservations()

    def preemptive_resource_release_intents(self):
        self._fresh()
        return super().preemptive_resource_release_intents()

    def resource_preemption_results(self):
        self._fresh()
        return super().resource_preemption_results()
