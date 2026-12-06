"""Build the faulted copy of one published canonical export (ADR-0015, TRD-0009 section 6).

Pure: the input is the bytes of a published partition (``manifest.json`` and
its dataset files); the output is a partition document and the bytes of every
file of the faulted copy. Nothing here reads persistence or writes a file.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping

from sose.export import DatasetEntry, ExportContractError, Manifest, encode_rows, parse_manifest
from sose.export import validate_dataset_file as read_dataset
from sose.export.faults import (
    DENOMINATORS,
    FaultProfile,
    FaultProfileError,
    apply_faults,
    detect,
    expected_findings,
    ledger_header,
    ledger_rows,
    measure,
)

DOCUMENT = "sose.fault_partition"
DOCUMENT_VERSION = "1.0"
MARKER = "faults.json"


class FaultDetectionError(ExportContractError):
    """An injected fault is not found by the checks, or a found defect has no record."""


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def to_json(document: Mapping) -> bytes:
    """Two-space indent, UTF-8, a final newline (like ``manifest.json``)."""
    return (json.dumps(document, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode()


def file_names(dataset: str) -> tuple[str, str, str]:
    """Faulted rows, ledger rows and the ledger envelope, in write order."""
    return f"{dataset}.faulted.jsonl", f"{dataset}.ledger.jsonl", f"{dataset}.ledger.json"


def _check_targets(profile: FaultProfile, manifest: Manifest) -> None:
    named = {rule.dataset for rule in profile.rules} | set(profile.constraints)
    missing = sorted(named - set(manifest.schemas()))
    if missing:
        raise FaultProfileError(f"the profile names datasets the export does not have: {missing}")


def _source(manifest: Manifest, manifest_sha256: str, entry: DatasetEntry) -> dict:
    """The canonical batch each faulted row comes from (its provenance link)."""
    return {"export_id": manifest.export_id, "manifest_sha256": manifest_sha256,
            "dataset_id": entry.dataset_id, "batch_id": entry.batch_id, "path": entry.path,
            "content_sha256": entry.content_sha256, "row_count": entry.row_count}


def _dataset(profile: FaultProfile, manifest: Manifest, manifest_sha256: str,
             entry: DatasetEntry, raw: bytes, control: bool) -> tuple[dict, dict[str, bytes]]:
    rows = read_dataset(entry, raw, run=manifest.run.run_id)
    cut = {"next_tick": manifest.cut.next_tick, "logical_time": manifest.cut.logical_time}
    result = apply_faults(profile, entry.schema, rows, **cut, control=control)
    found = detect(profile, entry.schema, result.rows, logical_time=cut["logical_time"])
    if found != expected_findings(result.ledger):
        raise FaultDetectionError(f"{entry.schema.name}: detected defects differ from the ledger")
    envelope = ledger_header(profile, entry.schema, rows, result, **cut, control=control)
    envelope["source"] = _source(manifest, manifest_sha256, entry)
    envelope["measured"] = measure(profile, entry.schema, result.rows,
                                   logical_time=cut["logical_time"]).to_dict()
    envelope["denominators"] = dict(DENOMINATORS)
    faulted, ledger, header = file_names(entry.schema.name)
    files = {faulted: encode_rows(result.rows), ledger: encode_rows(ledger_rows(result.ledger)),
             header: to_json(envelope)}
    return envelope, files


def build_faults(manifest_raw: bytes, sources: Mapping[str, bytes], profile: FaultProfile, *,
                 control: bool = False) -> tuple[dict, dict[str, bytes]]:
    """The partition document and the files of the faulted copy, by file name.

    Each dataset of the export is copied: datasets without a rule get only the
    ingestion stamp. The document lists every file's SHA-256; it is the commit
    marker and is written last.
    """
    manifest = parse_manifest(json.loads(manifest_raw))
    _check_targets(profile, manifest)
    manifest_sha256 = sha256(manifest_raw)
    files: dict[str, bytes] = {}
    datasets = []
    for entry in manifest.datasets:
        if entry.path not in sources:
            raise ExportContractError(f"{entry.path} is listed by the manifest but missing")
        envelope, written = _dataset(profile, manifest, manifest_sha256, entry,
                                     sources[entry.path], control)
        files.update(written)
        datasets.append({"name": entry.schema.name, "ledger_batch_id": envelope["ledger_batch_id"],
                         "fault_count": envelope["fault_count"],
                         "files": {name: sha256(data) for name, data in written.items()}})
    document = {
        "document": DOCUMENT, "document_version": DOCUMENT_VERSION,
        "export_id": manifest.export_id, "manifest_sha256": manifest_sha256,
        "run_id": manifest.run.run_id, "next_tick": manifest.cut.next_tick,
        "logical_time": manifest.cut.logical_time, "control": control,
        "profile_id": profile.profile_id, "profile_sha256": profile.sha256,
        "profile": profile.to_dict(), "datasets": datasets,
    }
    return document, files
