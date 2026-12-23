"""ClickHouse ``concurrent_writers`` against a real server (#952).

The registry declares ``concurrent_writers=True`` for ``clickhouse``. For this
adapter it means concurrent append-only snapshot inserts, not transactional
writers: each ``ClickHousePersistence`` keeps its own in-memory runtime, and every
commit appends one complete snapshot of that runtime under a fresh ``snapshot_id``.
ClickHouse is written for analytics and never read back by SOSE.

So the guarantee tested here is: several writers (independent handles, each with
its own client) committing at the same time lose no snapshot, and every snapshot
in the table is exactly the state one writer had after one of its commits: whole,
not mixed with another writer's rows, not duplicated.

Creating the table is not part of the guarantee, so the handles are opened one
after the other; only the commits run concurrently.

Needs ``SOSE_TEST_CLICKHOUSE_HOST`` (HTTP port 8123) and the ``clickhouse`` extra;
the ``clickhouse concurrent writers`` CI job provides both.
"""
from __future__ import annotations

import os
from collections import Counter
from threading import Barrier, Thread
from uuid import uuid4

import pytest

from sose.domain.entity import Entity
from sose.persistence.records import state_to_records

HOST = os.environ.get("SOSE_TEST_CLICKHOUSE_HOST")

pytestmark = pytest.mark.skipif(
    not HOST, reason="SOSE_TEST_CLICKHOUSE_HOST is required for ClickHouse integration tests"
)

WRITERS = 6
COMMITS = 8


def _snapshot(store) -> frozenset[tuple[str, str, int, str]]:
    return frozenset((record.collection, record.key, record.position, record.payload)
                     for record in state_to_records(store._state).values())


def test_concurrent_writers_append_every_snapshot_whole_and_unmixed():
    import clickhouse_connect

    from sose.persistence.clickhouse import ClickHousePersistence

    assert HOST is not None
    table = f"sose_concurrent_{uuid4().hex[:12]}"
    stores = {f"writer-{index}": ClickHousePersistence(host=HOST, table=table)
              for index in range(WRITERS)}
    start = Barrier(WRITERS)
    expected: dict[str, list[frozenset]] = {}
    errors: list[BaseException] = []

    def write(name: str, store) -> None:
        committed = []
        try:
            start.wait(timeout=30)
            for commit in range(COMMITS):
                with store.transaction() as uow:
                    uow.save_entity(Entity(id=f"{name}-{commit}", entity_type="clickhouse_writer",
                                           state="committed", version=1,
                                           attributes={"writer": name, "commit": commit}))
                    uow.set_committed_tick(commit, owner_id=name)
                committed.append(_snapshot(store))
        except BaseException as exc:  # pragma: no cover - surfaced below
            errors.append(exc)
        expected[name] = committed

    threads = [Thread(target=write, args=item) for item in stores.items()]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=120)
    client = clickhouse_connect.get_client(host=HOST)
    try:
        assert not errors, errors
        assert not any(thread.is_alive() for thread in threads)
        rows = client.query(
            f"SELECT snapshot_id, collection, record_key, position, payload FROM {table}"
        ).result_rows
        grouped: dict[str, list[tuple[str, str, int, str]]] = {}
        for snapshot_id, collection, key, position, payload in rows:
            grouped.setdefault(snapshot_id, []).append((collection, key, int(position), payload))
        stored = Counter(frozenset(records) for records in grouped.values())
        # No row is repeated inside a snapshot.
        assert all(len(set(records)) == len(records) for records in grouped.values())
        wanted = Counter(snapshot for name in stores for snapshot in expected[name])
        assert sum(wanted.values()) == WRITERS * COMMITS
        assert len(wanted) == WRITERS * COMMITS          # every committed state differs
        # Every commit of every writer is stored exactly once, as that writer's state.
        assert stored == wanted
    finally:
        for store in stores.values():
            store.close()
        client.command(f"DROP TABLE IF EXISTS {table}")
        client.close()
