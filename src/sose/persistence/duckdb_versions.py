"""Codec version table of the DuckDB and DuckLake record stores (#993).

Schema 1 stores have no ``sose_record_version``. Opening one creates the table,
stamps the codec row and advances ``sose_record_meta.schema_version`` to 2, in one
transaction. A newer or unknown version row is refused before anything is written.
DuckLake has no primary keys, so the table has none in either adapter.
"""

from __future__ import annotations

from .record_versions import expected_versions, missing_versions

SCHEMA_VERSION = 2
# Versions a store may hold when it is opened: 1 is migrated to 2.
OPENABLE_SCHEMA_VERSIONS = frozenset({1, SCHEMA_VERSION})


def stamp_record_versions(connection, adapter: str) -> None:
    """Refuse newer or unknown versions, then stamp missing ones and schema 2."""
    connection.execute("BEGIN TRANSACTION")
    try:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS sose_record_version (
                component VARCHAR NOT NULL,
                version INTEGER NOT NULL
            )
            """
        )
        rows = connection.execute(
            "SELECT component, version FROM sose_record_version"
        ).fetchall()
        missing = missing_versions(adapter, rows, expected_versions())
        for component, version in missing:
            connection.execute(
                "INSERT INTO sose_record_version VALUES (?, ?)", [component, version]
            )
        if missing:
            connection.execute(
                "UPDATE sose_record_meta SET schema_version = ? WHERE singleton = 1",
                [SCHEMA_VERSION],
            )
        connection.execute("COMMIT")
    except Exception:
        connection.execute("ROLLBACK")
        raise
