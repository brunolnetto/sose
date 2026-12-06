"""Publish one export under the contract layout, idempotently (sections 7 and 8).

Dataset files are written first and ``manifest.json`` last, as the commit
marker. Every file is written to a temporary name and renamed into place. A
batch already present with the same content is a no-op; the same ``batch_id``
with different content is a determinism bug and fails, never overwrites.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path

from sose.export import ExportContractError, Manifest, parse_manifest
from sose.export.schema import major

MANIFEST = "manifest.json"


class ExportConflictError(ExportContractError):
    """The target already holds this cut with different content (section 8, rule 2)."""


@dataclass(frozen=True, slots=True)
class PublishResult:
    manifest: Manifest
    path: Path
    # False when the cut was already published with identical batches.
    written: bool


def partition(root: Path, manifest: Manifest) -> Path:
    """``<root>/sose_export/v<major>/run_id=<run_id>/next_tick=<next_tick>/``."""
    return (Path(root) / "sose_export" / f"v{major(manifest.contract_version)}"
            / f"run_id={manifest.run.run_id}" / f"next_tick={manifest.cut.next_tick}")


def _write_atomic(path: Path, data: bytes) -> None:
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_bytes(data)
    os.replace(temporary, path)


def _batches(manifest: Manifest) -> dict[str, tuple[str, str]]:
    return {entry.schema.name: (entry.batch_id, entry.content_sha256)
            for entry in manifest.datasets}


def _check_published(directory: Path, manifest: Manifest) -> Manifest:
    existing = parse_manifest(json.loads((directory / MANIFEST).read_text(encoding="utf-8")))
    if existing.export_id != manifest.export_id or _batches(existing) != _batches(manifest):
        raise ExportConflictError(
            f"export {manifest.export_id} is already published at {directory} with different "
            "batches; a cut is never overwritten"
        )
    for entry in existing.datasets:
        _check_file(directory / entry.path, entry.content_sha256)
    return existing


def _check_file(path: Path, content_sha256: str) -> None:
    if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != content_sha256:
        raise ExportConflictError(f"published dataset {path} does not match its manifest")


def _write_dataset(path: Path, data: bytes) -> None:
    if path.exists():
        if path.read_bytes() != data:
            raise ExportConflictError(
                f"{path} holds different content for the same batch; it is never overwritten"
            )
        return
    _write_atomic(path, data)


def publish(root: Path, manifest: Manifest, files: dict[str, bytes]) -> PublishResult:
    """Write ``files`` (by manifest path) and then the manifest, unless already published."""
    directory = partition(root, manifest)
    if (directory / MANIFEST).exists():
        return PublishResult(_check_published(directory, manifest), directory, written=False)
    directory.mkdir(parents=True, exist_ok=True)
    for entry in manifest.datasets:
        _write_dataset(directory / entry.path, files[entry.path])
    _write_atomic(directory / MANIFEST, manifest.to_json())
    return PublishResult(manifest, directory, written=True)
