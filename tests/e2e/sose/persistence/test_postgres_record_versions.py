"""PostgreSQL codec and auxiliary-table versions (#993)."""

from __future__ import annotations

import os
from datetime import timedelta
from uuid import uuid4

import psycopg
import pytest

from sose.composition.resource_intents import IntentResourceCoordinator
from sose.core.resource_identity import ResourcePoolContract
from sose.domain.postgres import PostgresDomainWarehouse
from sose.persistence.codec import CODEC_VERSION
from sose.persistence.postgres import PostgresPersistence

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
pytestmark = pytest.mark.skipif(not DSN, reason="SOSE_TEST_POSTGRES_DSN is required")
OWNER = "pg-record-versions"
ADAPTER_ROWS = [("codec", CODEC_VERSION), ("recovery_owner", 1), ("writer_scope", 1)]


def _ns() -> str:
    return f"versions_{uuid4().hex[:12]}"


def _query(sql: str, params=()):
    assert DSN is not None
    with psycopg.connect(DSN, autocommit=True) as connection:
        cursor = connection.execute(sql, params)
        return cursor.fetchall() if cursor.description is not None else None


def _versions(ns: str):
    return _query(f'SELECT component, version FROM "{ns}_record_version" ORDER BY component')


def _write_tick(persistence) -> None:
    with persistence.transaction(owner_id=OWNER) as uow:
        uow.set_committed_tick(7, owner_id=OWNER)
        uow.commit()


def test_create_stamps_and_round_trips():
    ns = _ns()
    with PostgresPersistence(DSN, namespace=ns) as persistence:
        _write_tick(persistence)
    assert _versions(ns) == ADAPTER_ROWS
    assert _query(f'SELECT schema_version FROM "{ns}_record_meta"') == [(3,)]
    with PostgresPersistence(DSN, namespace=ns) as persistence:
        assert persistence.committed_tick(owner_id=OWNER) == 7
    assert _versions(ns) == ADAPTER_ROWS


def test_schema_2_namespace_migrates_and_keeps_records():
    ns = _ns()
    with PostgresPersistence(DSN, namespace=ns) as persistence:
        _write_tick(persistence)
    _query(f'DROP TABLE "{ns}_record_version"')
    _query(f'UPDATE "{ns}_record_meta" SET schema_version = 2')
    records = _query(f'SELECT * FROM "{ns}_record" ORDER BY collection, record_key')

    with PostgresPersistence(DSN, namespace=ns) as persistence:
        assert persistence.committed_tick(owner_id=OWNER) == 7
    assert _versions(ns) == ADAPTER_ROWS
    assert _query(f'SELECT schema_version FROM "{ns}_record_meta"') == [(3,)]
    assert _query(f'SELECT * FROM "{ns}_record" ORDER BY collection, record_key') == records


@pytest.mark.parametrize(
    ("component", "version", "message"),
    [
        ("codec", CODEC_VERSION + 1, "codec version is newer"),
        ("resource_ledger", 2, "resource_ledger version is newer"),
        ("later_table", 1, "unknown PostgresPersistence versioned component"),
    ],
)
@pytest.mark.parametrize("missing_row", [False, True], ids=["fast-path", "locked-path"])
def test_future_version_is_refused_without_mutation(component, version, message, missing_row):
    ns = _ns()
    with PostgresPersistence(DSN, namespace=ns) as persistence:
        _write_tick(persistence)
    _query(
        f'INSERT INTO "{ns}_record_version" VALUES (%s, %s) '
        "ON CONFLICT (component) DO UPDATE SET version = EXCLUDED.version",
        (component, version),
    )
    if missing_row:  # a missing row skips the fast path and takes the locked bootstrap
        _query(f"DELETE FROM \"{ns}_record_version\" WHERE component = 'writer_scope'")
    before = _versions(ns), _query(f'SELECT * FROM "{ns}_record_meta"')

    with pytest.raises(RuntimeError, match=message):
        PostgresPersistence(DSN, namespace=ns)
    assert (_versions(ns), _query(f'SELECT * FROM "{ns}_record_meta"')) == before


def test_resource_ledger_and_intents_stamp_their_versions():
    ns = _ns()
    pool = ResourcePoolContract(
        resource_type="courier", pool_id="versions", scope="shared", capacity=1
    )
    slot = timedelta(minutes=5)
    with PostgresPersistence(DSN, namespace=ns) as persistence:
        IntentResourceCoordinator(
            persistence, {"composition.deliver_shipment": pool}, slot_duration=slot, retry_delay=slot
        )
    assert _versions(ns) == sorted(
        [*ADAPTER_ROWS, ("resource_intents", 1), ("resource_ledger", 1)]
    )
    with PostgresPersistence(DSN, namespace=ns) as persistence:
        IntentResourceCoordinator(
            persistence, {"composition.deliver_shipment": pool}, slot_duration=slot, retry_delay=slot
        )
    assert len(_versions(ns)) == 5


def test_postgres_domain_warehouse_stamps_and_refuses_future_codec():
    ns = f"domain_{uuid4().hex[:12]}"
    PostgresDomainWarehouse(DSN, namespace=ns).close()
    expected = [("codec", CODEC_VERSION), ("domain_store", 1)]
    rows = f'SELECT component, version FROM "{ns}_version" ORDER BY component'
    assert _query(rows) == expected

    _query(f'DROP TABLE "{ns}_version"')  # a warehouse written before #993
    PostgresDomainWarehouse(DSN, namespace=ns).close()
    assert _query(rows) == expected

    _query(f"UPDATE \"{ns}_version\" SET version = 9 WHERE component = 'codec'")
    with pytest.raises(RuntimeError, match="PostgresDomainWarehouse codec version is newer"):
        PostgresDomainWarehouse(DSN, namespace=ns)
    assert _query(rows) == [("codec", 9), ("domain_store", 1)]
