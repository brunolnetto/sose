"""#753: the dataset bindings manifest over real export output.

Every dataset a real export produces is described and every column is bound;
the check rebuilds the document from the published files and fails when the
export and the bindings disagree: a removed, renamed or retyped column, a role
that turns a value into a projection, a schema major the bindings do not know,
values in a column bound as missing, or a tampered file.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest

from sose.backends.simpy import SimPyBackend
from sose.cli import run_cli
from sose.composition.organization_jobs import build_attested_component_jobs
from sose.core.runtime import ResourceDefinition, ResourceDemand, ResourceReservation
from sose.examples.catalog import builtin_catalog
from sose.export import Column, ExportContractError, parse_manifest
from sose.export.bindings import build_bindings, check_bindings
from sose.export.semantics import GAPS, SEMANTICS
from sose.jobs.runner import SimulationJob
from sose.persistence.memory import MemoryPersistence
from sose.sinks.canonical_export import (
    DATASET_BUILDERS,
    BuiltDataset,
    check_published_bindings,
    export_job,
    export_run,
    partition_bindings,
    write_bindings,
)
from sose.sinks.canonical_export.bindings import read_partition
from sose.sinks.canonical_export.resource_datasets import reservation_id_for
from tests.support import organization_workers as org
from tests.support.canonical_export import OWNER, T0, Store, entity, state, transition
from tests.support.posting_export import CHART, record_postings

CATALOG = builtin_catalog()
WORKLOAD = {"arrival": {"kind": "poisson", "rate": 4.0}, "horizon": {"until": "PT12H"}, "seed": 7}


def _workload_job(domain, store):
    job = SimulationJob(job_id="wl", definition=CATALOG.get(domain), persistence=store,
                        backend_factory=lambda at: SimPyBackend(origin=at))
    job.initialize({"tick_step": timedelta(hours=1)}, workload=WORKLOAD)
    for index in range(4):
        job.run_trigger(trigger_id=f"t{index}")
    return job


def _stamped_preemptive_job(store):
    job = SimulationJob(job_id="mro-stamped", definition=CATALOG.get("mro"), persistence=store,
                        backend_factory=lambda at: SimPyBackend(origin=at),
                        stamp_resource_owner=True)
    job.initialize({})
    for index in range(6):
        job.run_trigger(trigger_id=f"t{index}")
    return job


def _attested_jobs(store):
    jobs = build_attested_component_jobs(org.definition(), store, backend_factory=org._backend,
                                         worker_id="w", **org.admission())
    for job in jobs:
        job.runner.initialize({})
        for index in range(org.TRIGGERS):
            job.runner.run_trigger(trigger_id=org.trigger_id(job.scheduled.job_id, index),
                                   triggered_at=org.T0)
    return jobs


def _bound(document):
    return {(dataset["name"], binding["column"]): binding
            for dataset in document["datasets"] for binding in dataset["bindings"]}


def _assert_describes_the_export(document, manifest):
    assert [d["name"] for d in document["datasets"]] == [e.schema.name for e in manifest.datasets]
    for dataset, entry in zip(document["datasets"], manifest.datasets, strict=True):
        assert (dataset["dataset_id"], dataset["schema_version"], dataset["batch_id"]) == (
            entry.dataset_id, entry.schema.schema_version, entry.batch_id)
        assert [b["column"] for b in dataset["bindings"]] == [c.name for c in entry.schema.columns]
        assert all(b["semantic_id"] and b["meaning"] for b in dataset["bindings"])
    assert document["run"] == manifest.to_dict()["run"]


@pytest.mark.parametrize("domain", ["tutorial_job", "itsm", "mro"])
def test_a_workload_export_is_fully_bound_and_checks(tmp_path, domain):
    job = _workload_job(domain, MemoryPersistence())
    result = export_job(job, tmp_path / "export")
    document = write_bindings(result.path, tmp_path / "bindings.json",
                              job.definition.export_attributes)
    assert check_published_bindings(tmp_path / "bindings.json", result.path) == result.manifest
    _assert_describes_the_export(document, result.manifest)
    case_type = CATALOG.get(domain).workload.case_entity_type.name
    bound = _bound(document)
    arrived = bound[(f"entity.{case_type}", "arrived_at")]
    assert (arrived["semantic_id"], arrived["fidelity"], arrived["attribute"]["meaning_declared"]) \
        == ("sose.entity.attribute", "exact", True)
    assert bound[(f"entity.{case_type}", "workload_index")]["value_kind"] == "ordinal"
    assert bound[(f"state_entry.{case_type}", "entered_at")]["semantic_id"] == \
        "sose.state_entry.entered_at"
    # A standalone job stamps no owner on its queue: the absence is stated, not silent.
    assert [a["kind"] for a in document["absent_datasets"]] == [
        "resource_interval", "resource_occupancy", "resource_preemption"]
    assert document["gaps"] == [gap.to_dict() for gap in GAPS]


def test_attested_runs_bind_resource_intervals_with_assumed_and_missing_columns(tmp_path):
    resources = []
    for job in _attested_jobs(MemoryPersistence()):
        result = export_job(job.runner.job, tmp_path / "export")
        document = partition_bindings(result.path, job.runner.job.definition.export_attributes)
        _assert_describes_the_export(document, result.manifest)
        own = [d for d in document["datasets"] if d["kind"] == "resource_interval"]
        assert bool(own) != ("resource_interval" in {a["kind"] for a in document["absent_datasets"]})
        resources.extend(own)
    assert resources, "the fixture's jobs must use their resource queue"
    for dataset in resources:
        columns = {b["column"]: b for b in dataset["bindings"]}
        assert columns["interval_start"]["fidelity"] == "assumed"
        assert columns["interval_end"]["fidelity"] == "missing"
        assert columns["release_requested_at"]["fidelity"] == "exact"
        assert "never the effective release" in columns["release_requested_at"]["note"]
        assert all(b["fidelity"] != "exact" for b in dataset["bindings"]
                   if b["role"] == "projected")


def test_attested_runs_bind_resource_occupancy_with_its_assumptions(tmp_path):
    """#838: the occupancy history is bound; its release time states its assumption."""
    occupancies = []
    for job in _attested_jobs(MemoryPersistence()):
        result = export_job(job.runner.job, tmp_path / "export")
        document = partition_bindings(result.path, job.runner.job.definition.export_attributes)
        _assert_describes_the_export(document, result.manifest)
        occupancies.extend(d for d in document["datasets"] if d["kind"] == "resource_occupancy")
    assert occupancies, "the fixture's jobs must record a grant"
    for dataset in occupancies:
        columns = {b["column"]: b for b in dataset["bindings"]}
        assert dataset["describes"] == "resource_grant"
        assert (columns["released_at"]["fidelity"], columns["interval_end"]["fidelity"]) == (
            "assumed", "assumed")
        assert "release intent" in columns["released_at"]["note"]
        assert columns["requested_at"]["semantic_id"] == "sose.resource.requested_at"


def test_every_column_the_producers_emit_has_semantics(tmp_path):
    """The registry covers each canonical column of every kind the producers write."""
    store = MemoryPersistence()
    seen = {}
    for job in _attested_jobs(store):
        manifest = export_job(job.runner.job, tmp_path).manifest
        workload = export_job(_workload_job("itsm", MemoryPersistence()), tmp_path).manifest
        for entry in (*manifest.datasets, *workload.datasets):
            seen[entry.schema.kind] = entry.schema
    # A stamped MRO job holds a preemptive bay, so it exports resource_preemption (#909).
    preemptive = export_job(_stamped_preemptive_job(MemoryPersistence()), tmp_path).manifest
    for entry in preemptive.datasets:
        seen[entry.schema.kind] = entry.schema
    # A run whose owner has committed posting entries exports posting_entry (#1033).
    postings = record_postings(MemoryPersistence())
    for entry in export_run(postings, postings, job_id=OWNER, root=tmp_path,
                            charts=(CHART,)).manifest.datasets:
        seen[entry.schema.kind] = entry.schema
    assert set(seen) == {kind for kind, _ in SEMANTICS}
    for (kind, schema_major), semantics in SEMANTICS.items():
        schema = seen[kind]
        assert schema.major == schema_major
        canonical = {c.name for c in schema.columns if c.source != "entity.attributes"}
        assert canonical == set(semantics.columns)


# Mutations of the export, built by the real producer with a changed schema.


def _store():
    events = (transition("c1", "new", "open", tick=0),
              transition("c1", "open", "done", tick=1, minutes=60))
    dock = ResourceDefinition("dock", capacity=1)
    demand = ResourceDemand(request_id="r1", resource_name="dock", priority=1, requested_at=T0,
                            sequence=1, owner_id=OWNER)
    held = ResourceReservation(reservation_id=reservation_id_for("dock", "r2"), request_id="r2",
                               resource_name="dock", acquired_at=T0, sequence=2, owner_id=OWNER)
    return Store(states=[state()], events=events, entities=[entity("c1", state="done", n=1)],
                 definitions=[dock], demands=[demand], reservations=[held])


def _mutating(kind, change):
    def builder(source):
        for base in DATASET_BUILDERS:
            for built in base(source):
                yield change(built) if built.schema.kind == kind else built
    return builder


def _with_columns(built, columns, rows=None, **schema):
    return BuiltDataset(replace(built.schema, columns=tuple(columns), **schema),
                        built.rows if rows is None else tuple(rows))


def _export(tmp_path, builder=None):
    builders = DATASET_BUILDERS if builder is None else (builder,)
    result = export_run(_store(), _store(), job_id=OWNER, root=tmp_path / "export",
                        builders=builders)
    return result.path


def test_the_unchanged_hand_built_export_checks(tmp_path):
    path = _export(tmp_path)
    document = partition_bindings(path)
    check_bindings(document, *read_partition(path))
    assert _bound(document)[("entity.case", "n")]["fidelity"] == "assumed"


def _drop(name):
    def change(built):
        return _with_columns(built, [c for c in built.schema.columns if c.name != name],
                             [{k: v for k, v in row.items() if k != name} for row in built.rows])
    return change


def _rename(old, new):
    def change(built):
        columns = [replace(c, name=new) if c.name == old else c for c in built.schema.columns]
        rows = [{(new if k == old else k): v for k, v in row.items()} for row in built.rows]
        return _with_columns(built, columns, rows)
    return change


def _redeclare(name, **changes):
    def change(built):
        return _with_columns(built, [replace(c, **changes) if c.name == name else c
                                     for c in built.schema.columns])
    return change


def _fill_interval_end(built):
    return BuiltDataset(built.schema, tuple({**row, "interval_end": T0.isoformat()}
                                            for row in built.rows))


@pytest.mark.parametrize(("kind", "change", "message"), [
    ("state_entry", _drop("entered_at"), "not exported"),
    ("state_entry", _rename("entered_at", "entry_time"), r"\['entered_at'\] are not exported"),
    ("job_trigger", _redeclare("logical_time", type="string"), "never a string"),
    ("state_entry", _redeclare("entered_at", role="projected"), "projected column"),
    ("job_trigger", lambda b: _with_columns(b, b.schema.columns, schema_version="2.0"),
     "schema major 2"),
])
def test_an_export_the_bindings_do_not_fit_is_refused(tmp_path, kind, change, message):
    path = _export(tmp_path, _mutating(kind, change))
    with pytest.raises(ExportContractError, match=message):
        partition_bindings(path)


def test_values_in_a_column_bound_as_missing_are_refused(tmp_path):
    path = _export(tmp_path, _mutating("resource_interval", _fill_interval_end))
    raw, files = read_partition(path)
    manifest = parse_manifest(json.loads(raw))
    document = build_bindings(manifest, manifest_sha256=hashlib.sha256(raw).hexdigest())
    with pytest.raises(ExportContractError, match="bound as missing"):
        check_bindings(document, raw, files)


def test_a_missing_binding_is_refused_even_on_a_nullable_projected_column(tmp_path):
    def unbound(built):
        extra = Column(name="occupancy_minutes", type="number", nullable=True, role="projected",
                       source="resource.reservation", derivation="minutes since the grant")
        return _with_columns(built, [*built.schema.columns, extra],
                             [{**row, "occupancy_minutes": None} for row in built.rows])
    path = _export(tmp_path, _mutating("resource_interval", unbound))
    with pytest.raises(ExportContractError, match="no semantic binding"):
        partition_bindings(path)


# Mutations of the published files against an existing bindings document.


def _published(tmp_path):
    path = _export(tmp_path)
    bindings = tmp_path / "bindings.json"
    write_bindings(path, bindings)
    return path, bindings


def test_a_tampered_dataset_file_is_refused(tmp_path):
    path, bindings = _published(tmp_path)
    target = path / "state_entry.case.jsonl"
    target.write_bytes(target.read_bytes().replace(b'"done"', b'"closed"'))
    with pytest.raises(ExportContractError, match="content_sha256"):
        check_published_bindings(bindings, path)


def test_a_missing_dataset_file_is_refused(tmp_path):
    path, bindings = _published(tmp_path)
    (path / "job_trigger.jsonl").unlink()
    with pytest.raises(ExportContractError, match="is missing"):
        check_published_bindings(bindings, path)


def test_bindings_of_another_cut_are_refused(tmp_path):
    _, bindings = _published(tmp_path)
    store = _store()
    store.states = {OWNER: state(next_tick=4)}
    later = export_run(store, store, job_id=OWNER, root=tmp_path / "export").path
    with pytest.raises(ExportContractError, match=r"\$\.cut|\$\.export"):
        check_published_bindings(bindings, later)


def test_a_partition_without_manifest_is_not_an_export(tmp_path):
    with pytest.raises(ExportContractError, match="not a published export"):
        partition_bindings(tmp_path)


def test_the_partition_files_are_unchanged_by_writing_bindings(tmp_path):
    path = _export(tmp_path)
    before = {p.name: p.read_bytes() for p in path.iterdir()}
    write_bindings(path, tmp_path / "out" / "bindings.json")
    assert {p.name: p.read_bytes() for p in path.iterdir()} == before


def test_the_cli_writes_and_checks_bindings(tmp_path, capsys):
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
id = "cli-bindings"
""", encoding="utf-8")
    assert run_cli(["run", "--config", str(config)]) == 0
    capsys.readouterr()
    bindings = tmp_path / "bindings.json"
    assert run_cli(["export", "--config", str(config), "--output", str(tmp_path / "out"),
                    "--bindings", str(bindings)]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["bindings"] == str(bindings) and bindings.is_file()
    assert run_cli(["check-bindings", "--bindings", str(bindings),
                    "--export", printed["path"]]) == 0
    assert json.loads(capsys.readouterr().out)["valid"] is True
    (Path(printed["path"]) / "state_entry.tutorial_job.jsonl").write_bytes(b"")
    assert run_cli(["check-bindings", "--bindings", str(bindings),
                    "--export", printed["path"]]) == 2
