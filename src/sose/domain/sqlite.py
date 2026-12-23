from __future__ import annotations

import contextlib
import sqlite3
from pathlib import Path
from time import monotonic, sleep
from typing import Self

from sose.persistence.codec import dumps, loads
from sose.persistence.record_versions import expected_versions, missing_versions

from .entity import Entity
from .warehouse import DomainApplyResult, DomainMutation


class SQLiteDomainWarehouse:
    """Durable SQLite current-state store for simulated business entities."""

    def __init__(self, path: str | Path) -> None:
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
        self._ensure_wal()
        self._connection.execute("BEGIN IMMEDIATE")
        try:
            self._create_tables()
            self._stamp_versions()
            self._connection.execute("COMMIT")
        except BaseException:
            self._connection.execute("ROLLBACK")
            self.close()
            raise

    def _create_tables(self) -> None:
        self._connection.execute(
            """CREATE TABLE IF NOT EXISTS domain_entity (
                entity_type TEXT NOT NULL,
                entity_id TEXT NOT NULL,
                version INTEGER NOT NULL,
                payload TEXT NOT NULL,
                PRIMARY KEY(entity_type, entity_id)
            )"""
        )
        self._connection.execute(
            """CREATE TABLE IF NOT EXISTS domain_mutation (
                mutation_id TEXT PRIMARY KEY,
                payload TEXT NOT NULL
            )"""
        )
        self._connection.execute(
            """CREATE TABLE IF NOT EXISTS domain_version (
                component TEXT PRIMARY KEY,
                version INTEGER NOT NULL
            )"""
        )

    def _stamp_versions(self) -> None:
        # A warehouse that predates domain_version is stamped with the current
        # versions; a newer or unknown one is refused and rolled back (#993).
        rows = self._connection.execute("SELECT component, version FROM domain_version").fetchall()
        self._connection.executemany(
            "INSERT INTO domain_version(component, version) VALUES (?, ?)",
            missing_versions("SQLiteDomainWarehouse", rows, expected_versions("domain_store")),
        )

    def _ensure_wal(self) -> None:
        deadline = monotonic() + 30.0
        while True:
            try:
                row = self._connection.execute("PRAGMA journal_mode = WAL").fetchone()
                mode = "" if row is None else str(row[0]).lower()
                if mode != "wal":
                    raise RuntimeError("SQLiteDomainWarehouse requires WAL journal mode")
                return
            except sqlite3.OperationalError as exc:
                if "locked" not in str(exc).lower() or monotonic() >= deadline:
                    raise
                sleep(0.01)

    def close(self) -> None:
        if self._closed:
            return
        conn = getattr(self, "_connection", None)
        self._connection = None
        self._closed = True
        if conn is not None:
            conn.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def __del__(self) -> None:
        with contextlib.suppress(Exception):
            self.close()

    def entity(self, entity_type: str, entity_id: str) -> Entity | None:
        row = self._connection.execute(
            "SELECT payload FROM domain_entity WHERE entity_type=? AND entity_id=?",
            (entity_type, entity_id),
        ).fetchone()
        return None if row is None else loads(str(row[0]))

    def entities(self, entity_type: str | None = None) -> tuple[Entity, ...]:
        if entity_type is None:
            rows = self._connection.execute(
                "SELECT payload FROM domain_entity ORDER BY entity_type, entity_id"
            ).fetchall()
        else:
            rows = self._connection.execute(
                "SELECT payload FROM domain_entity WHERE entity_type=? ORDER BY entity_id",
                (entity_type,),
            ).fetchall()
        return tuple(loads(str(row[0])) for row in rows)

    def apply(self, mutation: DomainMutation) -> DomainApplyResult:
        self._connection.execute("BEGIN IMMEDIATE")
        try:
            replay = self._connection.execute(
                "SELECT payload FROM domain_mutation WHERE mutation_id=?",
                (mutation.mutation_id,),
            ).fetchone()
            if replay is not None:
                if loads(str(replay[0])) != mutation:
                    raise ValueError(
                        f"domain mutation identity conflict: {mutation.mutation_id}"
                    )
                self._connection.commit()
                return DomainApplyResult.REPLAYED

            current = self.entity(mutation.entity.entity_type, mutation.entity.id)
            if current is not None:
                if mutation.entity.version < current.version:
                    result = DomainApplyResult.SUPERSEDED
                elif mutation.entity.version == current.version:
                    if mutation.entity != current:
                        raise ValueError(
                            "conflicting domain entity version: "
                            f"{mutation.entity.entity_type}/{mutation.entity.id} "
                            f"v{mutation.entity.version}"
                        )
                    result = DomainApplyResult.REPLAYED
                else:
                    result = DomainApplyResult.APPLIED
            else:
                result = DomainApplyResult.APPLIED

            if result is DomainApplyResult.APPLIED:
                self._connection.execute(
                    """INSERT INTO domain_entity(entity_type, entity_id, version, payload)
                       VALUES (?, ?, ?, ?)
                       ON CONFLICT(entity_type, entity_id) DO UPDATE SET
                         version=excluded.version, payload=excluded.payload""",
                    (
                        mutation.entity.entity_type,
                        mutation.entity.id,
                        mutation.entity.version,
                        dumps(mutation.entity),
                    ),
                )
            self._connection.execute(
                "INSERT INTO domain_mutation(mutation_id, payload) VALUES (?, ?)",
                (mutation.mutation_id, dumps(mutation)),
            )
            self._connection.commit()
            return result
        except Exception:
            self._connection.rollback()
            raise
