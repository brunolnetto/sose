"""Openers for every persistence adapter the shared conformance suites run against (#907).

One ``AdapterSpec`` per registered adapter that can run offline:

- ``open`` builds an opener bound to one durable location: each call returns a new
  handle on the same store (a new process, as far as the adapter can tell);
- ``commit_write`` names the adapter method that performs the durable write of a
  commit, so a suite can simulate a crash after that write and before the commit;
- ``torn_tail`` marks an append-only journal, whose crash leaves a torn last line
  rather than an open database transaction.

``ducklake`` runs only where its DuckDB extension is already installed: DuckDB
downloads it at first use, and these tests never touch the network. The ``ducklake
conformance`` CI job installs a pinned, checksummed copy first and sets
``SOSE_TEST_DUCKLAKE_REQUIRED=1``, so there a missing extension fails instead of
skipping. ``clickhouse`` (a remote server) cannot run here;
``docs/architecture/persistence-capability-matrix.v1.json`` records its cells.
"""
from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

import pytest

from sose.persistence.memory import MemoryPersistence

POSTGRES_DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
DUCKLAKE_REQUIRED = os.environ.get("SOSE_TEST_DUCKLAKE_REQUIRED") == "1"


def ducklake_extension_installed() -> bool:
    """Whether DuckDB can load ``ducklake`` without a download (no network access)."""
    try:
        import duckdb
    except ImportError:         # pragma: no cover - duckdb is a dev dependency
        return False
    with duckdb.connect(":memory:") as connection:
        row = connection.execute(
            "SELECT installed FROM duckdb_extensions() WHERE extension_name = 'ducklake'"
        ).fetchone()
    return bool(row and row[0])


class SimulatedCrash(RuntimeError):
    """Raised after an adapter's durable write and before its commit."""


Opener = Callable[[], object]


@dataclass(frozen=True, slots=True)
class AdapterSpec:
    name: str
    open: Callable[[Path], Opener]
    durable: bool
    commit_write: str | None = None
    torn_tail: bool = False
    namespaced: bool = False
    needs_postgres: bool = False
    needs_ducklake: bool = False

    def param(self):
        marks = ()
        if self.needs_postgres:
            marks = (pytest.mark.skipif(not POSTGRES_DSN,
                                        reason="SOSE_TEST_POSTGRES_DSN required"),)
        if self.needs_ducklake and not DUCKLAKE_REQUIRED:
            marks = (pytest.mark.skipif(
                not ducklake_extension_installed(),
                reason="DuckLake extension not installed (SOSE_TEST_DUCKLAKE_REQUIRED unset)"),)
        return pytest.param(self, id=self.name, marks=marks)


def _memory(_location: Path) -> Opener:
    store = MemoryPersistence()
    return lambda: store


def _sqlite(location: Path) -> Opener:
    from sose.persistence.sqlite import SQLitePersistence

    return lambda: SQLitePersistence(location / "sose.sqlite3")


def _sqlite_incremental(location: Path, namespace: str = "sose") -> Opener:
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    return lambda: SQLiteIncrementalPersistence(location / "sose.sqlite3", namespace=namespace)


def _jsonl(location: Path) -> Opener:
    from sose.persistence.jsonl_journal import JSONLJournalPersistence

    return lambda: JSONLJournalPersistence(location / "sose.jsonl")


def _duckdb(location: Path) -> Opener:
    from sose.persistence.duckdb import DuckDBPersistence

    return lambda: DuckDBPersistence(location / "sose.duckdb")


def _ducklake(location: Path) -> Opener:
    from sose.persistence.ducklake import DuckLakePersistence

    return lambda: DuckLakePersistence(location / "sose.ducklake",
                                       data_path=location / "sose-ducklake-data")


def _postgres(location: Path, namespace: str | None = None) -> Opener:
    from sose.persistence.postgres import PostgresPersistence

    chosen = namespace or f"conf_{uuid4().hex[:12]}"
    return lambda: PostgresPersistence(POSTGRES_DSN, namespace=chosen)


MEMORY = AdapterSpec("memory", _memory, durable=False)
SQLITE = AdapterSpec("sqlite", _sqlite, durable=True, commit_write="_write_state")
SQLITE_INCREMENTAL = AdapterSpec("sqlite_incremental", _sqlite_incremental, durable=True,
                                 commit_write="_apply_changes", namespaced=True)
JSONL = AdapterSpec("jsonl", _jsonl, durable=True, commit_write="_append_transaction",
                    torn_tail=True)
DUCKDB = AdapterSpec("duckdb", _duckdb, durable=True, commit_write="_apply_changes")
DUCKLAKE = AdapterSpec("ducklake", _ducklake, durable=True, commit_write="_apply_changes",
                       needs_ducklake=True)
POSTGRES = AdapterSpec("postgres", _postgres, durable=True, commit_write="_apply_changes",
                       namespaced=True, needs_postgres=True)

ALL = (MEMORY, SQLITE, SQLITE_INCREMENTAL, JSONL, DUCKDB, DUCKLAKE, POSTGRES)
DURABLE = tuple(spec for spec in ALL if spec.durable)
NAMESPACED = tuple(spec for spec in ALL if spec.namespaced)
NOT_RUNNABLE_OFFLINE = {
    "clickhouse": ("needs a ClickHouse server; its concurrent writers test runs in the "
                   "clickhouse CI job (tests/e2e/sose/persistence/"
                   "test_clickhouse_concurrent_writers.py)"),
}


def namespace_opener(spec: AdapterSpec, location: Path, namespace: str) -> Opener:
    """An opener for ``namespace`` of the database at ``location`` (namespaced adapters)."""
    if spec is SQLITE_INCREMENTAL:
        return _sqlite_incremental(location, namespace)
    if spec is POSTGRES:
        return _postgres(location, namespace)
    raise ValueError(f"{spec.name} has no namespaces")


def close(store) -> None:
    closer = getattr(store, "close", None)
    if callable(closer):
        closer()


@contextmanager
def crash_after_durable_write(spec: AdapterSpec, store) -> Iterator[None]:
    """Make the next commit of ``store`` that writes records die after its durable write.

    A database adapter has written every record inside its open transaction; a
    journal has written all but the end of its line. Either way the process dies
    before the commit is acknowledged.
    """
    assert spec.commit_write is not None
    original = getattr(store, spec.commit_write)

    def crashing(*args, **kwargs):
        if spec.torn_tail:
            path = Path(store.path)
            size_before = path.stat().st_size if path.exists() else 0
            original(*args, **kwargs)
            data = path.read_bytes()
            if len(data) == size_before:
                # A scope with no changes (an Engine tick's nested read of the due
                # schedule) appends nothing: tearing now would cut a committed line.
                return
            path.write_bytes(data[: len(data) - 7])      # the last bytes never hit the disk
            raise SimulatedCrash("process died before the commit was acknowledged")
        written = original(*args, **kwargs)
        if written == 0:
            # ``_apply_changes`` reports how many records it wrote: a scope with no
            # changes (a tick's nested read) is not the write the crash targets.
            return written
        raise SimulatedCrash("process died before the commit was acknowledged")

    setattr(store, spec.commit_write, crashing)
    try:
        yield
    finally:
        delattr(store, spec.commit_write)
