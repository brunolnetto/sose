"""#751: canonical exports of real jobs, workload and canonical (TRD-0008 §3.2, §6)."""
from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import pytest

from sose.backends.simpy import SimPyBackend
from sose.cli import run_cli
from sose.domain.warehouse import MemoryDomainWarehouse
from sose.examples.catalog import builtin_catalog
from sose.export import ExportContractError, parse_manifest, validate_dataset_file
from sose.jobs.runner import SimulationJob
from sose.persistence.memory import MemoryPersistence
from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence
from sose.sinks.canonical_export import export_job
from sose.sinks.canonical_export.run import TRANSITION
from sose.workload.driver import CURSOR_TYPE, cursor_id

CATALOG = builtin_catalog()
FIXTURE = Path(__file__).parents[4] / "docs/architecture/examples/canonical-export/v1"
WORKLOAD = {"arrival": {"kind": "poisson", "rate": 4.0}, "horizon": {"until": "PT12H"}, "seed": 7}


def _job(domain, store, *, job_id="wl", workload=WORKLOAD, warehouse=None):
    job = SimulationJob(job_id=job_id, definition=CATALOG.get(domain), persistence=store,
                        backend_factory=lambda at: SimPyBackend(origin=at),
                        domain_warehouse=warehouse)
    if workload is None:
        job.initialize()
    else:
        job.initialize({"tick_step": timedelta(hours=1)}, workload=workload)
    return job


def _run(job, triggers=4, start=0):
    for index in range(start, start + triggers):
        job.run_trigger(trigger_id=f"t{index}")
    return job


def _read(result):
    """Validate the published export as a consumer would and return its rows."""
    manifest = parse_manifest(json.loads((result.path / "manifest.json").read_text("utf-8")))
    assert manifest == result.manifest
    rows = {entry.schema.name: validate_dataset_file(
        entry, (result.path / entry.path).read_bytes(), run=manifest.run.run_id,
    ) for entry in manifest.datasets}
    return manifest, rows


def _snapshot(root):
    return {p.relative_to(root): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def _owner_transitions(store, owner, entity_type):
    return [e for e in store.events()
            if e.owner_id == owner and e.name == TRANSITION and e.entity_type == entity_type]


@pytest.mark.parametrize("domain", ["tutorial_job", "itsm", "mro"])
def test_a_workload_run_exports_every_case_and_every_state_entry(tmp_path, domain):
    store = MemoryPersistence()
    job = _run(_job(domain, store))
    manifest, rows = _read(export_job(job, tmp_path))
    case_type = CATALOG.get(domain).workload.case_entity_type.name
    created = store.entity(CURSOR_TYPE, cursor_id(job.job_id)).attributes["next_index"]
    cases = rows[f"entity.{case_type}"]
    assert created > 0 and len(cases) == created
    assert sorted(c["workload_index"] for c in cases) == list(range(created))
    assert len(rows[f"state_entry.{case_type}"]) == len(_owner_transitions(store, "wl", case_type))
    assert not any((entry.schema.entity_type or "").startswith("sose.")
                   for entry in manifest.datasets)
    state = job.state()
    assert (manifest.cut.next_tick, manifest.run.domain_name) == (state.next_tick, domain)
    assert manifest.run.workload_sha256 is not None
    arrived = manifest.schemas()[f"entity.{case_type}"].by_name()["arrived_at"]
    assert (arrived.type, arrived.role) == ("timestamp", "authoritative")


def test_the_tutorial_columns_are_those_of_the_contract_fixture(tmp_path):
    workload = {**WORKLOAD, "attributes": {"priority": {"kind": "constant", "value": "high"}}}
    manifest, _ = _read(export_job(_run(_job("tutorial_job", MemoryPersistence(),
                                              workload=workload)), tmp_path))
    fixture = {d["name"]: d for d in json.loads((FIXTURE / "manifest.json").read_text())["datasets"]}
    for name in ("entity.tutorial_workload_job", "state_entry.tutorial_workload_job"):
        produced = {c.name: c.to_dict() for c in manifest.schemas()[name].columns}
        expected = {c["name"]: c for c in fixture[name]["columns"] if c["name"] != "effort"}
        assert produced == expected
        assert list(manifest.schemas()[name].row_key) == fixture[name]["row_key"]


def test_a_canonical_job_exports_its_entities(tmp_path):
    job = _run(_job("tutorial_job", MemoryPersistence(), workload=None), triggers=3)
    manifest, rows = _read(export_job(job, tmp_path))
    assert manifest.run.workload_sha256 is None
    assert [r["job_key"] for r in rows["entity.tutorial_job"]] == ["example"]
    assert [r["state"] for r in rows["state_entry.tutorial_job"]] == ["completed", "running"]


def test_restart_re_exports_the_same_cut_byte_for_byte(tmp_path):
    path = tmp_path / "state.sqlite3"
    original = SQLiteIncrementalPersistence(path)
    first = export_job(_run(_job("itsm", original)), tmp_path / "a")
    original.close()
    reopened = SQLiteIncrementalPersistence(path)
    job = SimulationJob(job_id="wl", definition=CATALOG.get("itsm"), persistence=reopened,
                        backend_factory=lambda at: SimPyBackend(origin=at))
    again = export_job(job, tmp_path / "a")
    fresh = export_job(job, tmp_path / "b")
    assert first.written and not again.written and fresh.written
    assert _snapshot(tmp_path / "a") == _snapshot(tmp_path / "b")
    assert first.manifest == fresh.manifest
    _run(job, triggers=1, start=4)
    later = export_job(job, tmp_path / "a")
    assert later.written and later.manifest.cut.next_tick == first.manifest.cut.next_tick + 1
    assert {e.dataset_id for e in later.manifest.datasets} == {
        e.dataset_id for e in first.manifest.datasets}
    reopened.close()


def test_two_jobs_in_one_store_export_only_their_own_rows(tmp_path):
    store = MemoryPersistence()
    jobs = [_job("tutorial_job", store, job_id=job_id) for job_id in ("alpha", "beta")]
    for index in range(3):
        for job in jobs:
            job.run_trigger(trigger_id=f"t{index}")
    exported = {job.job_id: _read(export_job(job, tmp_path)) for job in jobs}
    case_rows = {owner: rows["entity.tutorial_workload_job"]
                 for owner, (_, rows) in exported.items()}
    assert {r["entity_id"] for r in case_rows["alpha"]}.isdisjoint(
        r["entity_id"] for r in case_rows["beta"])
    for owner, (manifest, rows) in exported.items():
        owned = {e.event_id for e in _owner_transitions(store, owner, "tutorial_workload_job")}
        assert {r["source_event_id"] for r in rows["state_entry.tutorial_workload_job"]} == owned
        assert {r["run_id"] for r in case_rows[owner]} == {manifest.run.run_id}
        assert manifest.run.owner_id == owner
    assert exported["alpha"][0].run.run_id != exported["beta"][0].run.run_id


def test_seeded_entities_shared_by_two_jobs_are_not_attributed(tmp_path):
    store = MemoryPersistence()
    jobs = [_run(_job("tutorial_job", store, job_id=job_id, workload=None), triggers=3)
            for job_id in ("alpha", "beta")]
    with pytest.raises(ExportContractError, match="another owner"):
        export_job(jobs[0], tmp_path)
    assert not any(tmp_path.rglob("*.jsonl"))


def test_a_job_with_a_domain_warehouse_exports_warehouse_entities(tmp_path):
    job = _run(_job("tutorial_job", MemoryPersistence(), workload=None,
                    warehouse=MemoryDomainWarehouse()), triggers=3)
    _, rows = _read(export_job(job, tmp_path))
    assert [r["state"] for r in rows["entity.tutorial_job"]] == ["completed"]


def test_the_cli_exports_the_configured_job(tmp_path, capsys):
    config = tmp_path / "sose.toml"
    config.write_text("""
[domain]
name = "tutorial_job"

[persistence]
adapter = "sqlite_incremental"

[persistence.options]
path = "state.sqlite3"

[runtime]
backend = "simpy"

[job]
id = "cli-export"
""", encoding="utf-8")
    assert run_cli(["run", "--config", str(config)]) == 0
    capsys.readouterr()
    output = tmp_path / "out"
    assert run_cli(["export", "--config", str(config), "--output", str(output)]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["written"] is True
    assert printed["datasets"] == ["entity.tutorial_job", "job_trigger", "state_entry.tutorial_job"]
    assert (Path(printed["path"]) / "manifest.json").is_file()
    assert run_cli(["export", "--config", str(config), "--output", str(output),
                    "--store-namespace", "other"]) == 2
