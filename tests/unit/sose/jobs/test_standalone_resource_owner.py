"""ADR-0019 (#838 gap 3): opt-in owner stamping of a standalone job's resource queue.

The default is unchanged: a standalone job stamps no owner and its checkpoint bytes
do not name the flag (the #702 guard covers the canonical runs). With
``stamp_resource_owner`` fixed at initialization, its queue carries the job's owner,
its grants record occupancy history and it exports ``resource_interval`` and
``resource_occupancy`` datasets, byte-identical after a retry, a restart and a
rebuild on memory, SQLite and PostgreSQL. A runner configured differently from the
checkpoint is refused, and unstamped records are never attributed to a job.
"""
from __future__ import annotations

import json
import os
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest

from sose.backends.simpy import SimPyBackend
from sose.examples.catalog import builtin_catalog
from sose.export import parse_manifest, validate_dataset_file
from sose.jobs.runner import SimulationJob
from sose.persistence.codec import dumps, loads
from sose.persistence.memory import MemoryPersistence
from sose.sinks.canonical_export import export_job

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
WORKLOAD = {"arrival": {"kind": "poisson", "rate": 4.0}, "horizon": {"until": "PT12H"}, "seed": 7}
CONFIG = {"tick_step": timedelta(hours=1)}
JOB = "itsm"


def _job(store, *, stamp=True, job_id=JOB):
    return SimulationJob(job_id=job_id, definition=builtin_catalog().get("itsm"),
                         persistence=store, backend_factory=lambda at: SimPyBackend(origin=at),
                         stamp_resource_owner=stamp)


def _run(store, *, stamp=True, job_id=JOB, triggers=3, seed=7):
    job = _job(store, stamp=stamp, job_id=job_id)
    job.initialize(CONFIG, workload={**WORKLOAD, "seed": seed})
    for index in range(triggers):
        job.run_trigger(trigger_id=f"t{index}")
    return job


def _read(result):
    manifest = parse_manifest(json.loads((result.path / "manifest.json").read_text("utf-8")))
    return manifest, {entry.schema.name: validate_dataset_file(
        entry, (result.path / entry.path).read_bytes(), run=manifest.run.run_id,
    ) for entry in manifest.datasets}


def _snapshot(root):
    return {p.relative_to(root): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def _rows(rows, kind):
    return [row for name, items in rows.items() if name.startswith(f"{kind}.") for row in items]


def test_the_default_checkpoint_does_not_name_the_flag_and_stamps_nothing():
    store = MemoryPersistence()
    _run(store, stamp=False)
    state = store.job_state(JOB)
    assert state.stamp_resource_owner is False
    assert "stamp_resource_owner" not in dumps(state)
    assert loads(dumps(state)) == state
    records = [*store.resource_demands(), *store.resource_reservations()]
    assert records and {record.owner_id for record in records} == {None}
    assert not store.resource_occupancies()


def test_an_opted_in_job_exports_its_queue_and_occupancy_history(tmp_path):
    store = MemoryPersistence()
    job = _run(store)
    state = store.job_state(JOB)
    assert state.stamp_resource_owner is True and loads(dumps(state)) == state
    assert '"stamp_resource_owner":true' in dumps(state)
    records = [*store.resource_demands(), *store.resource_reservations()]
    assert records and {record.owner_id for record in records} == {JOB}
    assert store.resource_occupancies()
    manifest, rows = _read(export_job(job, tmp_path))
    assert manifest.run.organization is None
    intervals, occupancies = _rows(rows, "resource_interval"), _rows(rows, "resource_occupancy")
    assert intervals and occupancies
    assert {row["owner_id"] for row in [*intervals, *occupancies]} == {JOB}
    assert len(occupancies) == len(store.resource_occupancies())


def test_unstamped_records_of_a_shared_store_are_never_attributed(tmp_path):
    store = MemoryPersistence()
    _run(store, stamp=False, job_id="plain", seed=8)
    job = _run(store, job_id=JOB)
    _, rows = _read(export_job(job, tmp_path))
    queue = [*store.resource_demands(), *store.resource_reservations()]
    assert None in {record.owner_id for record in queue}, "the other job must leave records"
    exported = sorted(row["request_id"] for row in _rows(rows, "resource_interval"))
    assert exported == sorted(r.request_id for r in queue if r.owner_id == JOB)
    assert {o.owner_id for o in store.resource_occupancies()} <= {JOB}


@pytest.mark.parametrize(("recorded", "runner"), [(True, False), (False, True)])
def test_a_runner_configured_differently_from_the_checkpoint_is_refused(recorded, runner):
    store = MemoryPersistence()
    _run(store, stamp=recorded, triggers=1)
    other = _job(store, stamp=runner)
    for call in (other.state, lambda: other.initialize(CONFIG, workload=WORKLOAD),
                 lambda: other.run_trigger(trigger_id="t1"),
                 lambda: other.apply_config({"tick_step": timedelta(hours=2)}),
                 lambda: other.update_config({"tick_step": timedelta(hours=2)})):
        with pytest.raises(ValueError, match="stamp_resource_owner differs"):
            call()
    assert store.job_state(JOB).stamp_resource_owner is recorded
    assert store.job_state(JOB).next_tick == 1


def test_config_changes_keep_the_flag_fixed():
    store = MemoryPersistence()
    job = _run(store, triggers=1)
    assert job.apply_config({"tick_step": timedelta(hours=2)}).stamp_resource_owner is True
    assert job.update_config({"tick_step": timedelta(hours=3)}).stamp_resource_owner is True
    assert job.initialize(CONFIG, workload=WORKLOAD).stamp_resource_owner is True


def test_the_checkpoint_flag_must_be_a_bool():
    state = MemoryPersistence()
    _run(state, triggers=0)
    current = state.job_state(JOB)
    with pytest.raises(TypeError, match="must be a bool"):
        replace(current, stamp_resource_owner=1)


def _memory(tmp_path):
    store = MemoryPersistence()
    return lambda: store


def _sqlite(tmp_path):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    path = tmp_path / "owner.sqlite3"
    return lambda: SQLiteIncrementalPersistence(path)


def _postgres(tmp_path):
    from sose.persistence.postgres import PostgresPersistence

    namespace = f"own_{uuid4().hex[:12]}"
    return lambda: PostgresPersistence(DSN, namespace=namespace)


@pytest.mark.parametrize("opener", [
    pytest.param(_memory, id="memory"),
    pytest.param(_sqlite, id="sqlite"),
    pytest.param(_postgres, id="postgres",
                 marks=pytest.mark.skipif(not DSN, reason="SOSE_TEST_POSTGRES_DSN required")),
])
def test_retry_restart_and_rebuild_re_export_the_same_bytes(tmp_path, opener):
    open_store = opener(tmp_path)
    original = open_store()
    first = export_job(_run(original), tmp_path / "a")
    _close(original)
    store = open_store()                     # a new process over the same store
    restarted = _job(store)
    restarted.run_trigger(trigger_id="t0")   # an already completed trigger: a retry
    again = export_job(restarted, tmp_path / "b")
    assert again.manifest == first.manifest
    assert _snapshot(tmp_path / "a") == _snapshot(tmp_path / "b")
    names = {entry.schema.name for entry in first.manifest.datasets}
    assert any(name.startswith("resource_interval.") for name in names)
    assert any(name.startswith("resource_occupancy.") for name in names)
    _close(store)


def _close(store):
    if not isinstance(store, MemoryPersistence):
        store.close()
