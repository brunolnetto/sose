"""#707 PR 2: faults injected into a copy of a published canonical export.

A real run (owner-stamped resource grants, so the export holds ``resource_interval``,
``resource_occupancy`` and ``job_trigger`` datasets) is exported, then copied with a
fault profile under ``sose_faults/``. Each test pins one acceptance criterion: the
store and the canonical export stay byte-identical, the same inputs give the same
bytes, every fault type is present, located by the checks and linked to its original
record, a retry or restart neither duplicates nor loses a fault record, and the
control copy is a clean, comparable baseline.
"""
from __future__ import annotations

import json
import os
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from sose.backends.simpy import SimPyBackend
from sose.cli import run_cli
from sose.core.resources import DurableResourceManager
from sose.core.runtime import ResourceDefinition
from sose.export import ExportContractError, parse_manifest, validate_dataset_file
from sose.export.faults import (
    DENOMINATORS,
    FAULTS,
    METRICS,
    FaultProfileError,
    detect,
    expected_findings,
    measure,
    parse_profile,
)
from sose.export.faults.inject import FaultRecord
from sose.persistence.memory import MemoryPersistence
from sose.sinks.canonical_export import export_run
from sose.sinks.fault_export import (
    MARKER,
    FaultConflictError,
    FaultDetectionError,
    FaultIsolationError,
    inject_partition,
    load_profile,
    tree_digest,
)
from sose.sinks.fault_export import build as build_module
from sose.sinks.fault_export import publish as publish_module
from tests.support.canonical_export import OWNER, T0, state

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
OCC = "resource_occupancy.dock"
GRANTS = 40


def _rule(rule_id: str, fault: str, rate: float = 0.25, **params) -> dict:
    return {"rule_id": rule_id, "fault": fault, "dataset": OCC, "rate": rate, **params}


RULES = [
    _rule("dup", "duplicate", copies=1),
    _rule("late", "late_arrival", delay_seconds=900),
    _rule("null-acquired", "missing_value", column="acquired_at"),
    _rule("absent-request", "missing_value", column="request_id", variant="absent"),
    _rule("bad-phase", "invalid_value", column="phase", value="lost"),
    _rule("capacity-type", "schema_violation", column="capacity", variant="type_mismatch",
          value="one"),
    _rule("extra", "schema_violation", column="legacy_flag", variant="unexpected_column",
          value=True),
]


def _profile(rules=None, **overrides):
    doc = {
        "profile": "sose.fault_profile", "profile_version": "1.0", "name": "dq-occupancy",
        "revision": 1, "seed": 7, "ingestion_column": "ingested_at",
        "constraints": {OCC: {"phase": {"enum": ["occupying", "released"]},
                              "capacity": {"min": 1, "max": 1}}},
        "rules": RULES if rules is None else rules,
    }
    doc.update(overrides)
    return parse_profile(doc)


# --- a real run and its canonical export ---------------------------------------------


def _memory(location):
    store = MemoryPersistence()
    return lambda: store


def _sqlite(location):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    return lambda: SQLiteIncrementalPersistence(location / "store.sqlite3")


def _postgres(location):
    from sose.persistence.postgres import PostgresPersistence

    namespace = f"flt_{uuid4().hex[:12]}"
    return lambda: PostgresPersistence(DSN, namespace=namespace)


BACKENDS = [
    pytest.param(_memory, id="memory"),
    pytest.param(_sqlite, id="sqlite"),
    pytest.param(_postgres, id="postgres",
                 marks=pytest.mark.skipif(not DSN, reason="SOSE_TEST_POSTGRES_DSN required")),
]


def _close(store) -> None:
    if not isinstance(store, MemoryPersistence):
        store.close()


def _run(store):
    """``GRANTS`` requests on a one-slot dock, each released in turn but the last."""
    with store.transaction() as uow:
        uow.save_resource_definition(ResourceDefinition("dock", capacity=1))
        uow.save_job_state(state())
    backend = SimPyBackend(origin=T0)
    manager = DurableResourceManager(store, owner_id=OWNER)
    manager.rebuild_backend(backend)
    for index in range(GRANTS):
        manager.ensure_requested(backend, resource_name="dock", request_id=f"r-{index:02d}",
                                 requested_at=T0, priority=index % 3)
    for index in range(1, GRANTS):
        moment = T0 + timedelta(minutes=5 * index)
        backend.run_until(moment)
        (held,) = store.resource_reservations()
        manager.release(backend, held.reservation_id)
        backend.run_until(moment)
    return store


def _exported(tmp_path, factory=_memory):
    location = tmp_path / "store"
    location.mkdir(parents=True)
    store = _run(factory(location)())
    partition = export_run(store, store, job_id=OWNER, root=tmp_path / "canonical").path
    return store, partition


def _canonical_rows(partition: Path) -> dict[str, list[dict]]:
    manifest = parse_manifest(json.loads((partition / "manifest.json").read_text("utf-8")))
    return {entry.schema.name: validate_dataset_file(
        entry, (partition / entry.path).read_bytes(), run=manifest.run.run_id)
        for entry in manifest.datasets}


def _read(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text("utf-8").splitlines()]


def _ledger(directory: Path, dataset: str) -> list[FaultRecord]:
    return [FaultRecord(**row) for row in _read(directory / f"{dataset}.ledger.jsonl")]


def _store_digest(store, location: Path) -> str:
    """The authoritative store as bytes: the SQLite file, or a dump of every family."""
    if isinstance(store, MemoryPersistence):
        families = (store.job_state(OWNER), store.events(), store.resource_definitions(),
                    store.resource_demands(), store.resource_reservations(),
                    store.resource_release_intents(), store.resource_occupancies())
        return repr(families)
    return tree_digest(location)


# --- isolation ------------------------------------------------------------------------


@pytest.mark.parametrize("factory", [_memory, _sqlite], ids=["memory", "sqlite"])
def test_injection_leaves_the_store_and_the_canonical_export_byte_identical(tmp_path, factory):
    store, partition = _exported(tmp_path, factory)
    _close(store)
    canonical = tree_digest(tmp_path / "canonical")
    authoritative = _store_digest(store, tmp_path / "store")
    for control in (False, True, False):                     # faulted, control, retry
        inject_partition(partition, _profile(), tmp_path / "faults", control=control)
    assert tree_digest(tmp_path / "canonical") == canonical
    assert _store_digest(store, tmp_path / "store") == authoritative
    assert not list((tmp_path / "canonical").rglob("*faulted*"))


def test_a_fault_root_inside_the_canonical_export_is_refused(tmp_path):
    _, partition = _exported(tmp_path)
    canonical = tree_digest(tmp_path / "canonical")
    for root in (partition, tmp_path / "canonical" / "sose_export"):
        with pytest.raises(FaultIsolationError, match="inside the canonical export"):
            inject_partition(partition, _profile(), root)
    assert tree_digest(tmp_path / "canonical") == canonical


def test_a_write_into_the_canonical_partition_is_caught(tmp_path, monkeypatch):
    _, partition = _exported(tmp_path)
    publish = publish_module.publish_faults

    def leaking(directory, document, files):
        (partition / "leak.jsonl").write_bytes(b"{}\n")
        return publish(directory, document, files)

    monkeypatch.setattr(publish_module, "publish_faults", leaking)
    with pytest.raises(FaultIsolationError, match="changed"):
        inject_partition(partition, _profile(), tmp_path / "faults")


# --- semantics, provenance and detection ----------------------------------------------


def test_every_fault_type_is_published_and_detected_from_the_files(tmp_path):
    _, partition = _exported(tmp_path)
    profile = _profile()
    result = inject_partition(partition, profile, tmp_path / "faults")
    assert result.written and (result.path / MARKER).is_file()
    ledger = _ledger(result.path, OCC)
    assert {record.fault for record in ledger} == set(FAULTS)
    assert {record.variant for record in ledger} == {
        "copy", "late", "null", "absent", "constraint", "type_mismatch", "unexpected_column"}
    rows = _read(result.path / f"{OCC}.faulted.jsonl")
    schema = parse_manifest(json.loads((partition / "manifest.json").read_text())).schemas()[OCC]
    cut = result.document["logical_time"]
    assert detect(profile, schema, rows, logical_time=cut) == expected_findings(ledger)
    envelope = json.loads((result.path / f"{OCC}.ledger.json").read_text())
    measured = measure(profile, schema, rows, logical_time=cut).to_dict()
    assert envelope["measured"] == measured
    assert {name: measured[name]["numerator"] for name in METRICS} == envelope["expected"]
    assert envelope["fault_count"] == len(ledger) and envelope["output_rows"] == len(rows)


def test_a_known_anomaly_is_injected_and_found_on_its_exact_cells(tmp_path):
    """One rule fires on every row: the checks find exactly those cells, nothing else."""
    _, partition = _exported(tmp_path)
    profile = _profile([_rule("bad-phase", "invalid_value", 1.0, column="phase", value="lost")])
    result = inject_partition(partition, profile, tmp_path / "faults")
    source = _canonical_rows(partition)[OCC]
    rows = _read(result.path / f"{OCC}.faulted.jsonl")
    schema = parse_manifest(json.loads((partition / "manifest.json").read_text())).schemas()[OCC]
    found = detect(profile, schema, rows, logical_time=result.document["logical_time"])
    assert [(f.metric, f.output_index, f.column) for f in found] == [
        ("validity", index, "phase") for index in range(GRANTS)]
    assert [row["phase"] for row in rows] == ["lost"] * GRANTS
    assert [record.before for record in _ledger(result.path, OCC)] == [
        row["phase"] for row in source]


def test_every_fault_links_to_its_original_canonical_record(tmp_path):
    _, partition = _exported(tmp_path)
    result = inject_partition(partition, _profile(), tmp_path / "faults")
    manifest = parse_manifest(json.loads((partition / "manifest.json").read_text()))
    entry = next(e for e in manifest.datasets if e.schema.name == OCC)
    envelope = json.loads((result.path / f"{OCC}.ledger.json").read_text())
    assert envelope["source"] == {
        "export_id": manifest.export_id, "manifest_sha256": result.document["manifest_sha256"],
        "dataset_id": entry.dataset_id, "batch_id": entry.batch_id, "path": entry.path,
        "content_sha256": entry.content_sha256, "row_count": GRANTS}
    assert envelope["source_sha256"] == entry.content_sha256
    originals = {row["occupancy_id"]: row for row in _canonical_rows(partition)[OCC]}
    rows = _read(result.path / f"{OCC}.faulted.jsonl")
    for record in _ledger(result.path, OCC):
        original, row = originals[record.row_key["occupancy_id"]], rows[record.output_index]
        assert record.row_key == {key: original[key] for key in entry.schema.row_key}
        assert row["occupancy_id"] == original["occupancy_id"]
        assert row["batch_id"] == entry.batch_id == original["batch_id"]
        if record.fault == "duplicate":
            assert {k: v for k, v in row.items() if k != "ingested_at"} == original
        elif record.fault == "late_arrival":                  # ingestion lateness only
            assert record.before == envelope["logical_time"] < row["ingested_at"]
            assert row["acquired_at"] in {original["acquired_at"], None}
        elif record.column in original:
            assert record.before == original[record.column]
        else:
            assert (record.before, row[record.column]) == (None, record.after)


def test_published_metrics_use_the_declared_denominators(tmp_path):
    _, partition = _exported(tmp_path)
    result = inject_partition(partition, _profile(), tmp_path / "faults")
    schema = parse_manifest(json.loads((partition / "manifest.json").read_text())).schemas()[OCC]
    rows = _read(result.path / f"{OCC}.faulted.jsonl")
    envelope = json.loads((result.path / f"{OCC}.ledger.json").read_text())
    assert envelope["denominators"] == dict(DENOMINATORS)
    columns = schema.by_name()
    typed = sum(isinstance(row.get("phase"), str) for row in rows) + sum(
        type(row.get("capacity")) is int for row in rows)
    required = sum(not column.nullable for column in columns.values())
    delivered = len(rows)
    assert delivered > GRANTS                               # duplicates are counted, not removed
    assert {name: ratio["denominator"] for name, ratio in envelope["measured"].items()} == {
        "completeness": delivered * required, "validity": typed, "uniqueness": delivered,
        "freshness": delivered, "conformance": delivered}


def test_a_check_that_misses_an_injected_fault_fails_the_publish(tmp_path, monkeypatch):
    _, partition = _exported(tmp_path)
    monkeypatch.setattr(build_module, "detect", lambda *args, **kwargs: ())
    with pytest.raises(FaultDetectionError, match="differ from the ledger"):
        inject_partition(partition, _profile(), tmp_path / "faults")
    assert not (tmp_path / "faults").exists()


# --- determinism, retry and restart ---------------------------------------------------


def test_same_seed_profile_and_run_publish_the_same_bytes(tmp_path):
    _, first = _exported(tmp_path / "a")
    _, second = _exported(tmp_path / "b")                  # an independent run, same history
    one = inject_partition(first, _profile(), tmp_path / "a" / "faults")
    two = inject_partition(second, _profile(), tmp_path / "b" / "faults")
    assert tree_digest(one.path) == tree_digest(two.path)
    other = inject_partition(first, _profile(seed=8), tmp_path / "c")
    assert {r.fault_id for r in _ledger(other.path, OCC)} != {
        r.fault_id for r in _ledger(one.path, OCC)}


def test_retry_after_a_crash_neither_duplicates_nor_loses_fault_records(tmp_path, monkeypatch):
    _, partition = _exported(tmp_path)
    clean = inject_partition(partition, _profile(), tmp_path / "clean")
    total = len(list(clean.path.iterdir()))                     # one rename per file
    replace = os.replace
    for crash_at in range(1, total + 1):
        calls = []

        def crashing(source, target, crash_at=crash_at, calls=calls):
            calls.append(target)
            if len(calls) == crash_at:
                raise OSError("worker died")
            replace(source, target)

        root = tmp_path / f"crash-{crash_at}"
        monkeypatch.setattr(publish_module.os, "replace", crashing)
        with pytest.raises(OSError, match="worker died"):
            inject_partition(partition, _profile(), root)
        monkeypatch.setattr(publish_module.os, "replace", replace)
        retried = inject_partition(partition, _profile(), root)
        assert retried.written and tree_digest(retried.path) == tree_digest(clean.path)
        assert not [p for p in retried.path.iterdir() if p.name.endswith(".tmp")]
        ledger = _ledger(retried.path, OCC)
        assert len({r.fault_id for r in ledger}) == len(ledger) == _ledger_count(retried)
    again = inject_partition(partition, _profile(), tmp_path / "clean")
    assert not again.written and tree_digest(again.path) == tree_digest(clean.path)


def _ledger_count(result) -> int:
    return next(d["fault_count"] for d in result.document["datasets"] if d["name"] == OCC)


@pytest.mark.parametrize("factory", BACKENDS)
def test_restart_republishes_nothing_and_keeps_the_same_bytes(tmp_path, factory):
    location = tmp_path / "store"
    location.mkdir()
    open_store = factory(location)
    store = _run(open_store())
    partition = export_run(store, store, job_id=OWNER, root=tmp_path / "canonical").path
    first = inject_partition(partition, _profile(), tmp_path / "faults")
    _close(store)
    restarted = open_store()                                   # a new process, same store
    again = export_run(restarted, restarted, job_id=OWNER, root=tmp_path / "canonical")
    assert not again.written and again.path == partition
    second = inject_partition(again.path, _profile(), tmp_path / "faults")
    assert not second.written and second.document == first.document
    assert len(_ledger(second.path, OCC)) == _ledger_count(first)
    _close(restarted)


def test_a_published_partition_is_never_overwritten(tmp_path):
    _, partition = _exported(tmp_path)
    result = inject_partition(partition, _profile(), tmp_path / "faults")
    ledger = result.path / f"{OCC}.ledger.jsonl"
    original = ledger.read_bytes()
    ledger.write_bytes(original + b"{}\n")                       # a duplicated record
    with pytest.raises(FaultConflictError, match="lost or changed"):
        inject_partition(partition, _profile(), tmp_path / "faults")
    ledger.unlink()                                              # a lost ledger
    with pytest.raises(FaultConflictError, match="lost or changed"):
        inject_partition(partition, _profile(), tmp_path / "faults")
    ledger.write_bytes(original)
    changed = _profile(seed=99)                                  # same id, other content
    with pytest.raises(FaultConflictError, match="different document"):
        inject_partition(partition, changed, tmp_path / "faults")
    (result.path / MARKER).unlink()                              # unmarked, stale files
    with pytest.raises(FaultConflictError, match="never overwritten"):
        inject_partition(partition, changed, tmp_path / "faults")


# --- the fault-free baseline ----------------------------------------------------------


def test_the_control_copy_is_clean_and_comparable(tmp_path):
    _, partition = _exported(tmp_path)
    profile = _profile()
    faulted = inject_partition(partition, profile, tmp_path / "faults")
    control = inject_partition(partition, profile, tmp_path / "faults", control=True)
    assert control.path.name == "mode=control" and faulted.path.name == "mode=faulted"
    assert control.path.parent == faulted.path.parent
    canonical = _canonical_rows(partition)
    for name, source in canonical.items():
        envelope = json.loads((control.path / f"{name}.ledger.json").read_text())
        assert envelope["fault_count"] == 0 and _read(control.path / f"{name}.ledger.jsonl") == []
        assert all(ratio is None or ratio["numerator"] == 0
                   for ratio in envelope["measured"].values())
        rows = _read(control.path / f"{name}.faulted.jsonl")
        assert [{k: v for k, v in row.items() if k != "ingested_at"} for row in rows] == source
    # Faulted and control rows differ only where the ledger says so.
    touched = {r.output_index for r in _ledger(faulted.path, OCC)}
    by_key = {row["occupancy_id"]: row for row in _read(control.path / f"{OCC}.faulted.jsonl")}
    untouched = [row for index, row in enumerate(_read(faulted.path / f"{OCC}.faulted.jsonl"))
                 if index not in touched]
    assert untouched and all(row == by_key[row["occupancy_id"]] for row in untouched)


# --- refusals and the command line ----------------------------------------------------


def test_profiles_and_partitions_that_do_not_fit_are_refused(tmp_path):
    _, partition = _exported(tmp_path)
    other = _profile([{**RULES[0], "dataset": "resource_occupancy.crane"}], constraints={})
    with pytest.raises(FaultProfileError, match="does not have"):
        inject_partition(partition, other, tmp_path / "faults")
    (partition / f"{OCC}.jsonl").unlink()
    with pytest.raises(ExportContractError, match="missing"):
        inject_partition(partition, _profile(), tmp_path / "faults")
    assert not (tmp_path / "faults").exists()


def test_the_inject_faults_command(tmp_path, capsys):
    _, partition = _exported(tmp_path)
    profile_file = tmp_path / "profile.json"
    profile_file.write_text(json.dumps(_profile().to_dict()), encoding="utf-8")
    args = ["inject-faults", "--export", str(partition), "--profile", str(profile_file),
            "--output", str(tmp_path / "faults")]
    assert run_cli(args) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["written"] and not summary["control"]
    assert summary["datasets"][OCC] > 0 and summary["datasets"]["job_trigger"] == 0
    assert run_cli([*args, "--control"]) == 0
    assert json.loads(capsys.readouterr().out)["control"]
    assert load_profile(profile_file) == _profile()
    for text, match in (("{", "not JSON"), ("[]", "JSON object")):
        profile_file.write_text(text, encoding="utf-8")
        with pytest.raises(FaultProfileError, match=match):
            load_profile(profile_file)
    assert run_cli(args) == 2
