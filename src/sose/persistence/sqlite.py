from __future__ import annotations

import contextlib
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Self

from .codec import dumps, loads
from .memory import (
    MemoryPersistence,
    MemoryUnitOfWork,
    _State,
    fork_state,
    tracked_transaction_depth,
)
from .sqlite_migrations import (
    CURRENT_CODEC_VERSION,
    CURRENT_SCHEMA_VERSION,
    LegacyUnownedSnapshotError,
    SQLiteSchemaInfo,
    ensure_schema,
    read_schema_info,
    stamp_owner_qualified_codec,
)

__all__ = [
    "CURRENT_CODEC_VERSION", "CURRENT_SCHEMA_VERSION", "LegacyUnownedSnapshotError",
    "SQLitePersistence",
]


class SQLitePersistence(MemoryPersistence):
    """SQLite-backed SOSE persistence with the Memory semantic contract.

    v0.8 deliberately stores one tagged-JSON semantic snapshot per database.
    This prioritizes transactional/restart correctness and schema portability
    over query-level optimization. The public Persistence contract remains
    record-oriented, so a later adapter may normalize tables without changing
    runtime semantics.
    """

    def __init__(self, path: str | Path) -> None:
        super().__init__()
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._connection = sqlite3.connect(
            self.path,
            isolation_level=None,
            timeout=30.0,
            check_same_thread=False,
        )
        self._closed = False
        # (state object, PRAGMA data_version) of the last load: see _refresh_from_db.
        self._read_cache: tuple[_State, int] | None = None
        self._connection.execute("PRAGMA foreign_keys = ON")
        self._connection.execute("BEGIN IMMEDIATE")
        try:
            ensure_schema(self._connection)
            stamp_owner_qualified_codec(self._connection)
            self._connection.commit()
        except Exception:
            self._connection.rollback()
            raise
        self._refresh_if_changed()
        if (
            self._connection.execute("SELECT 1 FROM sose_state WHERE singleton = 1").fetchone()
            is None
        ):
            self._write_state()
            self._connection.commit()

    def close(self) -> None:
        if self._closed:
            return
        conn = getattr(self, "_connection", None)
        self._connection = None
        self._closed = True
        if conn is not None:
            conn.close()

    def __del__(self) -> None:
        with contextlib.suppress(Exception):
            self.close()

    def schema_info(self) -> SQLiteSchemaInfo:
        """Return the durable SQLite schema/codec versions currently stored."""
        return read_schema_info(self._connection)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def _load_state_from_db(self) -> _State:
        row = self._connection.execute(
            "SELECT schema_version, codec_version, payload FROM sose_state WHERE singleton = 1"
        ).fetchone()
        if row is None:
            return _State()
        schema_version, codec_version, payload = row
        if schema_version != CURRENT_SCHEMA_VERSION:
            raise RuntimeError(
                f"SQLitePersistence schema was not migrated to current version: {schema_version}"
            )
        if codec_version > CURRENT_CODEC_VERSION:
            raise RuntimeError(
                "SQLitePersistence codec is newer than this runtime: "
                f"database={codec_version}, runtime={CURRENT_CODEC_VERSION}"
            )
        restored = loads(str(payload))
        if not isinstance(restored, _State):
            raise TypeError("SQLitePersistence payload does not contain SOSE durable state")
        return restored

    def _refresh_from_db(self) -> None:
        self._state = self._load_state_from_db()

    def _data_version(self) -> int:
        return int(self._connection.execute("PRAGMA data_version").fetchone()[0])

    def _refresh_if_changed(self) -> int:
        """Reload the state unless no other connection committed since it was loaded.

        ``PRAGMA data_version`` changes whenever another connection, in any process,
        commits to the file, and never for this connection's own commits (SQLite
        documentation). It is read before the state, so a commit racing the load
        costs one more reload, never a stale read. The cache names the state object
        it loaded: any other assignment to ``_state`` (a rollback, a restored
        snapshot) misses it (#842). Returns the version the state is current for.
        """
        version = self._data_version()
        cached = self._read_cache
        if cached is None or cached[0] is not self._state or cached[1] != version:
            self._refresh_from_db()
            self._read_cache = (self._state, version)
        return version

    def _snapshot_state(self) -> _State:
        # The durable state is one row, so the SELECT itself is the read
        # snapshot. No temporary replacement of self._state is necessary.
        return self._load_state_from_db()

    def _write_state(self) -> None:
        self._connection.execute(
            """
            INSERT INTO sose_state(
                singleton,
                schema_version,
                codec_version,
                payload
            )
            VALUES (1, ?, ?, ?)
            ON CONFLICT(singleton) DO UPDATE SET
                schema_version = excluded.schema_version,
                codec_version = excluded.codec_version,
                payload = excluded.payload
            """,
            (
                CURRENT_SCHEMA_VERSION,
                CURRENT_CODEC_VERSION,
                dumps(self._state),
            ),
        )

    def boundary_protocol_snapshot(self):
        """Coherent BEGIN-deferred read; no BEGIN IMMEDIATE or state rewrite.

        SQLite's deferred read transaction holds one WAL snapshot across all
        protocol families. Restoring the local cache prevents this inspection
        from changing the writer's in-process view.
        """
        before = self._state
        self._connection.execute("BEGIN")
        try:
            self._refresh_from_db()
            return super().boundary_protocol_snapshot()
        finally:
            self._connection.rollback()
            self._state = before

    @tracked_transaction_depth
    @contextmanager
    def transaction(self, *, owner_id: str | None = None) -> Iterator[MemoryUnitOfWork]:
        if owner_id is not None and not owner_id:
            raise ValueError("owner_id must not be empty")
        self._connection.execute("BEGIN IMMEDIATE")
        try:
            version = self._refresh_if_changed()
            uow = MemoryUnitOfWork(fork_state(self._state), self)
            yield uow
            if not uow._closed:
                uow.commit()
            self._write_state()
            self._connection.commit()
            # The write lock kept other writers out since ``version`` was read, and
            # this connection's own commit leaves data_version unchanged.
            self._read_cache = (self._state, version)
        except Exception:
            self._connection.rollback()
            self._refresh_from_db()
            raise

    def _fresh(self) -> None:
        self._refresh_if_changed()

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
