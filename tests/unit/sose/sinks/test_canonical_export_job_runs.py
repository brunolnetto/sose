"""#752: job triggers and owned resource queues of real jobs (TRD-0008 §3.4).

Two organization-attested component jobs share one store: each export holds only
its own owner's triggers and resource records, the union of both holds every
stamped record once, and a retry or restart re-exports the same bytes.
"""
from __future__ import annotations

import json
from collections import Counter
from datetime import timedelta
from pathlib import Path

from sose.backends.simpy import SimPyBackend
from sose.composition.organization_jobs import build_attested_component_jobs
from sose.examples.catalog import builtin_catalog
from sose.export import parse_manifest, validate_dataset_file
from sose.jobs.runner import SimulationJob
from sose.persistence.memory import MemoryPersistence
from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence
from sose.sinks.canonical_export import export_job
from tests.support import organization_workers as org

WORKLOAD = {"arrival": {"kind": "poisson", "rate": 4.0}, "horizon": {"until": "PT12H"}, "seed": 7}
FIXTURE = Path(__file__).parents[4] / "docs/architecture/examples/canonical-export/v1"


def _read(result):
    manifest = parse_manifest(json.loads((result.path / "manifest.json").read_text("utf-8")))
    return manifest, {entry.schema.name: validate_dataset_file(
        entry, (result.path / entry.path).read_bytes(), run=manifest.run.run_id,
    ) for entry in manifest.datasets}


def _snapshot(root):
    return {p.relative_to(root): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def _attested(store):
    return build_attested_component_jobs(org.definition(), store, backend_factory=org._backend,
                                         worker_id="w", **org.admission())


def _run_organization(store):
    jobs = _attested(store)
    for job in jobs:
        job.runner.initialize({})
        for index in range(org.TRIGGERS):
            job.runner.run_trigger(trigger_id=org.trigger_id(job.scheduled.job_id, index),
                                   triggered_at=org.T0)
    return jobs


def _stamped(store):
    return Counter([*((d.owner_id, d.request_id) for d in store.resource_demands()),
                    *((r.owner_id, r.request_id) for r in store.resource_reservations())])


def _resource_rows(rows, kind="resource_interval"):
    return [row for name, items in rows.items() if name.startswith(f"{kind}.")
            for row in items]


def test_each_owner_exports_its_own_triggers_and_queue_and_nothing_is_lost(tmp_path):
    store = MemoryPersistence()
    jobs = _run_organization(store)
    exported = Counter()
    occupying = Counter()
    grants = Counter()
    for job in jobs:
        owner = job.scheduled.job_id
        manifest, rows = _read(export_job(job.runner.job, tmp_path))
        assert manifest.run.owner_id == owner
        triggers = [row["trigger_id"] for row in rows["job_trigger"]]
        assert triggers == sorted(org.trigger_id(owner, i) for i in range(org.TRIGGERS))
        for row in _resource_rows(rows):
            assert row["owner_id"] == owner and row["run_id"] == manifest.run.run_id
            exported[(row["owner_id"], row["request_id"])] += 1
            if row["phase"] == "occupying":
                occupying[(row["run_id"], row["capacity"])] += 1
        for row in _resource_rows(rows, "resource_occupancy"):        # #838
            assert row["owner_id"] == owner and row["run_id"] == manifest.run.run_id
            grants[(row["owner_id"], row["occupancy_id"], row["released_at"])] += 1
    stamped = _stamped(store)
    assert stamped, "the fixture's jobs must use their resource queue"
    assert exported == stamped                 # every stamped record once, none collapsed
    assert all(count <= capacity for (_, capacity), count in occupying.items())
    # Every recorded grant once, released or still held, under its own owner.
    history = Counter((o.owner_id, o.occupancy_id, o.released_at and o.released_at.isoformat())
                      for o in store.resource_occupancies())
    assert grants == history
    assert any(released for (_, _, released) in grants), "the fixture must release a grant"


def test_retry_and_restart_re_export_the_same_bytes(tmp_path):
    path = tmp_path / "state.sqlite3"
    original = SQLiteIncrementalPersistence(path)
    first = {job.scheduled.job_id: export_job(job.runner.job, tmp_path / "a")
             for job in _run_organization(original)}
    original.close()
    store = SQLiteIncrementalPersistence(path)  # a new process over the same file
    restarted = _attested(store)
    for job in restarted:
        job.runner.run_trigger(trigger_id=org.trigger_id(job.scheduled.job_id, 0),
                               triggered_at=org.T0)        # an already completed trigger
        again = export_job(job.runner.job, tmp_path / "b")
        assert again.manifest == first[job.scheduled.job_id].manifest
    assert _snapshot(tmp_path / "a") == _snapshot(tmp_path / "b")
    names = {entry.schema.name for result in first.values() for entry in result.manifest.datasets}
    assert any(name.startswith("resource_interval.") for name in names)
    assert any(name.startswith("resource_occupancy.") for name in names)
    store.close()


def test_a_standalone_job_has_no_owner_evidence_on_its_queue(tmp_path):
    store = MemoryPersistence()
    job = SimulationJob(job_id="itsm", definition=builtin_catalog().get("itsm"),
                        persistence=store, backend_factory=lambda at: SimPyBackend(origin=at))
    job.initialize({"tick_step": timedelta(hours=1)}, workload=WORKLOAD)
    for index in range(3):
        job.run_trigger(trigger_id=f"t{index}")
    unstamped = [*store.resource_demands(), *store.resource_reservations()]
    assert unstamped and {record.owner_id for record in unstamped} == {None}
    _, rows = _read(export_job(job, tmp_path))
    assert _resource_rows(rows) == []
    assert [row["trigger_id"] for row in rows["job_trigger"]] == ["t0", "t1", "t2"]
    assert [(r["start_tick"], r["end_tick"]) for r in rows["job_trigger"]] == [
        (0, 1), (1, 2), (2, 3)]


def test_the_job_trigger_schema_is_the_contract_fixture(tmp_path):
    store = MemoryPersistence()
    job = _run_organization(store)[0]
    manifest, _ = _read(export_job(job.runner.job, tmp_path))
    fixture = next(d for d in json.loads((FIXTURE / "manifest.json").read_text())["datasets"]
                   if d["name"] == "job_trigger")
    schema = manifest.schemas()["job_trigger"]
    assert [column.to_dict() for column in schema.columns] == fixture["columns"]
    assert list(schema.row_key) == fixture["row_key"]
