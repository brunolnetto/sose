"""#842 finding 5: ``SQLitePersistence`` reuses its state until another connection commits.

The snapshot adapter used to reload and decode the whole state row on every read.
It now checks ``PRAGMA data_version`` first. These tests pin the cases that make
the cache safe: a commit by another instance or another process is always seen,
the adapter's own commits are served from memory, a failed transaction or a
replaced state object forces a reload, and read snapshots stay isolated.
"""
from __future__ import annotations

import subprocess
import sys
import textwrap
from datetime import UTC, datetime

import pytest

from sose.domain.entity import Entity
from sose.persistence.memory import _State
from sose.persistence.sqlite import SQLitePersistence

NOW = datetime(2026, 12, 6, 12, tzinfo=UTC)


def _entity(entity_id: str, updates: int = 0) -> Entity:
    return Entity(
        id=entity_id, entity_type="benchmark", state="ready",
        attributes={"updates": updates}, created_at=NOW, updated_at=NOW, version=1,
    )


def _save(store: SQLitePersistence, entity_id: str, updates: int) -> None:
    with store.transaction() as uow:
        uow.save_entity(_entity(entity_id, updates))


def _updates(store: SQLitePersistence, entity_id: str) -> int | None:
    entity = store.entity("benchmark", entity_id)
    return None if entity is None else entity.attributes["updates"]


@pytest.fixture
def stores(tmp_path):
    path = tmp_path / "store.sqlite3"
    reader, writer = SQLitePersistence(path), SQLitePersistence(path)
    loads = []
    original = reader._load_state_from_db

    def counting_load():
        loads.append(1)
        return original()

    reader._load_state_from_db = counting_load
    try:
        yield path, reader, writer, loads
    finally:
        reader.close()
        writer.close()


def test_warm_reads_do_not_reload_and_foreign_commits_are_seen(stores):
    _, reader, writer, loads = stores
    _save(writer, "a", 1)
    assert _updates(reader, "a") == 1
    assert len(loads) == 1
    for _ in range(5):
        assert _updates(reader, "a") == 1
    assert len(loads) == 1, "a warm read reloaded the whole state"

    _save(writer, "a", 2)
    assert _updates(reader, "a") == 2
    assert len(loads) == 2


def test_a_commit_from_another_process_is_seen(stores):
    path, reader, _, loads = stores
    assert _updates(reader, "remote") is None
    script = textwrap.dedent(f"""
        from datetime import UTC, datetime
        from sose.domain.entity import Entity
        from sose.persistence.sqlite import SQLitePersistence
        store = SQLitePersistence({str(path)!r})
        with store.transaction() as uow:
            uow.save_entity(Entity(
                id="remote", entity_type="benchmark", state="ready",
                attributes={{"updates": 7}}, created_at=datetime(2026, 12, 6, tzinfo=UTC),
            ))
        store.close()
    """)
    count = len(loads)
    subprocess.run([sys.executable, "-c", script], check=True)
    assert _updates(reader, "remote") == 7
    assert len(loads) == count + 1


def test_own_commits_are_served_from_memory_and_later_foreign_commits_still_seen(stores):
    _, reader, writer, loads = stores
    _save(reader, "own", 1)
    count = len(loads)
    assert _updates(reader, "own") == 1
    assert len(loads) == count, "the adapter reloaded its own commit"
    # A foreign commit right after ours must invalidate the cached post-commit state.
    _save(writer, "own", 2)
    assert _updates(reader, "own") == 2
    _save(reader, "own", 3)
    assert _updates(writer, "own") == 3


def test_a_failed_transaction_and_a_replaced_state_force_a_reload(stores):
    _, reader, writer, loads = stores
    _save(writer, "a", 1)
    assert _updates(reader, "a") == 1
    with pytest.raises(RuntimeError), reader.transaction() as uow:
        uow.save_entity(_entity("staged", 9))
        raise RuntimeError("roll back")
    assert _updates(reader, "staged") is None
    assert _updates(reader, "a") == 1

    count = len(loads)
    reader._state = _State()  # any assignment the cache did not make
    assert _updates(reader, "a") == 1
    assert len(loads) == count + 1


def test_read_snapshots_stay_isolated_from_later_commits(stores):
    _, reader, writer, _ = stores
    _save(writer, "a", 1)
    assert _updates(reader, "a") == 1
    with reader.read_snapshot() as snapshot:
        _save(writer, "a", 2)
        assert snapshot.entity("benchmark", "a").attributes["updates"] == 1
    assert _updates(reader, "a") == 2


def test_a_boundary_snapshot_does_not_leave_a_stale_cache(stores):
    _, reader, writer, _ = stores
    _save(writer, "a", 1)
    assert _updates(reader, "a") == 1
    _save(writer, "a", 2)
    reader.boundary_protocol_snapshot()
    _save(writer, "a", 3)
    assert _updates(reader, "a") == 3
