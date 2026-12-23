"""The shared persistence contract, run unchanged against every adapter (#907).

- ``TestSharedContract``: ``PersistenceConformanceSuite`` through one live handle, on
  memory, sqlite, sqlite_incremental, jsonl, duckdb, ducklake and postgres;
- ``TestDurableContract``: ``DurablePersistenceConformanceSuite`` through a closed and
  reopened handle, on the six process-durable adapters;
- ``test_namespaces_of_one_database_are_isolated``: the adapters that host several
  namespaces in one database.

The PostgreSQL parameters need ``SOSE_TEST_POSTGRES_DSN`` (the pytest plugin provides
one when it can). The ``ducklake`` parameters need its DuckDB extension installed
(the ``ducklake conformance`` CI job installs a pinned copy); ``clickhouse`` cannot
run here. See ``tests/support/persistence_adapters.py``. The capability matrix
(``docs/architecture/persistence-capability-matrix.v1.json``) cites these tests.
"""
from __future__ import annotations

import pytest

from sose.domain.entity import Entity
from tests.support import persistence_adapters as adapters
from tests.support.durable_persistence_conformance import DurablePersistenceConformanceSuite
from tests.support.persistence_conformance import PersistenceConformanceSuite


class _AdapterHarness:
    @pytest.fixture(autouse=True)
    def _adapter(self, request, tmp_path):
        self.spec = request.param
        self._location = tmp_path / "store"
        self._location.mkdir()
        self._opened: list[object] = []
        self._opener = self.spec.open(self._location)
        yield
        for store in self._opened:
            try:
                adapters.close(store)
            except Exception:       # pragma: no cover - already closed by the test
                pass

    def open_store(self):
        store = self._opener()
        self._opened.append(store)
        return store


@pytest.mark.parametrize("_adapter", [spec.param() for spec in adapters.ALL], indirect=True)
class TestSharedContract(_AdapterHarness, PersistenceConformanceSuite):
    def make_persistence(self):
        # Every call is a fresh store, as each suite test expects.
        self._opener = self.spec.open(self._new_location())
        return self.open_store()

    def _new_location(self):
        location = self._location / f"store-{len(self._opened)}"
        location.mkdir()
        return location


@pytest.mark.parametrize("_adapter", [spec.param() for spec in adapters.DURABLE],
                         indirect=True)
class TestDurableContract(_AdapterHarness, DurablePersistenceConformanceSuite):
    def crash_after_durable_write(self, store):
        return adapters.crash_after_durable_write(self.spec, store)


@pytest.mark.parametrize("spec", [spec.param() for spec in adapters.NAMESPACED])
def test_namespaces_of_one_database_are_isolated(tmp_path, spec):
    from uuid import uuid4

    suffix = uuid4().hex[:8]
    left = adapters.namespace_opener(spec, tmp_path, f"left_{suffix}")
    right = adapters.namespace_opener(spec, tmp_path, f"right_{suffix}")
    entity = Entity(id="shared-id", entity_type="demo", state="left", attributes={}, version=1)
    store = left()
    with store.transaction() as uow:
        uow.save_entity(entity)
        uow.set_committed_tick(7, owner_id="organization-a")
    adapters.close(store)
    other = right()
    try:
        assert other.entity("demo", "shared-id") is None
        assert other.committed_tick(owner_id="organization-a") == -1   # no tick yet
        with other.transaction() as uow:
            uow.save_entity(Entity(id="shared-id", entity_type="demo", state="right",
                                   attributes={}, version=1))
    finally:
        adapters.close(other)
    reopened = left()
    try:
        assert reopened.entity("demo", "shared-id") == entity
        assert reopened.committed_tick(owner_id="organization-a") == 7
    finally:
        adapters.close(reopened)


def _v1_rows():
    """Records of a committed state, in the backend-neutral format v1 already used."""
    from sose.persistence.memory import MemoryPersistence
    from sose.persistence.records import state_to_records

    source = MemoryPersistence()
    with source.transaction() as uow:
        uow.save_entity(Entity(id="legacy", entity_type="demo", state="kept",
                               attributes={"from": "v1"}, version=3))
        uow.set_committed_tick(9, owner_id="organization-a")
    records = [r for r in state_to_records(source._state).values()
               if r.collection in {"entities", "committed_ticks"}]
    return [(r.collection, r.key, r.position, r.payload) for r in records]


def _write_v1_sqlite(location, namespace):
    import sqlite3

    connection = sqlite3.connect(location / "sose.sqlite3")
    connection.execute(f'CREATE TABLE "{namespace}_record_meta" (singleton INTEGER PRIMARY KEY '
                       "CHECK (singleton = 1), schema_version INTEGER NOT NULL)")
    connection.execute(f'CREATE TABLE "{namespace}_record" (collection TEXT NOT NULL, '
                       "record_key TEXT NOT NULL, position INTEGER NOT NULL, "
                       "payload TEXT NOT NULL, PRIMARY KEY (collection, record_key))")
    connection.execute(f'INSERT INTO "{namespace}_record_meta" VALUES (1, 1)')
    connection.executemany(f'INSERT INTO "{namespace}_record" VALUES (?, ?, ?, ?)', _v1_rows())
    connection.commit()
    connection.close()


def _write_v1_postgres(location, namespace):
    import psycopg

    with psycopg.connect(adapters.POSTGRES_DSN, autocommit=True) as connection:
        connection.execute(f'CREATE TABLE "{namespace}_record_meta" (singleton SMALLINT '
                           "PRIMARY KEY CHECK (singleton = 1), schema_version INTEGER NOT NULL, "
                           "revision BIGINT NOT NULL DEFAULT 0)")
        connection.execute(f'CREATE TABLE "{namespace}_record" (collection TEXT NOT NULL, '
                           "record_key TEXT NOT NULL, position BIGINT NOT NULL, "
                           "payload TEXT NOT NULL, PRIMARY KEY (collection, record_key))")
        connection.execute(f'INSERT INTO "{namespace}_record_meta" VALUES (1, 1, 0)')
        for row in _v1_rows():
            connection.execute(f'INSERT INTO "{namespace}_record" VALUES (%s, %s, %s, %s)', row)


@pytest.mark.parametrize("spec", [spec.param() for spec in adapters.NAMESPACED])
def test_a_populated_v1_schema_migrates_and_its_records_stay_readable(tmp_path, spec):
    """Migration and legacy read: a v1 store opens, migrates once and reads its records."""
    from uuid import uuid4

    namespace = f"legacy_{uuid4().hex[:8]}"
    writer = _write_v1_postgres if spec is adapters.POSTGRES else _write_v1_sqlite
    writer(tmp_path, namespace)
    opener = adapters.namespace_opener(spec, tmp_path, namespace)
    for _ in range(2):                           # the second open finds nothing to migrate
        store = opener()
        try:
            assert store.entity("demo", "legacy") == Entity(
                id="legacy", entity_type="demo", state="kept", attributes={"from": "v1"},
                version=3)
            assert store.committed_tick(owner_id="organization-a") == 9
            with store.transaction() as uow:
                uow.set_committed_tick(10, owner_id="organization-b")
        finally:
            adapters.close(store)
    reopened = opener()
    try:
        assert reopened.committed_tick(owner_id="organization-b") == 10
        assert reopened.entity("demo", "legacy") is not None
    finally:
        adapters.close(reopened)


@pytest.mark.parametrize("spec", [spec.param() for spec in adapters.DURABLE])
def test_a_future_schema_is_refused_without_mutation(tmp_path, spec):
    """A store stamped by a newer release is refused, and the refusal changes nothing (#994).

    Files keep their bytes and tables; a PostgreSQL namespace keeps its tables, row
    counts and version row.
    """
    from tests.support import future_schema_stores as future

    if spec is adapters.POSTGRES:
        target = future.postgres_namespace()
        opener = adapters.namespace_opener(spec, tmp_path, target)
    else:
        target = tmp_path
        opener = spec.open(tmp_path)
    try:
        future.STAMP[spec.name](target)
        before = future.OBSERVE[spec.name](target)
        if spec is adapters.DUCKDB:
            assert "sose.duckdb.wal" in before[1]      # the stamp is still in a pending WAL
        with pytest.raises(RuntimeError, match="schema"):
            opener()
        assert future.OBSERVE[spec.name](target) == before
    finally:
        if spec is adapters.POSTGRES:
            future.drop_postgres(target)


@pytest.mark.parametrize("spec", [adapters.DUCKDB.param(), adapters.DUCKLAKE.param()])
def test_a_second_open_while_the_first_is_open_behaves_as_before(tmp_path, spec):
    """The read-only schema check must not break an open store (#994).

    DuckDB refuses a read-only connection to a file this process holds read-write;
    a second ``DuckDBPersistence`` on that file still opens and sees the first's
    commits. DuckLake allows one attach per catalog: the second open still fails on
    the adapter's own ATTACH, not on the schema check.
    """
    opener = spec.open(tmp_path)
    first = opener()
    try:
        with first.transaction() as uow:
            uow.set_committed_tick(3, owner_id="organization-a")
        if spec is adapters.DUCKDB:
            second = opener()
            try:
                assert second.committed_tick(owner_id="organization-a") == 3
            finally:
                adapters.close(second)
        else:
            import duckdb

            with pytest.raises(duckdb.Error, match="__ducklake_metadata_sose_ducklake"):
                opener()
    finally:
        adapters.close(first)
