"""#751: layout and idempotent publication of an export (contract sections 7, 8)."""
from __future__ import annotations

import pytest

from sose.sinks.canonical_export import ExportConflictError, build_export, export_run, partition
from sose.sinks.canonical_export.run import select_run
from sose.sinks.canonical_export.source import ExportSource
from sose.sinks.canonical_export.writer import MANIFEST, publish
from tests.support.canonical_export import OWNER, Store, entity, state, transition

EVENTS = (transition("c1", "new", "open"), transition("c1", "open", "done", tick=1))


def _store(size=3):
    return Store(states=[state()], events=EVENTS, entities=[entity("c1", size=size)])


def _built(size=3):
    store = _store(size)
    source = ExportSource(persistence=store, state=state(),
                          records=select_run(EVENTS, store, owner_id=OWNER))
    return build_export(source, namespace="sose")


def _snapshot(root):
    return {path.relative_to(root): path.read_bytes() for path in sorted(root.rglob("*"))
            if path.is_file()}


def test_files_land_in_the_hive_partition_with_the_manifest_last(tmp_path):
    result = export_run(_store(), _store(), job_id=OWNER, root=tmp_path)
    run_id = result.manifest.run.run_id
    assert result.written
    assert result.path == tmp_path / "sose_export" / "v1" / f"run_id={run_id}" / "next_tick=3"
    assert sorted(p.name for p in result.path.iterdir()) == [
        "entity.case.jsonl", "job_trigger.jsonl", MANIFEST, "state_entry.case.jsonl",
    ]
    assert (result.path / MANIFEST).read_bytes() == result.manifest.to_json()
    assert partition(tmp_path, result.manifest) == result.path


def test_re_exporting_the_same_cut_is_a_byte_identical_no_op(tmp_path):
    first = export_run(_store(), _store(), job_id=OWNER, root=tmp_path)
    before = _snapshot(tmp_path)
    again = export_run(_store(), _store(), job_id=OWNER, root=tmp_path)
    assert not again.written and again.manifest == first.manifest
    assert _snapshot(tmp_path) == before


def test_the_same_batch_with_different_content_is_never_overwritten(tmp_path):
    manifest, files = _built()
    publish(tmp_path, manifest, files)
    before = _snapshot(tmp_path)
    other, other_files = _built(size=4)
    assert other.export_id == manifest.export_id
    with pytest.raises(ExportConflictError, match="different batches"):
        publish(tmp_path, other, other_files)
    assert _snapshot(tmp_path) == before


def test_a_tampered_published_file_is_reported_not_rewritten(tmp_path):
    manifest, files = _built()
    result = publish(tmp_path, manifest, files)
    (result.path / "entity.case.jsonl").write_bytes(b"{}\n")
    with pytest.raises(ExportConflictError, match="does not match its manifest"):
        publish(tmp_path, manifest, files)


def test_a_crashed_export_resumes_over_identical_files_only(tmp_path):
    manifest, files = _built()
    directory = partition(tmp_path, manifest)
    directory.mkdir(parents=True)
    (directory / "entity.case.jsonl").write_bytes(files["entity.case.jsonl"])
    assert publish(tmp_path, manifest, files).written

    other_root = tmp_path / "other"
    directory = partition(other_root, manifest)
    directory.mkdir(parents=True)
    (directory / "entity.case.jsonl").write_bytes(b"stale\n")
    with pytest.raises(ExportConflictError, match="never overwritten"):
        publish(other_root, manifest, files)
    assert not (directory / MANIFEST).exists()
