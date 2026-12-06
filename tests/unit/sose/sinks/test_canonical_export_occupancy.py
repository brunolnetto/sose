"""#838: the resource occupancy history and its ``resource_occupancy`` datasets.

Gaps 1 and 2 of #838 (TRD-0008 section 3.4): the queue deleted a demand at its
grant and a reservation at its release, so neither a granted request's wait nor a
closed occupancy could be exported. ``ResourceOccupancy`` keeps both for
owner-stamped grants. Each test pins one guardrail: the release time is the
effective release, never an intent; a retry, rebuild or restart adds no row and
exports the same bytes on memory, SQLite and PostgreSQL; owners are never
collapsed; an unstamped queue persists nothing new.
"""
from __future__ import annotations

import json
import os
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest

from sose.backends.simpy import SimPyBackend
from sose.core.resource_history import record_grant, record_release
from sose.core.resources import DurableResourceManager
from sose.core.runtime import (
    ResourceDefinition,
    ResourceDemand,
    ResourceOccupancy,
    ResourceReleaseIntent,
    ResourceReservation,
    occupancy_id_for,
)
from sose.export import ExportContractError, parse_manifest, validate_dataset_file
from sose.persistence.memory import MemoryPersistence
from sose.sinks.canonical_export import export_run
from sose.sinks.canonical_export.occupancy_datasets import COLUMNS
from sose.sinks.canonical_export.resource_datasets import reservation_id_for
from tests.support.canonical_export import OWNER, T0, Store, state

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
DOCK = ResourceDefinition("dock", capacity=1)
GRANT_B = T0 + timedelta(minutes=10)
RELEASE_B = T0 + timedelta(minutes=20)


def _memory(tmp_path):
    store = MemoryPersistence()
    return lambda: store


def _sqlite(tmp_path):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    path = tmp_path / "occupancy.sqlite3"
    return lambda: SQLiteIncrementalPersistence(path)


def _postgres(tmp_path):
    from sose.persistence.postgres import PostgresPersistence

    namespace = f"occ_{uuid4().hex[:12]}"
    return lambda: PostgresPersistence(DSN, namespace=namespace)


BACKENDS = [
    pytest.param(_memory, id="memory"),
    pytest.param(_sqlite, id="sqlite"),
    pytest.param(_postgres, id="postgres",
                 marks=pytest.mark.skipif(not DSN, reason="SOSE_TEST_POSTGRES_DSN required")),
]


def _close(store):
    close = getattr(store, "close", None)
    if callable(close) and not isinstance(store, MemoryPersistence):
        close()


def _prepare(store, *owners):
    with store.transaction() as uow:
        uow.save_resource_definition(DOCK)
        for owner in owners or (OWNER,):
            uow.save_job_state(state(owner))
    return store


def _manager(store, owner=OWNER):
    backend = SimPyBackend(origin=T0)
    manager = DurableResourceManager(store, owner_id=owner)
    manager.rebuild_backend(backend)
    return manager, backend


def _request(manager, backend, request_id, priority):
    return manager.ensure_requested(backend, resource_name="dock", request_id=request_id,
                                    requested_at=T0, priority=priority)


def _intent(reservation, at):
    return ResourceReleaseIntent(intent_id=f"release:{reservation.reservation_id}",
                                 reservation_id=reservation.reservation_id,
                                 resource_name=reservation.resource_name, requested_at=at,
                                 owner_id=reservation.owner_id)


def _export(store, root, *, job_id=OWNER):
    result = export_run(store, store, job_id=job_id, root=root)
    manifest = parse_manifest(json.loads((result.path / "manifest.json").read_text("utf-8")))
    rows = {entry.schema.name: validate_dataset_file(
        entry, (result.path / entry.path).read_bytes(), run=manifest.run.run_id,
    ) for entry in manifest.datasets}
    files = {p.name: p.read_bytes() for p in result.path.iterdir()}
    return rows, files


def _granted_then_waiting(store):
    """``a`` is granted at T0 and released at GRANT_B, which grants the waiting ``b``."""
    manager, backend = _manager(store)
    held = _request(manager, backend, "a", priority=5)
    assert _request(manager, backend, "b", priority=7) is None
    backend.run_until(GRANT_B)
    manager.release(backend, held.reservation_id)
    backend.run_until(GRANT_B)
    return manager, backend


def _by_request(rows):
    return {row["request_id"]: row for row in rows["resource_occupancy.dock"]}


def test_closed_occupancy_and_the_wait_of_a_granted_request_are_exported(tmp_path):
    store = _prepare(MemoryPersistence())
    _granted_then_waiting(store)
    rows, _ = _export(store, tmp_path)
    occupancy = _by_request(rows)
    released, held = occupancy["a"], occupancy["b"]
    assert (released["phase"], released["acquired_at"], released["released_at"]) == (
        "released", T0.isoformat(), GRANT_B.isoformat())
    assert released["interval_end"] == released["released_at"]
    assert (released["requested_at"], released["priority"]) == (T0.isoformat(), 5)
    # The granted request keeps its request time and priority: its wait is derivable.
    assert (held["phase"], held["requested_at"], held["acquired_at"]) == (
        "occupying", T0.isoformat(), GRANT_B.isoformat())
    assert (held["priority"], held["released_at"], held["interval_end"]) == (7, None, None)
    assert held["interval_start"] == held["acquired_at"]
    assert held["reservation_id"] == reservation_id_for("dock", "b")
    # resource_interval still shows the queue at the cut only: the held request.
    (interval,) = rows["resource_interval.dock"]
    assert (interval["request_id"], interval["interval_end"]) == ("b", None)


def _rows_only(rows):
    """Rows without ``run_id`` and ``batch_id``, which name the store's namespace."""
    return {name: [{k: v for k, v in row.items() if k not in {"run_id", "batch_id"}}
                   for row in items] for name, items in rows.items()}


def _fresh(factory, tmp_path, name):
    location = tmp_path / name
    location.mkdir()
    return factory(location)


@pytest.mark.parametrize("factory", BACKENDS)
def test_retry_restart_and_recovery_export_the_same_bytes(tmp_path, factory):
    """An interrupted release that recovery finishes exports what a live release does."""
    open_store = _fresh(factory, tmp_path, "store")
    live = _prepare(open_store())
    manager, backend = _granted_then_waiting(live)
    before = _export(live, tmp_path / "before")
    _request(manager, backend, "b", 7)                        # a retried request adds nothing
    _manager(live)                                            # nor does a rebuilt backend
    assert _export(live, tmp_path / "retried") == before
    # The worker dies after committing b's release intent, before the release.
    (held,) = live.resource_reservations()
    with live.transaction() as uow:
        uow.save_resource_release_intent(_intent(held, RELEASE_B))
        uow.save_job_state(replace(state(), next_tick=4))
    interrupted, _ = _export(live, tmp_path / "interrupted")
    assert _by_request(interrupted)["b"]["released_at"] is None     # an intent is no release
    assert _by_request(interrupted)["b"]["phase"] == "occupying"
    _close(live)
    restarted = open_store()                                  # a new process, same store
    _manager(restarted)                                       # recovery finishes the release
    _manager(restarted)                                       # a second rebuild changes nothing
    with restarted.transaction() as uow:
        uow.save_job_state(replace(state(), next_tick=5))
    recovered = _export(restarted, tmp_path / "recovered")
    assert _export(restarted, tmp_path / "recovered") == recovered     # re-export: no-op
    assert _by_request(recovered[0])["b"]["released_at"] == RELEASE_B.isoformat()
    _close(restarted)
    # A live release of b at the same logical time writes the same history.
    other = _prepare(_fresh(factory, tmp_path, "other")())
    _granted_then_waiting(other)
    other_manager, other_backend = _manager(other)
    other_backend.run_until(RELEASE_B)
    other_manager.release(other_backend, reservation_id_for("dock", "b"))
    with other.transaction() as uow:
        uow.save_job_state(replace(state(), next_tick=5))
    assert _rows_only(_export(other, tmp_path / "other")[0]) == _rows_only(recovered[0])
    _close(other)


@pytest.mark.parametrize("factory", BACKENDS)
def test_the_history_rows_are_the_same_on_every_backend(tmp_path, factory):
    memory = _prepare(MemoryPersistence())
    _granted_then_waiting(memory)
    expected, expected_files = _export(memory, tmp_path / "memory")
    open_store = _fresh(factory, tmp_path, "store")
    store = _prepare(open_store())
    _granted_then_waiting(store)
    _close(store)
    reopened = open_store()
    rows, files = _export(reopened, tmp_path / "backend")
    assert _rows_only(rows) == _rows_only(expected)
    if factory is not _postgres:                  # the same default namespace: same bytes
        assert files == expected_files
    _close(reopened)


def test_an_unstamped_queue_persists_no_history_and_exports_no_occupancy(tmp_path):
    store = _prepare(MemoryPersistence())
    backend = SimPyBackend(origin=T0)
    manager = DurableResourceManager(store)
    manager.rebuild_backend(backend)
    held = _request(manager, backend, "a", priority=1)
    manager.release(backend, held.reservation_id)
    assert store.resource_occupancies() == ()
    assert store._state.resource_occupancies == {}           # nothing for the #702 digest
    rows, _ = _export(store, tmp_path)
    assert not [name for name in rows if name.startswith("resource_occupancy.")]


def test_owners_are_never_collapsed(tmp_path):
    store = _prepare(MemoryPersistence(), OWNER, "job-b")
    mine, mine_backend = _manager(store)
    theirs, their_backend = _manager(store, owner="job-b")
    _request(mine, mine_backend, "a", priority=1)
    _request(theirs, their_backend, "x", priority=1)
    alone = _prepare(MemoryPersistence())
    _request(*_manager(alone), "a", priority=1)
    rows, files = _export(store, tmp_path / "mine")
    their_rows, _ = _export(store, tmp_path / "theirs", job_id="job-b")
    assert [row["request_id"] for row in rows["resource_occupancy.dock"]] == ["a"]
    assert [row["owner_id"] for row in their_rows["resource_occupancy.dock"]] == ["job-b"]
    # The other owner's history leaves this run's files byte-identical.
    assert _export(alone, tmp_path / "alone")[1] == files


def _occupancy(request_id, *, released_at=None, owner=OWNER, ordinal=1):
    reservation_id = reservation_id_for("dock", request_id)
    return ResourceOccupancy(
        occupancy_id=occupancy_id_for(reservation_id, ordinal), grant_ordinal=ordinal,
        reservation_id=reservation_id, request_id=request_id,
        resource_name="dock", owner_id=owner, sequence=1, acquired_at=T0,
        requested_at=T0, priority=1, released_at=released_at)


def _reservation(request_id, owner=OWNER):
    return ResourceReservation(reservation_id=reservation_id_for("dock", request_id),
                               request_id=request_id, resource_name="dock", acquired_at=T0,
                               sequence=1, owner_id=owner)


@pytest.mark.parametrize("families", [
    {"occupancies": [_occupancy("a")]},                                   # open, nothing held
    {"occupancies": [_occupancy("a"), _occupancy("a", ordinal=2)],
     "reservations": [_reservation("a")]},                                # held twice
])
def test_a_history_that_disagrees_with_the_queue_is_refused(tmp_path, families):
    store = Store(states=[state()], definitions=(DOCK,), **families)
    with pytest.raises(ExportContractError, match="disagree with the queue"):
        export_run(store, store, job_id=OWNER, root=tmp_path)


def test_another_owners_history_is_never_checked_or_exported(tmp_path):
    store = Store(states=[state()], definitions=(DOCK,),
                  occupancies=[_occupancy("x", owner="job-b")])
    rows, _ = _export(store, tmp_path)
    assert not [name for name in rows if name.startswith("resource_occupancy.")]


def test_the_history_is_recorded_once_and_closed_once():
    store = _prepare(MemoryPersistence())
    with store.transaction() as uow:
        uow.save_resource_reservation(_reservation("a"))
        uow.save_resource_occupancy(_occupancy("a"))
        uow.save_resource_occupancy(_occupancy("a"))                       # identical: no-op
        with pytest.raises(ValueError, match="already recorded"):
            uow.save_resource_occupancy(replace(_occupancy("a"), priority=9))
        uow.save_resource_occupancy(_occupancy("a", released_at=GRANT_B))  # closed once
        with pytest.raises(ValueError, match="already recorded"):
            uow.save_resource_occupancy(_occupancy("a", released_at=RELEASE_B))
        with pytest.raises(TypeError, match="ResourceOccupancy"):
            uow.save_resource_occupancy(_reservation("a"))
    (closed,) = store.resource_occupancies()
    assert closed.released_at == GRANT_B


@pytest.mark.parametrize(("changes", "match"), [
    ({"owner_id": ""}, "owner_id"),
    ({"grant_ordinal": 2}, "grant ordinal"),
    ({"grant_ordinal": True}, "grant ordinal"),
    ({"reservation_id": None}, "reservation_id"),
    ({"released_at": T0 - timedelta(seconds=1)}, "before its grant"),
])
def test_an_occupancy_record_is_validated(changes, match):
    with pytest.raises(ValueError, match=match):
        replace(_occupancy("a"), **changes)


def test_a_request_id_requested_again_after_its_release_is_a_new_grant(tmp_path):
    store = _prepare(MemoryPersistence())
    manager, backend = _manager(store)
    first = _request(manager, backend, "a", priority=1)
    backend.run_until(GRANT_B)
    manager.release(backend, first.reservation_id)
    again = _request(manager, backend, "a", priority=2)
    assert again.reservation_id == first.reservation_id
    rows, _ = _export(store, tmp_path)
    grants = sorted((row["grant_ordinal"], row["phase"], row["priority"], row["acquired_at"])
                    for row in rows["resource_occupancy.dock"])
    assert grants == [(1, "released", 1, T0.isoformat()),
                      (2, "occupying", 2, GRANT_B.isoformat())]
    assert {row["reservation_id"] for row in rows["resource_occupancy.dock"]} == {
        first.reservation_id}


def test_an_open_occupancy_is_never_opened_twice():
    store = _prepare(MemoryPersistence())
    with store.transaction() as uow:
        uow.save_resource_occupancy(_occupancy("a"))
        with pytest.raises(RuntimeError, match="still open"):
            record_grant(uow, _demand("a"), _reservation("a"))


def _demand(request_id):
    return ResourceDemand(request_id=request_id, resource_name="dock", priority=1,
                          requested_at=T0, sequence=1, owner_id=OWNER)


def test_a_reservation_granted_before_the_history_is_recorded_at_its_release():
    store = _prepare(MemoryPersistence())
    with store.transaction() as uow:
        record_release(uow, _reservation("a"), GRANT_B)
        record_release(uow, _reservation("u", owner=None), GRANT_B)       # unstamped: nothing
    (recorded,) = store.resource_occupancies()
    assert (recorded.requested_at, recorded.priority, recorded.released_at) == (
        None, None, GRANT_B)


def test_the_schema_declares_the_bounds_as_projections_of_the_history():
    columns = {column.name: column for column in COLUMNS}
    assert (columns["interval_start"].role, columns["interval_end"].role) == (
        "projected", "projected")
    assert columns["released_at"].role == "authoritative"
    assert "never ends it" in columns["interval_end"].derivation
    assert not columns["acquired_at"].nullable and columns["released_at"].nullable
