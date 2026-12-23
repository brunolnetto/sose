"""Schema- and codec-version checks shared by the DuckDB and DuckLake adapters (#994, #993).

Split from ``duckdb.py`` (``DuckDBPersistence``).
"""

from __future__ import annotations

from pathlib import Path

import duckdb

from .duckdb_versions import OPENABLE_SCHEMA_VERSIONS, SCHEMA_VERSION
from .record_versions import expected_versions, missing_versions

__all__ = [
    "SCHEMA_VERSION", "checked_schema_row_exists", "refuse_unsupported_catalog",
    "refuse_unsupported_file",
]

_TABLE_PRESENT = """
    SELECT count(*) FROM information_schema.tables
    WHERE table_catalog = current_database()
      AND table_schema = current_schema()
      AND table_name = ?
"""


def _table_present(connection: duckdb.DuckDBPyConnection, table: str) -> bool:
    (present,) = connection.execute(_TABLE_PRESENT, [table]).fetchone()
    return bool(present)


def _refuse_unsupported_versions(connection: duckdb.DuckDBPyConnection, adapter: str) -> None:
    """Refuse a newer codec or an unknown component row (#993); only reads."""
    if not _table_present(connection, "sose_record_version"):
        return
    rows = connection.execute("SELECT component, version FROM sose_record_version").fetchall()
    missing_versions(adapter, rows, expected_versions())


def checked_schema_row_exists(connection: duckdb.DuckDBPyConnection, adapter: str) -> bool:
    """Refuse an unsupported stored schema, codec or component version before any DDL.

    Only reads, through whatever connection it is given. Returns whether the version
    row exists, so the caller knows whether to stamp a new store. A read-write
    connection to an existing file can already have replayed and checkpointed its
    WAL: check an existing store first with ``refuse_unsupported_file`` or
    ``refuse_unsupported_catalog``, which open it read-only.
    """
    if not _table_present(connection, "sose_record_meta"):
        return False
    row = connection.execute(
        "SELECT schema_version FROM sose_record_meta WHERE singleton = 1"
    ).fetchone()
    if row is None:
        return False
    if int(row[0]) not in OPENABLE_SCHEMA_VERSIONS:
        raise RuntimeError(f"unsupported {adapter} schema version: {row[0]}")
    _refuse_unsupported_versions(connection, adapter)
    return True


def refuse_unsupported_file(path: str, adapter: str) -> None:
    """Check an existing DuckDB file through a read-only connection.

    A read-only open leaves the file and a pending ``.wal`` as they are, so a
    refused file keeps its bytes. A new file or ``:memory:`` has nothing to check,
    and neither does a file this process already holds read-write: DuckDB refuses
    the read-only connection then, and the caller's own check covers it.
    """
    if path == ":memory:" or not Path(path).exists():
        return
    try:
        probe = duckdb.connect(path, read_only=True)
    except duckdb.ConnectionException as error:
        if "different configuration" not in str(error):
            raise
        # This process already holds the file read-write, so its WAL is already
        # replayed. The caller's read-write connection checks before any DDL.
        return
    with probe:
        checked_schema_row_exists(probe, adapter)


def refuse_unsupported_catalog(catalog: Path, data_path: Path) -> None:
    """Check an existing DuckLake catalog through a read-only attach.

    A catalog already attached in this process is left to the caller's ATTACH.
    """
    if not catalog.exists():
        return
    with duckdb.connect(":memory:") as probe:
        probe.execute("LOAD ducklake")
        try:
            probe.execute(
                "ATTACH ? AS sose_schema_probe (TYPE DUCKLAKE, DATA_PATH ?, READ_ONLY)",
                [str(catalog), str(data_path)],
            )
        except duckdb.Error as error:
            if "already attached" not in str(error):
                raise
            # Attached elsewhere in this process: the adapter's own ATTACH then
            # fails as it always has (DuckLake allows one attach per catalog).
            return
        probe.execute("USE sose_schema_probe")
        checked_schema_row_exists(probe, "DuckLakePersistence")
