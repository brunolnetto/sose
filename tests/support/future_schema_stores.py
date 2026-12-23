"""Stores stamped with a future schema version, and what a refused open must leave (#994).

For each durable adapter, ``stamp`` writes a store at ``location`` that only a newer
release could have written, and ``observe`` reads everything an open could change:
the store's tables, their row counts, the version row, and for a file the bytes of
every file in ``location``. ``observe`` never goes through the adapter.

The stamped stores hold the version table and no record table where the adapter
creates both, so an adapter that runs DDL before it refuses leaves a visible trace.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from pathlib import Path
from uuid import uuid4

from tests.support import persistence_adapters as adapters

FUTURE_VERSION = 99


def _file_bytes(location: Path) -> dict[str, str]:
    """SHA-256 of every file under ``location``, by relative path."""
    return {
        str(path.relative_to(location)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(location.rglob("*"))
        if path.is_file()
    }


def _sqlite_tables(path: Path) -> dict[str, int]:
    import sqlite3

    connection = sqlite3.connect(path)
    try:
        names = [row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
        return {name: connection.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0]
                for name in names}
    finally:
        connection.close()


def _stamp_sqlite(location: Path) -> None:
    import sqlite3

    adapters.close(adapters.SQLITE.open(location)())
    connection = sqlite3.connect(location / "sose.sqlite3")
    connection.execute("UPDATE sose_state SET schema_version = ? WHERE singleton = 1",
                       (FUTURE_VERSION,))
    connection.commit()
    connection.close()


def _stamp_sqlite_incremental(location: Path) -> None:
    import sqlite3

    connection = sqlite3.connect(location / "sose.sqlite3")
    connection.execute('CREATE TABLE "sose_record_meta" (singleton INTEGER PRIMARY KEY '
                       "CHECK (singleton = 1), schema_version INTEGER NOT NULL)")
    connection.execute('INSERT INTO "sose_record_meta" VALUES (1, ?)', (FUTURE_VERSION,))
    connection.commit()
    connection.close()


def _observe_sqlite(location: Path) -> object:
    return _sqlite_tables(location / "sose.sqlite3"), _file_bytes(location)


def _stamp_jsonl(location: Path) -> None:
    entry = {"schema_version": FUTURE_VERSION, "transaction": 1, "changes": []}
    (location / "sose.jsonl").write_text(json.dumps(entry) + "\n", encoding="utf-8")


def _observe_jsonl(location: Path) -> object:
    return _file_bytes(location)


def _duck_tables(connection) -> dict[str, int]:
    names = [row[0] for row in connection.execute(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_catalog = current_database() AND table_schema = current_schema() "
        "ORDER BY table_name").fetchall()]
    return {name: connection.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0]
            for name in names}


_DUCK_META = ("CREATE TABLE sose_record_meta (singleton INTEGER NOT NULL, "
              "schema_version INTEGER NOT NULL)")


def _stamp_duckdb(location: Path) -> None:
    import duckdb

    with duckdb.connect(str(location / "sose.duckdb")) as connection:
        # Leave the stamp in a pending ``.wal``: a read-write open would replay and
        # checkpoint it, changing the main file and removing the WAL.
        connection.execute("PRAGMA disable_checkpoint_on_shutdown")
        connection.execute("SET checkpoint_threshold = '1GB'")
        connection.execute(_DUCK_META)
        connection.execute("INSERT INTO sose_record_meta VALUES (1, ?)", [FUTURE_VERSION])


def _observe_duckdb(location: Path) -> object:
    import duckdb

    # Tables first, bytes second: a read-only open must not change the file, and
    # the bytes compared after the refusal are those this read already saw.
    with duckdb.connect(str(location / "sose.duckdb"), read_only=True) as connection:
        tables = _duck_tables(connection)
    return tables, _file_bytes(location)


def _attach_ducklake(location: Path):
    import duckdb

    connection = duckdb.connect(":memory:")
    connection.execute("LOAD ducklake")
    connection.execute("ATTACH ? AS lake (TYPE DUCKLAKE, DATA_PATH ?)",
                       [str(location / "sose.ducklake"), str(location / "sose-ducklake-data")])
    connection.execute("USE lake")
    return connection


def _stamp_ducklake(location: Path) -> None:
    connection = _attach_ducklake(location)
    try:
        connection.execute(_DUCK_META)
        connection.execute("INSERT INTO sose_record_meta VALUES (1, ?)", [FUTURE_VERSION])
    finally:
        connection.close()


def _observe_ducklake(location: Path) -> object:
    connection = _attach_ducklake(location)
    try:
        tables = _duck_tables(connection)
    finally:
        connection.close()
    return tables, _file_bytes(location)


def postgres_namespace() -> str:
    return f"future_{uuid4().hex[:12]}"


def _stamp_postgres(namespace: str) -> None:
    import psycopg

    with psycopg.connect(adapters.POSTGRES_DSN, autocommit=True) as connection:
        connection.execute(f'CREATE TABLE "{namespace}_record_meta" (singleton SMALLINT '
                           "PRIMARY KEY CHECK (singleton = 1), schema_version INTEGER NOT NULL, "
                           "revision BIGINT NOT NULL DEFAULT 0)")
        connection.execute(f'INSERT INTO "{namespace}_record_meta" VALUES (1, %s, 4)',
                           (FUTURE_VERSION,))


def _observe_postgres(namespace: str) -> object:
    import psycopg

    with psycopg.connect(adapters.POSTGRES_DSN, autocommit=True) as connection:
        names = [row[0] for row in connection.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = current_schema() "
            "AND starts_with(tablename, %s) ORDER BY tablename",
            (f"{namespace}_",)).fetchall()]
        counts = {name: connection.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0]
                  for name in names}
        meta = connection.execute(
            f'SELECT * FROM "{namespace}_record_meta" ORDER BY singleton').fetchall()
    return counts, meta


def drop_postgres(namespace: str) -> None:
    import psycopg

    with psycopg.connect(adapters.POSTGRES_DSN, autocommit=True) as connection:
        for (name,) in connection.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname = current_schema() "
                "AND starts_with(tablename, %s)", (f"{namespace}_",)).fetchall():
            connection.execute(f'DROP TABLE "{name}"')


STAMP: dict[str, Callable] = {
    "sqlite": _stamp_sqlite,
    "sqlite_incremental": _stamp_sqlite_incremental,
    "jsonl": _stamp_jsonl,
    "duckdb": _stamp_duckdb,
    "ducklake": _stamp_ducklake,
    "postgres": _stamp_postgres,
}
OBSERVE: dict[str, Callable] = {
    "sqlite": _observe_sqlite,
    "sqlite_incremental": _observe_sqlite,
    "jsonl": _observe_jsonl,
    "duckdb": _observe_duckdb,
    "ducklake": _observe_ducklake,
    "postgres": _observe_postgres,
}
