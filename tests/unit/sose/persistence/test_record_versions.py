"""Codec and auxiliary-table versions of the record-oriented adapters (#993)."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing

import duckdb
import pytest

from sose.domain.sqlite import SQLiteDomainWarehouse
from sose.persistence.codec import CODEC_VERSION
from sose.persistence.duckdb import DuckDBPersistence
from sose.persistence.ducklake import DuckLakePersistence
from sose.persistence.jsonl_journal import JSONLJournalPersistence
from sose.persistence.record_versions import (
    AUXILIARY_TABLE_VERSIONS,
    expected_versions,
    missing_versions,
)
from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence
from sose.persistence.sqlite_migrations import CURRENT_CODEC_VERSION

OWNER = "record-versions-owner"
INCREMENTAL_ROWS = [("codec", CODEC_VERSION), ("recovery_owner", 1), ("writer_scope", 1)]


def _write_tick(persistence) -> None:
    with persistence.transaction(owner_id=OWNER) as uow:
        uow.set_committed_tick(7, owner_id=OWNER)
        uow.commit()


def test_one_codec_version_for_every_adapter():
    assert CURRENT_CODEC_VERSION == CODEC_VERSION == 2
    assert expected_versions("writer_scope") == {"codec": 2, "writer_scope": 1}


def test_missing_versions_refuses_newer_and_unknown_and_lists_missing():
    expected = expected_versions("writer_scope")
    assert missing_versions("A", [], expected) == [("codec", 2), ("writer_scope", 1)]
    assert missing_versions("A", [("codec", 2), ("resource_ledger", 1)], expected) == [
        ("writer_scope", 1)
    ]
    with pytest.raises(RuntimeError, match="A codec version is newer than this runtime"):
        missing_versions("A", [("codec", CODEC_VERSION + 1)], expected)
    newer = AUXILIARY_TABLE_VERSIONS["resource_intents"] + 1
    with pytest.raises(RuntimeError, match="resource_intents version is newer"):
        missing_versions("A", [("resource_intents", newer)], expected)
    with pytest.raises(RuntimeError, match="unknown A versioned component: later_table"):
        missing_versions("A", [("later_table", 1)], expected)


# --- SQLite incremental -------------------------------------------------------


def _sqlite_rows(path, query):
    with closing(sqlite3.connect(path)) as connection:
        return connection.execute(query).fetchall()


def _incremental_versions(path):
    return _sqlite_rows(
        path, 'SELECT component, version FROM "sose_record_version" ORDER BY component'
    )


def test_sqlite_incremental_create_stamps_and_round_trips(tmp_path):
    path = tmp_path / "inc.sqlite3"
    with SQLiteIncrementalPersistence(path) as persistence:
        _write_tick(persistence)
    assert _incremental_versions(path) == INCREMENTAL_ROWS
    assert _sqlite_rows(path, "SELECT schema_version FROM sose_record_meta") == [(4,)]
    with SQLiteIncrementalPersistence(path) as persistence:
        assert persistence.committed_tick(owner_id=OWNER) == 7
    assert _incremental_versions(path) == INCREMENTAL_ROWS


def test_sqlite_incremental_schema_3_store_migrates_and_keeps_records(tmp_path):
    path = tmp_path / "v3.sqlite3"
    with SQLiteIncrementalPersistence(path) as persistence:
        _write_tick(persistence)
    with closing(sqlite3.connect(path)) as connection:
        connection.execute('DROP TABLE "sose_record_version"')
        connection.execute("UPDATE sose_record_meta SET schema_version = 3")
        connection.commit()
    records = _sqlite_rows(path, "SELECT * FROM sose_record ORDER BY collection, record_key")

    with SQLiteIncrementalPersistence(path) as persistence:
        assert persistence.committed_tick(owner_id=OWNER) == 7
    assert _incremental_versions(path) == INCREMENTAL_ROWS
    assert _sqlite_rows(path, "SELECT schema_version FROM sose_record_meta") == [(4,)]
    assert _sqlite_rows(path, "SELECT * FROM sose_record ORDER BY collection, record_key") == (
        records
    )


@pytest.mark.parametrize(
    ("component", "version", "message"),
    [
        ("codec", CODEC_VERSION + 1, "codec version is newer"),
        ("writer_scope", 2, "writer_scope version is newer"),
        ("later_table", 1, "unknown SQLiteIncrementalPersistence versioned component"),
    ],
)
def test_sqlite_incremental_refuses_future_version_without_mutation(
    tmp_path, component, version, message
):
    path = tmp_path / "future.sqlite3"
    with SQLiteIncrementalPersistence(path) as persistence:
        _write_tick(persistence)
    with closing(sqlite3.connect(path)) as connection:
        connection.execute(
            'INSERT OR REPLACE INTO "sose_record_version" VALUES (?, ?)', (component, version)
        )
        connection.commit()
    before = path.read_bytes()

    with pytest.raises(RuntimeError, match=message):
        SQLiteIncrementalPersistence(path)
    assert path.read_bytes() == before


# --- DuckDB and DuckLake ----------------------------------------------------------


def _duck_versions(connection):
    return connection.execute(
        "SELECT component, version FROM sose_record_version ORDER BY component"
    ).fetchall()


def test_duckdb_create_stamps_and_round_trips(tmp_path):
    path = tmp_path / "store.duckdb"
    with DuckDBPersistence(path) as persistence:
        _write_tick(persistence)
        assert _duck_versions(persistence._connection) == [("codec", CODEC_VERSION)]
    with DuckDBPersistence(path) as persistence:
        assert persistence.committed_tick(owner_id=OWNER) == 7
        assert _duck_versions(persistence._connection) == [("codec", CODEC_VERSION)]
        meta = persistence._connection.execute("SELECT schema_version FROM sose_record_meta")
        assert meta.fetchall() == [(2,)]


def test_duckdb_schema_1_store_migrates_and_keeps_records(tmp_path):
    path = tmp_path / "v1.duckdb"
    with DuckDBPersistence(path) as persistence:
        _write_tick(persistence)
    with closing(duckdb.connect(str(path))) as connection:
        connection.execute("DROP TABLE sose_record_version")
        connection.execute("UPDATE sose_record_meta SET schema_version = 1")
        records = connection.execute("SELECT * FROM sose_record ORDER BY ALL").fetchall()

    with DuckDBPersistence(path) as persistence:
        assert persistence.committed_tick(owner_id=OWNER) == 7
        connection = persistence._connection
        assert _duck_versions(connection) == [("codec", CODEC_VERSION)]
        assert connection.execute("SELECT schema_version FROM sose_record_meta").fetchall() == [
            (2,)
        ]
        assert connection.execute("SELECT * FROM sose_record ORDER BY ALL").fetchall() == records


def test_duckdb_refuses_future_codec_without_mutation(tmp_path):
    path = tmp_path / "future.duckdb"
    with DuckDBPersistence(path) as persistence:
        _write_tick(persistence)
    with closing(duckdb.connect(str(path))) as connection:
        connection.execute("UPDATE sose_record_version SET version = ?", [CODEC_VERSION + 1])
        connection.execute("CHECKPOINT")
    before = path.read_bytes()

    with pytest.raises(RuntimeError, match="DuckDBPersistence codec version is newer"):
        DuckDBPersistence(path)
    assert path.read_bytes() == before


def test_ducklake_create_stamps_migrates_and_refuses_future_codec(tmp_path):
    catalog, data = tmp_path / "lake.ducklake", tmp_path / "data"
    with DuckLakePersistence(catalog, data_path=data) as persistence:
        _write_tick(persistence)
        connection = persistence._connection
        assert _duck_versions(connection) == [("codec", CODEC_VERSION)]
        connection.execute("DROP TABLE sose_record_version")
        connection.execute("UPDATE sose_record_meta SET schema_version = 1")

    with DuckLakePersistence(catalog, data_path=data) as persistence:
        assert persistence.committed_tick(owner_id=OWNER) == 7
        connection = persistence._connection
        assert _duck_versions(connection) == [("codec", CODEC_VERSION)]
        assert connection.execute("SELECT schema_version FROM sose_record_meta").fetchall() == [
            (2,)
        ]
        connection.execute("UPDATE sose_record_version SET version = ?", [CODEC_VERSION + 1])

    with pytest.raises(RuntimeError, match="DuckLakePersistence codec version is newer"):
        DuckLakePersistence(catalog, data_path=data)


# --- JSONL journal ------------------------------------------------------------------


def test_jsonl_lines_carry_codec_and_schema_1_lines_still_open(tmp_path):
    path = tmp_path / "journal.jsonl"
    _write_tick(JSONLJournalPersistence(path))
    entry = json.loads(path.read_text().splitlines()[0])
    assert (entry["schema_version"], entry["codec_version"]) == (2, CODEC_VERSION)

    # A journal written before #993: schema 1, no codec_version.
    legacy = dict(entry, schema_version=1)
    del legacy["codec_version"]
    path.write_text(json.dumps(legacy) + "\n")
    persistence = JSONLJournalPersistence(path)
    assert persistence.committed_tick(owner_id=OWNER) == 7
    with persistence.transaction(owner_id=OWNER) as uow:
        uow.set_committed_tick(8, owner_id=OWNER)
        uow.commit()
    assert JSONLJournalPersistence(path).committed_tick(owner_id=OWNER) == 8
    versions = [json.loads(line)["schema_version"] for line in path.read_text().splitlines()]
    assert versions == [1, 2]


@pytest.mark.parametrize("codec_version", [CODEC_VERSION + 1, 1, None])
def test_jsonl_refuses_unsupported_codec_without_mutation(tmp_path, codec_version):
    path = tmp_path / "journal.jsonl"
    _write_tick(JSONLJournalPersistence(path))
    entry = json.loads(path.read_text())
    entry["codec_version"] = codec_version
    path.write_text(json.dumps(entry) + "\n")
    before = path.read_bytes()

    with pytest.raises(RuntimeError, match="unsupported JSONLJournalPersistence codec version"):
        JSONLJournalPersistence(path)
    assert path.read_bytes() == before


# --- SQLite domain warehouse ----------------------------------------------------------


def test_sqlite_domain_warehouse_stamps_and_refuses_future_codec(tmp_path):
    path = tmp_path / "domain.sqlite3"
    SQLiteDomainWarehouse(path).close()
    rows = 'SELECT component, version FROM domain_version ORDER BY component'
    assert _sqlite_rows(path, rows) == [("codec", CODEC_VERSION), ("domain_store", 1)]

    # A warehouse written before #993 has no domain_version: it is stamped.
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("DROP TABLE domain_version")
        connection.commit()
    SQLiteDomainWarehouse(path).close()
    assert _sqlite_rows(path, rows) == [("codec", CODEC_VERSION), ("domain_store", 1)]

    with closing(sqlite3.connect(path)) as connection:
        connection.execute("UPDATE domain_version SET version = 9 WHERE component = 'domain_store'")
        connection.commit()
    with pytest.raises(RuntimeError, match="SQLiteDomainWarehouse domain_store version is newer"):
        SQLiteDomainWarehouse(path)
    assert _sqlite_rows(path, rows) == [("codec", CODEC_VERSION), ("domain_store", 9)]
