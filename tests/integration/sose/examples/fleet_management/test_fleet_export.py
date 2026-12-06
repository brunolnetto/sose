"""Export of a Fleet workload run as a Fleet dataset (#777).

The run has two tenants, every #776 anomaly kind enabled and the fuel and toll records
of its trips. The tests check what ``export.md`` states: the layout and manifest, the
verifier (existence, row counts and hashes), validation with anomalies flagged and
never violations, partitioning, byte-identical re-runs, idempotency and atomicity
under interruptions.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import replace
from datetime import timedelta
from functools import lru_cache
from pathlib import Path

import pytest

from sose.examples.fleet_management import export as fleet_export
from sose.examples.fleet_management import identity
from sose.examples.fleet_management.anomaly_validation import validate_variant
from sose.examples.fleet_management.anomaly_variants import config_variants
from sose.examples.fleet_management.dataset import MANIFEST_FILE, FleetManifestError
from sose.examples.fleet_management.export import (
    FleetExportConflictError,
    FleetExportError,
    build_fleet_export,
    export_fleet_dataset,
    read_fleet_dataset,
    shard_job_id,
    write_fleet_export,
)
from sose.examples.fleet_management.export_records import run_data
from sose.examples.fleet_management.telemetry import TelemetryPolicy
from sose.examples.fleet_management.workload_telemetry import job_runtime
from sose.persistence.memory import MemoryPersistence
from tests.support.fleet_export import CONFIG, POPULATION, fleet_job, run_fleet, tree

PART_ROWS = 400


@lru_cache(maxsize=1)
def _job():
    return run_fleet()


@lru_cache(maxsize=1)
def _built():
    return build_fleet_export(_job(), part_rows=PART_ROWS)


def _export(root: Path, job=None, **options):
    """Publish the export of ``job`` (the shared run's export, built once, by default)."""
    if job is None and not options:
        return write_fleet_export(root, _built())
    return export_fleet_dataset(_job() if job is None else job, root,
                                **{"part_rows": PART_ROWS, **options})


# --- layout, manifest, verification ---------------------------------------------------


def test_the_export_is_a_complete_verified_fleet_dataset(tmp_path) -> None:
    result = _export(tmp_path)
    config = result.manifest.config
    dataset = identity.fleet_dataset_id(config)
    assert result.written
    assert result.path == tmp_path / "sose_fleet/v1" / f"fleet_dataset_id={dataset}"
    assert not list(result.path.parent.glob(".*partial"))
    manifest = read_fleet_dataset(result.path)
    assert manifest == result.manifest
    doc = json.loads((result.path / MANIFEST_FILE).read_bytes())
    assert doc["contract_version"] == "1.1"
    assert doc["seed"] == config.seed and doc["config_sha256"] == identity.config_sha256(config)
    assert doc["generator"] == {"name": "sose.examples.fleet_management", "version": 1,
                                "rng_mode": "counter"}
    assert doc["anomalies"] == sorted(CONFIG["anomalies"])
    assert doc["exports"][0]["job_id"] == _job().job_id
    # Entities, histories and transactions are canonical datasets of the run's export.
    for name in ("entity.fleet_tenant", "entity.fleet_fleet", "entity.fleet_vehicle",
                 "entity.fleet_driver", "entity.fleet_assignment", "entity.fleet_trip",
                 "state_entry.fleet_trip", "state_entry.fleet_vehicle",
                 "entity.fleet_fuel_transaction", "entity.fleet_toll_transaction"):
        assert doc["counts"][name] > 0, name
    assert doc["counts"]["entity.fleet_tenant"] == POPULATION["tenants"]


def test_the_manifest_records_telemetry_anomalies_validation_and_partitioning(tmp_path) -> None:
    doc = _export(tmp_path).manifest.to_dict()
    assert doc["partitioning"] == {"key": "tenant_id", "part_rows": PART_ROWS}
    assert doc["telemetry"]["policy"]["channels"] == [
        "position", "odometer", "speed", "fuel_level", "ignition"]
    fragment = doc["anomaly_manifest"]
    assert fragment["seed"] == doc["seed"]
    assert sorted(item["variant"] for item in fragment["variants"]) == sorted(
        [*CONFIG["anomalies"], "combined"])
    tables = {(item["name"], item["variant"]): item for item in doc["records"]}
    assert tables[("telemetry_observation", "reference")]["row_count"] > 1_000
    for variant in fragment["variants"]:
        rows = sum(tables[(kind, variant["variant"])]["row_count"] for kind in (
            "telemetry_observation", "fleet_fuel_transaction", "fleet_toll_transaction"))
        assert rows == variant["rows"]
        ledger = tables[("anomaly_ledger", variant["variant"])]["row_count"]
        assert ledger == sum(sum(item.values()) for item in variant["summary"].values())
    # Every file of every table lists the tenants it holds; a tenant is never split here.
    for table in doc["records"]:
        assert all(len(item["tenants"]) >= 1 for item in table["files"])
        assert table["row_count"] == sum(item["row_count"] for item in table["files"])


def test_intentional_anomalies_are_flagged_never_violations(tmp_path) -> None:
    validation = _export(tmp_path).manifest.to_dict()["validation"]
    reference = validation["reference"]
    assert reference["ok"] and reference["verdicts"]["violation"] == 0
    assert validation["allowances"] == [{"flag": "anomaly:duplication", "rules": ["FLEET-T5"]}]
    variants = validation["variants"]
    for name, summary in variants.items():
        assert summary["ok"] and summary["verdicts"]["violation"] == 0, name
    assert variants["duplication"]["rules"]["FLEET-T5"] == {
        "flagged": variants["duplication"]["verdicts"]["flagged"]}
    assert variants["duplication"]["verdicts"]["flagged"] > 0
    assert variants["association_ambiguity"]["rules"]["UNRESOLVED-VEHICLE"]["unresolved"] > 0
    assert variants["combined"]["verdicts"]["flagged"] > 0


def test_a_variant_validated_without_its_marks_has_violations() -> None:
    job = _job()
    engine, config = job_runtime(job)
    dataset = config.dataset()
    data = run_data(engine, dataset, tuple(sorted(
        identity.tenant_id(identity.fleet_dataset_id(dataset), index)
        for index in range(dataset.population.tenants))), TelemetryPolicy())
    variant = config_variants(dataset, data.reference())["duplication"]
    unmarked = [{**row, "anomalies": []} for row in variant.rows]
    marked = validate_variant(data.store, variant.rows, window=data.window)
    assert all(report.ok for report in marked)
    stripped = validate_variant(data.store, unmarked, window=data.window)
    assert {item.rule for report in stripped for item in report.violations} == {"FLEET-T5"}


@pytest.mark.parametrize("damage", ["missing", "altered", "count", "manifest"])
def test_the_verifier_finds_a_missing_altered_or_miscounted_artifact(tmp_path, damage) -> None:
    path = _export(tmp_path).path
    doc = json.loads((path / MANIFEST_FILE).read_bytes())
    part = doc["records"][0]["files"][0]["path"]
    if damage == "missing":
        (path / part).unlink()
        message = "missing file"
    elif damage == "altered":
        (path / part).write_bytes((path / part).read_bytes().replace(b'"', b"'", 1))
        message = "content_sha256"
    elif damage == "count":
        doc["records"][0]["row_count"] += 1
        (path / MANIFEST_FILE).write_text(json.dumps(doc))
        message = "row_count"
    else:
        export = path / doc["exports"][0]["path"]
        export.write_bytes(export.read_bytes() + b"\n")
        message = "manifest_sha256"
    with pytest.raises(FleetManifestError, match=message):
        read_fleet_dataset(path)


def test_a_directory_without_its_manifest_is_not_a_dataset(tmp_path) -> None:
    with pytest.raises(FleetManifestError, match="not a complete"):
        read_fleet_dataset(tmp_path)


# --- reproducibility and idempotency --------------------------------------------------


def test_exporting_again_writes_nothing_and_a_new_root_gets_the_same_bytes(tmp_path) -> None:
    first = export_fleet_dataset(_job(), tmp_path / "a", part_rows=PART_ROWS)
    before = tree(first.path)
    again = export_fleet_dataset(_job(), tmp_path / "a", part_rows=PART_ROWS)
    assert not again.written and again.manifest == first.manifest
    assert tree(first.path) == before
    other = _export(tmp_path / "b")
    assert other.written and tree(other.path) == before
    built = _built()
    assert {**built.files, MANIFEST_FILE: built.manifest_json()} == before


def test_a_new_run_of_the_same_configuration_exports_the_same_bytes(tmp_path) -> None:
    first = tree(_export(tmp_path / "a").path)
    rerun = run_fleet(MemoryPersistence())
    assert tree(_export(tmp_path / "b", rerun).path) == first


def test_another_export_of_the_same_dataset_is_a_conflict(tmp_path) -> None:
    _export(tmp_path)
    with pytest.raises(FleetExportConflictError, match="never overwritten"):
        _export(tmp_path, part_rows=PART_ROWS + 1)


def test_a_dataset_with_a_damaged_file_is_not_accepted_as_already_exported(tmp_path) -> None:
    path = _export(tmp_path).path
    doc = json.loads((path / MANIFEST_FILE).read_bytes())
    (path / doc["records"][0]["files"][0]["path"]).unlink()
    with pytest.raises(FleetManifestError, match="missing file"):
        _export(tmp_path)


# --- atomicity ------------------------------------------------------------------------


class Interrupted(RuntimeError):
    pass


def _interrupt_after(monkeypatch, writes: int) -> list[str]:
    done: list[str] = []
    original = fleet_export._write

    def write(path: Path, data: bytes) -> None:
        if len(done) == writes:
            raise Interrupted(f"interrupted before {path.name}")
        original(path, data)
        done.append(path.name)

    monkeypatch.setattr(fleet_export, "_write", write)
    return done


@pytest.mark.parametrize("position", ["first", "middle", "manifest", "rename"])
def test_an_interrupted_export_is_never_declared_complete(tmp_path, monkeypatch,
                                                          position) -> None:
    export = _built()
    total = len(export.files) + 1
    if position == "rename":
        def fail(temporary: Path, directory: Path) -> None:
            raise Interrupted("interrupted before the rename")
        monkeypatch.setattr(fleet_export, "_commit", fail)
    else:
        _interrupt_after(monkeypatch, {"first": 0, "middle": total // 2,
                                       "manifest": total - 1}[position])
    with pytest.raises(Interrupted):
        write_fleet_export(tmp_path, export)
    directory = fleet_export.dataset_directory(tmp_path, export.manifest.config)
    assert not directory.exists()
    with pytest.raises(FleetManifestError, match="not a complete"):
        read_fleet_dataset(directory)
    partial = directory.with_name(f".{directory.name}.partial")
    assert partial.is_dir() == (position != "first")
    assert (partial / MANIFEST_FILE).exists() == (position == "rename")
    monkeypatch.undo()
    # A retry removes the partial directory and publishes the complete dataset.
    result = write_fleet_export(tmp_path, export)
    assert result.written and not partial.exists()
    assert tree(result.path) == tree(_export(tmp_path / "clean").path)


# --- refusals ---------------------------------------------------------------------------


def test_a_job_that_is_not_shard_0_of_its_dataset_is_refused() -> None:
    job = fleet_job(MemoryPersistence(), CONFIG, job_id="fleet-wl")
    job.initialize(dict(CONFIG), workload={"arrival": {"kind": "poisson", "rate": 1,
                                                       "per": "PT1H"},
                                           "horizon": {"max_cases": 1}})
    with pytest.raises(FleetExportError, match=shard_job_id(CONFIG)):
        build_fleet_export(job)


def test_an_uninitialized_job_is_refused() -> None:
    with pytest.raises(FleetExportError, match="not initialized"):
        build_fleet_export(fleet_job(MemoryPersistence(), CONFIG))


def test_a_reference_violation_is_refused_unless_asked_to_record_it(tmp_path) -> None:
    store = MemoryPersistence()
    job = run_fleet(store, triggers=12, transactions=False)
    trip = next(entity for entity in store.entities() if entity.entity_type == "fleet_trip")
    broken = replace(trip, attributes={**trip.attributes, "assignment_id": "nowhere"})
    with store.transaction() as uow:
        uow.save_entity(broken)
    with pytest.raises(FleetExportError, match="does not validate"):
        build_fleet_export(job)
    result = _export(tmp_path, job, require_valid=False)
    validation = result.manifest.to_dict()["validation"]["reference"]
    assert not validation["ok"] and validation["verdicts"]["violation"] >= 1
    read_fleet_dataset(result.path)


def test_a_run_without_anomalies_has_only_reference_tables(tmp_path) -> None:
    config = {"population": POPULATION}
    job = run_fleet(MemoryPersistence(), config=config, triggers=12)
    doc = _export(tmp_path, job).manifest.to_dict()
    assert doc["anomalies"] == [] and doc["anomaly_manifest"] is None
    assert {(item["name"], item["variant"]) for item in doc["records"]} == {
        ("telemetry_observation", "reference"), ("validation_diagnostic", "reference")}
    assert doc["validation"]["variants"] == {}


def test_a_telemetry_policy_with_redeliveries_is_recorded_and_validates(tmp_path) -> None:
    policy = TelemetryPolicy(duplicate_rate=0.2, max_duplicate_delay=timedelta(minutes=5),
                             late_rate=0.1, max_late_delay=timedelta(minutes=5))
    result = _export(tmp_path, policy=policy)
    doc = result.manifest.to_dict()
    assert doc["telemetry"]["policy"]["duplicate_rate"] == 0.2
    assert doc["validation"]["reference"]["ok"]
    reference = next(item for item in doc["records"]
                     if item["name"] == "telemetry_observation" and item["variant"] == "reference")
    rows = [json.loads(line) for item in reference["files"]
            for line in (result.path / item["path"]).read_bytes().splitlines()]
    assert any(row["delivery"] == 1 for row in rows)
    shutil.rmtree(result.path)



def test_the_canonical_export_of_a_fleet_job_uses_the_declared_columns(tmp_path) -> None:
    from sose.sinks.canonical_export import export_job

    manifest = export_job(_job(), tmp_path).manifest
    assignment = manifest.schemas()["entity.fleet_assignment"].by_name()
    assert assignment["valid_to"].type == "timestamp" and assignment["valid_to"].nullable
    assert assignment["valid_from"].type == "timestamp" and not assignment["valid_from"].nullable
    fleet = _built()
    ours = json.loads(fleet.files[fleet.manifest.exports[0].path])
    theirs = {entry.schema.name: entry.to_dict() for entry in manifest.datasets}
    # The Fleet export adds datasets; the ones the canonical producer selects are equal.
    for entry in ours["datasets"]:
        if entry["name"] in theirs:
            assert entry == theirs[entry["name"]]


def test_records_of_another_dataset_in_the_same_store_are_not_exported(tmp_path) -> None:
    store = MemoryPersistence()
    job = run_fleet(store, config={"population": POPULATION}, triggers=6, transactions=False)
    tenant = next(entity for entity in store.entities() if entity.entity_type == "fleet_tenant")
    foreign = identity.tenant_id("another-dataset", 0)
    with store.transaction() as uow:
        uow.save_entity(replace(tenant, id=foreign,
                                attributes={**tenant.attributes, "tenant_id": foreign}))
    result = _export(tmp_path, job)
    assert result.manifest.counts["entity.fleet_tenant"] == POPULATION["tenants"]
    canonical = tree(result.path)[result.manifest.exports[0].path.replace(
        "manifest.json", "entity.fleet_tenant.jsonl")]
    assert foreign.encode() not in canonical
