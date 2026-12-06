"""#752: ``resource_interval`` datasets (contract section 6; issue #752, section 11).

Each test pins one semantic guardrail: a wait is never occupancy, a release intent
is never a release, owners are never collapsed, and a retry, rebuild or restart
never adds a row.
"""
from __future__ import annotations

import json
from dataclasses import replace
from datetime import timedelta

import pytest

from sose.backends.simpy import SimPyBackend
from sose.core.resources import DurableResourceManager
from sose.core.runtime import (
    ResourceDefinition,
    ResourceDemand,
    ResourceReleaseIntent,
    ResourceReservation,
)
from sose.export import ExportContractError, parse_manifest, validate_dataset_file
from sose.persistence.memory import MemoryPersistence
from sose.sinks.canonical_export import ExportConflictError, export_run
from sose.sinks.canonical_export.resource_datasets import COLUMNS, reservation_id_for
from tests.support.canonical_export import OWNER, T0, Store, state

DOCK = ResourceDefinition("dock", capacity=2)
LATER = T0 + timedelta(minutes=5)


def _demand(request_id, owner=OWNER, resource="dock", sequence=1):
    return ResourceDemand(request_id=request_id, resource_name=resource, priority=3,
                          requested_at=T0, sequence=sequence, owner_id=owner)


def _reservation(request_id, owner=OWNER, resource="dock", sequence=2):
    return ResourceReservation(reservation_id=reservation_id_for(resource, request_id),
                               request_id=request_id, resource_name=resource,
                               acquired_at=LATER, sequence=sequence, owner_id=owner)


def _intent(reservation, at=LATER + timedelta(minutes=30)):
    return ResourceReleaseIntent(intent_id=f"release:{reservation.reservation_id}",
                                 reservation_id=reservation.reservation_id,
                                 resource_name=reservation.resource_name, requested_at=at,
                                 owner_id=reservation.owner_id)


def _store(*, job_id=OWNER, definitions=(DOCK,), **families):
    return Store(states=[state(job_id)], definitions=definitions, **families)


def _rows(tmp_path, store, *, job_id=OWNER):
    result = export_run(store, store, job_id=job_id, root=tmp_path)
    manifest = parse_manifest(json.loads((result.path / "manifest.json").read_text("utf-8")))
    return {entry.schema.name: validate_dataset_file(
        entry, (result.path / entry.path).read_bytes(), run=manifest.run.run_id,
    ) for entry in manifest.datasets if entry.schema.kind == "resource_interval"}


def test_a_wait_is_never_occupancy_and_occupancy_starts_at_the_grant(tmp_path):
    held = _reservation("b")
    rows = _rows(tmp_path, _store(demands=[_demand("a")], reservations=[held]))["resource_interval.dock"]
    by_request = {row["request_id"]: row for row in rows}
    waiting, occupying = by_request["a"], by_request["b"]
    assert (waiting["phase"], waiting["interval_start"], waiting["acquired_at"]) == (
        "waiting", None, None)
    assert waiting["requested_at"] == T0.isoformat() and waiting["priority"] == 3
    assert occupying["phase"] == "occupying"
    assert occupying["interval_start"] == occupying["acquired_at"] == LATER.isoformat()
    # The request time of a granted reservation is not persisted: it is never invented.
    assert occupying["requested_at"] is None and occupying["priority"] is None
    assert {row["interval_end"] for row in rows} == {None}
    assert {row["capacity"] for row in rows} == {2}


def test_a_release_intent_is_never_a_release(tmp_path):
    held = _reservation("b")
    without = _rows(tmp_path / "a", _store(reservations=[held]))["resource_interval.dock"]
    with_intent = _rows(tmp_path / "b", _store(reservations=[held], intents=[_intent(held)]))
    (row,) = with_intent["resource_interval.dock"]
    assert row["release_requested_at"] == (LATER + timedelta(minutes=30)).isoformat()
    assert (row["phase"], row["interval_end"]) == ("occupying", None)
    # The intent changes exactly one cell; the interval is untouched.
    assert {k: v for k, v in row.items() if k != "release_requested_at"} == {
        k: v for k, v in without[0].items() if k != "release_requested_at"}


def test_an_intent_whose_reservation_is_gone_has_no_row(tmp_path):
    gone = _reservation("b")
    assert _rows(tmp_path, _store(intents=[_intent(gone)])) == {}


def test_other_owners_and_unstamped_records_are_never_attributed(tmp_path):
    store = _store(demands=[_demand("a"), _demand("x", owner="job-b"), _demand("y", owner=None)],
                   reservations=[_reservation("b"), _reservation("z", owner="job-b")])
    store.states["job-b"] = state("job-b")
    mine = _rows(tmp_path / "a", store)["resource_interval.dock"]
    theirs = _rows(tmp_path / "b", store, job_id="job-b")["resource_interval.dock"]
    assert sorted(row["request_id"] for row in mine) == ["a", "b"]
    assert sorted(row["request_id"] for row in theirs) == ["x", "z"]
    assert {row["owner_id"] for row in mine} == {OWNER}
    assert {row["owner_id"] for row in theirs} == {"job-b"}
    assert {row["run_id"] for row in mine}.isdisjoint(row["run_id"] for row in theirs)


def test_one_dataset_per_resource_and_none_without_rows(tmp_path):
    store = _store(definitions=(DOCK, ResourceDefinition("crane", capacity=1),
                                ResourceDefinition("idle", capacity=1)),
                   demands=[_demand("a"), _demand("c", resource="crane")])
    assert sorted(_rows(tmp_path, store)) == ["resource_interval.crane", "resource_interval.dock"]


@pytest.mark.parametrize(("families", "match"), [
    ({"definitions": ()}, "no definition"),
    ({"definitions": (ResourceDefinition("a/b", 1),), "demands": [_demand("a", resource="a/b")]},
     "cannot name a dataset file"),
    ({"demands": [_demand("a")], "reservations": [_reservation("a")]}, "unique"),
])
def test_inconsistent_queues_are_refused(tmp_path, families, match):
    families.setdefault("demands", [_demand("a")])
    with pytest.raises(ExportContractError, match=match):
        _rows(tmp_path, _store(**families))


def test_the_schema_declares_every_bound_as_a_projection():
    columns = {column.name: column for column in COLUMNS}
    assert (columns["interval_start"].role, columns["interval_end"].role) == ("projected",
                                                                              "projected")
    assert columns["release_requested_at"].role == "authoritative"
    assert "never ends the interval" in columns["interval_end"].derivation


def _queue(store):
    return (store.resource_demands(), store.resource_reservations(),
            store.resource_release_intents())


def _live_store():
    store = MemoryPersistence()
    with store.transaction() as uow:
        uow.save_resource_definition(ResourceDefinition("dock", capacity=1))
        uow.save_job_state(state())
    return store


def _manager(store):
    backend = SimPyBackend(origin=T0)
    manager = DurableResourceManager(store, owner_id=OWNER)
    manager.rebuild_backend(backend)
    return manager, backend


def test_retry_and_rebuild_add_no_row_and_the_waiting_id_is_the_granted_id(tmp_path):
    store = _live_store()
    manager, backend = _manager(store)
    for request_id in ("first", "second", "first", "second"):    # retried requests
        manager.ensure_requested(backend, resource_name="dock", request_id=request_id,
                                 requested_at=T0)
    rows = _rows(tmp_path / "a", store)["resource_interval.dock"]
    assert sorted((row["request_id"], row["phase"]) for row in rows) == [
        ("first", "occupying"), ("second", "waiting")]
    (granted,) = store.resource_reservations()
    waiting = next(row for row in rows if row["request_id"] == "second")
    assert waiting["reservation_id"] == reservation_id_for("dock", "second")
    # A restarted process rebuilds its backend from the same records: nothing is added.
    before = _queue(store)
    _manager(store)
    assert _queue(store) == before
    again = export_run(store, store, job_id=OWNER, root=tmp_path / "a")
    assert not again.written
    manager.release(backend, granted.reservation_id)
    backend.run_until(backend.now)
    (promoted,) = store.resource_reservations()
    assert promoted.reservation_id == waiting["reservation_id"]


def test_an_interrupted_release_stays_occupancy_until_recovery_finishes_it(tmp_path):
    store = _live_store()
    manager, backend = _manager(store)
    held = manager.ensure_requested(backend, resource_name="dock", request_id="a",
                                    requested_at=T0)
    # The worker died after committing the intent, before the effective release.
    with store.transaction() as uow:
        uow.save_resource_release_intent(_intent(held))
    (row,) = _rows(tmp_path / "a", store)["resource_interval.dock"]
    assert (row["phase"], row["interval_end"]) == ("occupying", None)
    assert row["release_requested_at"] is not None
    _manager(store)    # restart: recovery finishes the release
    assert _queue(store) == ((), (), ())
    # The same cut with another queue is a conflict, never a second copy.
    with pytest.raises(ExportConflictError):
        export_run(store, store, job_id=OWNER, root=tmp_path / "a")
    with store.transaction() as uow:
        uow.save_job_state(replace(state(), next_tick=4))
    assert _rows(tmp_path / "a", store) == {}


def _files(tmp_path, store):
    result = export_run(store, store, job_id=OWNER, root=tmp_path)
    return {p.name: p.read_bytes() for p in result.path.iterdir()}


def test_adding_other_owners_records_leaves_the_export_byte_identical(tmp_path):
    mine = {"demands": [_demand("a")], "reservations": [_reservation("b")]}
    others = {"demands": [_demand("x", owner="job-b"), _demand("y", owner=None)],
              "reservations": [_reservation("z", owner="job-b"), _reservation("w", owner=None)]}
    held = others["reservations"][0]
    mixed = _store(demands=[*mine["demands"], *others["demands"]],
                   reservations=[*mine["reservations"], *others["reservations"]],
                   intents=[_intent(held)])
    assert _files(tmp_path / "a", _store(**mine)) == _files(tmp_path / "b", mixed)
