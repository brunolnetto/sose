"""#710: durable, immutable series versions on memory, SQLite and PostgreSQL stores."""
from __future__ import annotations

import os
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from sose.domain.registry import DomainRegistry
from sose.exogenous import (
    SERIES_TYPE,
    ExogenousConflictError,
    build_document,
    get,
    latest,
    record,
    register_exogenous_types,
    to_json,
    version_id,
    versions,
)
from sose.persistence.memory import MemoryPersistence
from sose.persistence.sqlite import SQLitePersistence
from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence
from tests.support.exogenous_series import PROVENANCE, market, market_share, series_data

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
NEEDS_POSTGRES = pytest.mark.skipif(not DSN, reason="SOSE_TEST_POSTGRES_DSN required")
AT = datetime(2026, 4, 3, tzinfo=UTC)
V2_POINTS = [{"period": "2026-01", "value": 400_000}, {"period": "2026-02", "value": 450_000},
             {"period": "2026-03", "value": 500_000}]
V2_PROVENANCE = {**PROVENANCE, "as_of": "2026-04-15", "ingested_on": "2026-04-16"}


def market_v2(**changes):
    return market(version=2, points=V2_POINTS, provenance=V2_PROVENANCE, **changes)


@pytest.fixture(params=["memory", "sqlite", "sqlite-incremental",
                        pytest.param("postgres", marks=NEEDS_POSTGRES)])
def opener(request, tmp_path):
    """A function that opens the same durable store again (a restart)."""
    opened = []
    memory = MemoryPersistence()
    namespace = f"exo_{uuid4().hex[:12]}"

    def open_store():
        if request.param == "memory":
            return memory
        if request.param == "sqlite":
            store = SQLitePersistence(tmp_path / "exo.db")
        elif request.param == "sqlite-incremental":
            store = SQLiteIncrementalPersistence(tmp_path / "exo-inc.sqlite3")
        else:
            from sose.persistence.postgres import PostgresPersistence

            store = PostgresPersistence(DSN, namespace=namespace)
        opened.append(store)
        return store

    yield open_store
    for store in opened:
        close = getattr(store, "close", None)
        if close is not None:
            close()


def _record(store, series, owner="org-1"):
    with store.transaction(owner_id=owner) as uow:
        return record(uow, series, owner_id=owner, at=AT)


def test_versions_survive_restart_and_replay_to_the_same_document(opener):
    writer = opener()
    _record(writer, market())
    _record(writer, market_v2())
    expected = to_json(build_document([market(), market_v2()], [market_share()]))

    store = opener()
    assert get(store, owner_id="org-1", name="br.retail.market_size", version=1) == market()
    assert versions(store, owner_id="org-1", name="br.retail.market_size") == (market(),
                                                                              market_v2())
    assert latest(store, owner_id="org-1", name="br.retail.market_size") == market_v2()
    pinned = get(store, owner_id="org-1", name="br.retail.market_size", version=1)
    replayed = to_json(build_document(versions(store, owner_id="org-1",
                                               name="br.retail.market_size"),
                                      [market_share(pinned)]))
    assert replayed == expected
    entity = store.entity(SERIES_TYPE, version_id("org-1", "br.retail.market_size", 1))
    assert entity.state == "recorded" and entity.attributes["series"] == market().to_dict()


def test_rerecording_the_same_version_is_idempotent(opener):
    store = opener()
    assert _record(store, market()) == market()
    assert _record(opener(), market()) == market()
    assert len([e for e in opener().entities() if e.entity_type == SERIES_TYPE]) == 1


def test_a_recorded_version_cannot_be_changed_retroactively(opener):
    store = opener()
    _record(store, market())
    changed = market(points=V2_POINTS)
    with pytest.raises(ExogenousConflictError, match="other content"):
        _record(store, changed)
    assert get(opener(), owner_id="org-1", name="br.retail.market_size", version=1) == market()


def test_versions_are_consecutive_and_keep_their_identity(opener):
    store = opener()
    with pytest.raises(ExogenousConflictError, match="v1 must be recorded before v2"):
        _record(store, market_v2())
    _record(store, market())
    with pytest.raises(ExogenousConflictError, match="new series"):
        _record(store, market_v2(unit="money:USD"))
    with pytest.raises(ExogenousConflictError, match="new series"):
        _record(store, market_v2(dimensions={"region": "BR"}))
    early = {**V2_PROVENANCE, "as_of": "2026-04-01", "ingested_on": "2026-04-02"}
    with pytest.raises(ExogenousConflictError, match="ingested before"):
        _record(store, market(version=2, points=V2_POINTS, provenance=early))
    assert latest(opener(), owner_id="org-1", name="br.retail.market_size") == market()


def test_owners_and_names_are_isolated(opener):
    store = opener()
    _record(store, market(), owner="org-1")
    _record(store, market(**series_data(name="br.retail.other")), owner="org-1")
    assert get(store, owner_id="org-2", name="br.retail.market_size", version=1) is None
    assert latest(store, owner_id="org-2", name="br.retail.market_size") is None
    assert [s.name for s in versions(store, owner_id="org-1", name="br.retail.other")] == [
        "br.retail.other"]


def test_owner_is_required():
    with pytest.raises(ExogenousConflictError, match="owner_id"):
        _record(MemoryPersistence(), market(), owner=" ")


def test_reads_inside_the_unit_of_work_see_uncommitted_versions():
    store = MemoryPersistence()
    with store.transaction(owner_id="org-1") as uow:
        record(uow, market(), owner_id="org-1", at=AT)
        assert get(uow, owner_id="org-1", name="br.retail.market_size", version=1) == market()


def test_entity_type_registration_is_idempotent():
    registry = DomainRegistry()
    register_exogenous_types(registry)
    register_exogenous_types(registry)
    assert registry.supports(SERIES_TYPE)
