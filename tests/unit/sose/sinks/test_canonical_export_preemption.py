"""#909: the preemptive grant history and its ``resource_preemption`` datasets.

Gap 4 of #838 (TRD-0008 section 3.4): preemptive records carried no owner, and the
queue deleted a demand at its grant and a reservation at its release or
preemption, so a preemptive grant's interval and its preemption could not be
exported. ``PreemptiveOccupancy`` keeps them for owner-stamped grants. Each test
pins one guardrail:

- a preemption ends the displaced grant in the preemption's own transaction;
- a resumed request is a new grant naming the preempted one;
- another owner is never named;
- a retry, rebuild or restart adds no row and exports the same bytes on memory,
  SQLite and PostgreSQL;
- an unstamped queue persists nothing new.
"""
from __future__ import annotations

import json
import os
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest

from sose.backends.simpy import SimPyBackend
from sose.core.preemption import DurablePreemptiveResourceManager
from sose.core.runtime import (
    PreemptiveOccupancy,
    PreemptiveResourceDefinition,
    PreemptiveResourceReleaseIntent,
    PreemptiveResourceReservation,
)
from sose.core.runtime_preemption import preemptive_occupancy_id_for
from sose.export import ExportContractError, parse_manifest, validate_dataset_file
from sose.export.semantics import kind_semantics
from sose.persistence.codec import dumps
from sose.persistence.memory import MemoryPersistence
from sose.sinks.canonical_export import export_run
from sose.sinks.canonical_export.preemption_datasets import COLUMNS
from tests.support.canonical_export import OWNER, T0, state

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
BAY = PreemptiveResourceDefinition("bay", capacity=1)
PREEMPTED_AT = T0 + timedelta(minutes=10)
RELEASED_AT = T0 + timedelta(minutes=20)
RESUMED_AT = T0 + timedelta(minutes=30)
FINISHED_AT = T0 + timedelta(minutes=40)


def _memory(tmp_path):
    store = MemoryPersistence()
    return lambda: store


def _sqlite(tmp_path):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    path = tmp_path / "preemption.sqlite3"
    return lambda: SQLiteIncrementalPersistence(path)


def _postgres(tmp_path):
    from sose.persistence.postgres import PostgresPersistence

    namespace = f"pre_{uuid4().hex[:12]}"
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
        uow.save_preemptive_resource_definition(BAY)
        for owner in owners or (OWNER,):
            uow.save_job_state(state(owner))
    return store


def _manager(store, owner=OWNER):
    backend = SimPyBackend(origin=T0)
    manager = DurablePreemptiveResourceManager(store, owner_id=owner)
    manager.rebuild_backend(backend)
    backend.run_until(backend.now)
    return manager, backend


def _request(manager, backend, request_id, *, priority, preempt):
    return manager.ensure_requested(backend, resource_name="bay", request_id=request_id,
                                    requested_at=backend.now, priority=priority,
                                    preempt=preempt)


def _preempted_then_resumed(store):
    """``routine`` is preempted by ``emergency``, which is released; ``routine`` resumes."""
    manager, backend = _manager(store)
    assert _request(manager, backend, "routine", priority=100, preempt=False) is not None
    backend.run_until(PREEMPTED_AT)
    emergency = _request(manager, backend, "emergency", priority=1, preempt=True)
    assert emergency is not None and manager.reservation_for("routine") is None
    backend.run_until(RELEASED_AT)
    manager.release(backend, emergency.reservation_id)
    backend.run_until(RESUMED_AT)
    assert _request(manager, backend, "routine", priority=100, preempt=False) is not None
    return manager, backend


def _export(store, root, *, job_id=OWNER):
    result = export_run(store, store, job_id=job_id, root=root)
    manifest = parse_manifest(json.loads((result.path / "manifest.json").read_text("utf-8")))
    rows = {entry.schema.name: validate_dataset_file(
        entry, (result.path / entry.path).read_bytes(), run=manifest.run.run_id,
    ) for entry in manifest.datasets}
    files = {p.name: p.read_bytes() for p in result.path.iterdir()}
    return rows, files


def _by_grant(rows):
    return {(row["request_id"], row["grant_ordinal"]): row
            for row in rows["resource_preemption.bay"]}


def _rows_only(rows):
    """Rows without ``run_id`` and ``batch_id``, which name the store's namespace."""
    return {name: [{k: v for k, v in row.items() if k not in {"run_id", "batch_id"}}
                   for row in items] for name, items in rows.items()}


def _fresh(factory, tmp_path, name):
    location = tmp_path / name
    location.mkdir()
    return factory(location)


def test_a_preempted_grant_its_preemptor_and_its_resume_are_exported(tmp_path):
    store = _prepare(MemoryPersistence())
    _preempted_then_resumed(store)
    rows, _ = _export(store, tmp_path)
    grants = _by_grant(rows)
    first, emergency, resumed = grants[("routine", 1)], grants[("emergency", 1)], \
        grants[("routine", 2)]
    assert (first["phase"], first["acquired_at"], first["ended_at"], first["end_reason"]) == (
        "preempted", T0.isoformat(), PREEMPTED_AT.isoformat(), "preempted")
    assert first["interval_end"] == first["ended_at"]
    assert (first["preempted_by_request_id"], first["preempted_by_other_owner"]) == (
        "emergency", False)
    assert first["preemption_result_id"] is not None
    assert (emergency["phase"], emergency["ended_at"], emergency["preempt"]) == (
        "released", RELEASED_AT.isoformat(), True)
    assert (emergency["preempted_by_request_id"], emergency["preempted_by_other_owner"]) == (
        None, None)
    assert (resumed["phase"], resumed["acquired_at"], resumed["ended_at"]) == (
        "occupying", RESUMED_AT.isoformat(), None)
    assert resumed["resumes_occupancy_id"] == first["occupancy_id"]
    assert first["resumes_occupancy_id"] is None
    assert resumed["reservation_id"] == first["reservation_id"]      # same identity, ordinal 2
    assert {row["capacity"] for row in grants.values()} == {1}


@pytest.mark.parametrize("factory", BACKENDS)
def test_retry_restart_and_recovery_export_the_same_bytes(tmp_path, factory):
    """A release that restart recovery finishes exports what a live release does."""
    open_store = _fresh(factory, tmp_path, "store")
    live = _prepare(open_store())
    manager, backend = _preempted_then_resumed(live)
    before = _export(live, tmp_path / "before")
    _request(manager, backend, "routine", priority=100, preempt=False)   # a retry adds nothing
    _manager(live)                                                       # nor does a rebuild
    assert _export(live, tmp_path / "retried") == before
    # The worker dies after committing the resumed grant's release intent.
    (held,) = live.preemptive_resource_reservations()
    with live.transaction() as uow:
        uow.save_preemptive_resource_release_intent(PreemptiveResourceReleaseIntent(
            intent_id=f"release:{held.reservation_id}", reservation_id=held.reservation_id,
            resource_name="bay", requested_at=FINISHED_AT, owner_id=OWNER))
        uow.save_job_state(replace(state(), next_tick=4))
    interrupted, _ = _export(live, tmp_path / "interrupted")
    assert _by_grant(interrupted)[("routine", 2)]["phase"] == "occupying"  # an intent is no end
    _close(live)
    restarted = open_store()                          # a new process, same store
    _manager(restarted)                               # recovery finishes the release
    _manager(restarted)                               # a second rebuild changes nothing
    with restarted.transaction() as uow:
        uow.save_job_state(replace(state(), next_tick=5))
    recovered = _export(restarted, tmp_path / "recovered")
    assert _export(restarted, tmp_path / "recovered") == recovered     # re-export: no-op
    assert _by_grant(recovered[0])[("routine", 2)]["ended_at"] == FINISHED_AT.isoformat()
    _close(restarted)
    # A live release at the same logical time writes the same history.
    other = _prepare(_fresh(factory, tmp_path, "other")())
    other_manager, other_backend = _preempted_then_resumed(other)
    other_backend.run_until(FINISHED_AT)
    other_manager.release(other_backend, other_manager.reservation_for("routine").reservation_id)
    with other.transaction() as uow:
        uow.save_job_state(replace(state(), next_tick=5))
    assert _rows_only(_export(other, tmp_path / "other")[0]) == _rows_only(recovered[0])
    _close(other)


@pytest.mark.parametrize("factory", BACKENDS)
def test_the_history_rows_are_the_same_on_every_backend(tmp_path, factory):
    memory = _prepare(MemoryPersistence())
    _preempted_then_resumed(memory)
    expected, expected_files = _export(memory, tmp_path / "memory")
    open_store = _fresh(factory, tmp_path, "store")
    store = _prepare(open_store())
    _preempted_then_resumed(store)
    _close(store)
    reopened = open_store()
    rows, files = _export(reopened, tmp_path / "backend")
    assert _rows_only(rows) == _rows_only(expected)
    if factory is not _postgres:                  # the same default namespace: same bytes
        assert files == expected_files
    _close(reopened)


def test_an_unstamped_queue_persists_no_history_no_owner_bytes_and_no_dataset(tmp_path):
    store = _prepare(MemoryPersistence())
    backend = SimPyBackend(origin=T0)
    manager = DurablePreemptiveResourceManager(store)
    manager.rebuild_backend(backend)
    _request(manager, backend, "routine", priority=100, preempt=False)
    backend.run_until(PREEMPTED_AT)
    _request(manager, backend, "emergency", priority=1, preempt=True)
    assert store.preemptive_occupancies() == ()
    assert store._state.preemptive_occupancies == {}          # nothing for the #702 digest
    records = (*store.preemptive_resource_reservations(), *store.resource_preemption_results())
    assert records and all("owner_id" not in dumps(record) for record in records)
    rows, _ = _export(store, tmp_path)
    assert not [name for name in rows if name.startswith("resource_preemption.")]


def test_another_owner_is_never_named_and_never_exported(tmp_path):
    store = _prepare(MemoryPersistence(), OWNER, "job-b")
    mine, mine_backend = _manager(store)
    assert _request(mine, mine_backend, "routine", priority=100, preempt=False) is not None
    theirs, theirs_backend = _manager(store, owner="job-b")
    theirs_backend.run_until(PREEMPTED_AT)
    # Both managers share the store; job-b's emergency preempts the bay.
    assert _request(theirs, theirs_backend, "their-emergency", priority=1,
                    preempt=True) is not None
    rows, _ = _export(store, tmp_path / "mine")
    (row,) = rows["resource_preemption.bay"]
    assert (row["request_id"], row["phase"]) == ("routine", "preempted")
    assert (row["preempted_by_request_id"], row["preempted_by_other_owner"]) == (None, True)
    their_rows, _ = _export(store, tmp_path / "theirs", job_id="job-b")
    assert {r["request_id"] for r in their_rows["resource_preemption.bay"]} == {
        "their-emergency"}


def _reservation(request_id, owner=OWNER):
    return PreemptiveResourceReservation(reservation_id=f"res:{request_id}",
                                         request_id=request_id, resource_name="bay",
                                         acquired_at=T0, priority=10, sequence=1,
                                         owner_id=owner)


def _occupancy(request_id, *, ended=False, owner=OWNER, ordinal=1):
    return PreemptiveOccupancy(
        occupancy_id=preemptive_occupancy_id_for(f"res:{request_id}", ordinal),
        grant_ordinal=ordinal, reservation_id=f"res:{request_id}", request_id=request_id,
        resource_name="bay", owner_id=owner, sequence=1, priority=10, preempt=False,
        acquired_at=T0, requested_at=T0,
        ended_at=RELEASED_AT if ended else None, end_reason="released" if ended else None)


@pytest.mark.parametrize("families", [
    pytest.param(("occupancy",), id="open-occupancy-without-reservation"),
    pytest.param(("occupancy", "second"), id="two-open-occupancies"),
])
def test_a_history_that_disagrees_with_the_queue_is_refused(tmp_path, families):
    store = _prepare(MemoryPersistence())
    with store.transaction() as uow:
        uow.save_preemptive_occupancy(_occupancy("a"))
        if "second" in families:
            uow.save_preemptive_resource_reservation(_reservation("a"))
            uow.save_preemptive_occupancy(_occupancy("a", ordinal=2))
    with pytest.raises(ExportContractError, match="disagree with the queue"):
        _export(store, tmp_path)


def test_the_history_is_recorded_once_and_ended_once():
    store = MemoryPersistence()
    opened = _occupancy("a")
    with store.transaction() as uow:
        uow.save_preemptive_occupancy(opened)
        uow.save_preemptive_occupancy(opened)                    # identical: accepted
        uow.save_preemptive_occupancy(opened.ended(RELEASED_AT, "released"))
    with pytest.raises(ValueError, match="already recorded"):
        with store.transaction() as uow:
            uow.save_preemptive_occupancy(opened.ended(RESUMED_AT, "released"))
    with pytest.raises(ValueError, match="already recorded"):
        with store.transaction() as uow:
            uow.save_preemptive_occupancy(replace(opened, priority=99))


@pytest.mark.parametrize(("changes", "match"), [
    ({"grant_ordinal": 0}, "identity must follow"),
    ({"owner_id": ""}, "owner_id must be a nonempty"),
    ({"ended_at": RELEASED_AT}, "an open preemptive occupancy has no end"),
    ({"ended_at": RELEASED_AT, "end_reason": "lost"}, "known reason"),
    ({"ended_at": T0 - timedelta(minutes=1), "end_reason": "released"}, "before its grant"),
    ({"ended_at": RELEASED_AT, "end_reason": "preempted"}, "names its preemption"),
    ({"ended_at": RELEASED_AT, "end_reason": "released", "preemption_result_id": "r",
      "preempted_by_request_id": "x"}, "names its preemption"),
    ({"ended_at": RELEASED_AT, "end_reason": "released", "preempted_by_owner_id": "other"},
     "names its preemption"),
    ({"preempted_by_owner_id": "other"}, "an open preemptive occupancy has no end"),
])
def test_a_preemptive_occupancy_record_is_validated(changes, match):
    with pytest.raises(ValueError, match=match):
        replace(_occupancy("a"), **changes)


def test_ending_a_stamped_grant_without_its_open_history_is_refused():
    """Owner and history arrived together: a missing or ended record is corruption."""
    from sose.core.preemption_history import record_release

    store = MemoryPersistence()
    with pytest.raises(RuntimeError, match="disagrees with the queue"):
        with store.transaction() as uow:
            record_release(uow, _reservation("old"), RELEASED_AT)
    with store.transaction() as uow:
        uow.save_preemptive_occupancy(_occupancy("old", ended=True))
    with pytest.raises(RuntimeError, match="disagrees with the queue"):
        with store.transaction() as uow:
            record_release(uow, _reservation("old"), RESUMED_AT)


@pytest.mark.parametrize("factory", BACKENDS)
def test_a_restart_in_the_middle_of_a_preemption_records_it_once(tmp_path, factory):
    """#845: the urgent demand is durable, the preemption is not; a restart finishes it."""
    open_store = _fresh(factory, tmp_path, "store")
    store = _prepare(open_store())
    manager, backend = _manager(store)
    assert _request(manager, backend, "routine", priority=100, preempt=False) is not None
    backend.run_until(PREEMPTED_AT)
    manager.request(backend, resource_name="bay", request_id="emergency",
                    requested_at=backend.now, priority=1, preempt=True)  # no run: no callbacks
    assert store.resource_preemption_results() == ()
    _close(store)
    restarted = open_store()
    for _ in range(2):                                   # a second rebuild changes nothing
        rebuilt_backend = SimPyBackend(origin=PREEMPTED_AT)   # the restart's logical time
        DurablePreemptiveResourceManager(restarted, owner_id=OWNER).rebuild_backend(
            rebuilt_backend)
        rebuilt_backend.run_until(rebuilt_backend.now)
    history = {(o.request_id, o.grant_ordinal): o for o in restarted.preemptive_occupancies()}
    assert sorted((key, o.end_reason) for key, o in history.items()) == [
        (("emergency", 1), None), (("routine", 1), "preempted")]
    emergency, routine = history[("emergency", 1)], history[("routine", 1)]
    assert (emergency.requested_at, emergency.acquired_at) == (PREEMPTED_AT, PREEMPTED_AT)
    assert (routine.acquired_at, routine.ended_at) == (T0, PREEMPTED_AT)
    assert len(restarted.resource_preemption_results()) == 1
    _close(restarted)


def test_the_schema_declares_every_column_and_the_preemption_gap_is_closed():
    from sose.export.semantics import GAPS

    semantics = kind_semantics("resource_preemption", 1)
    assert {column.name for column in COLUMNS} == set(semantics.columns)
    assert "sose.resource.preemption" not in {gap.semantic_id for gap in GAPS}


def test_a_stamped_job_records_preemptive_history_through_its_tick():
    """The job stamps the preemptive queue on the same rule as the common one (#909)."""
    from sose.backends.simpy import SimPyBackend as Backend
    from sose.examples.catalog import builtin_catalog
    from sose.jobs.runner import SimulationJob

    store = MemoryPersistence()
    job = SimulationJob(job_id="mro-stamped", definition=builtin_catalog().get("mro"),
                        persistence=store, backend_factory=lambda o: Backend(origin=o),
                        stamp_resource_owner=True)
    job.initialize({})
    for index in range(6):
        job.run_trigger(trigger_id=f"t{index}", triggered_at=T0)
    occupancies = store.preemptive_occupancies()
    assert occupancies and {o.owner_id for o in occupancies} == {"mro-stamped"}
