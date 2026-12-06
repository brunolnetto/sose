"""Publish the faulted copy of a canonical export partition, idempotently (TRD-0009 sections 6, 7).

Layout, outside the canonical tree::

    <root>/sose_faults/v1/run_id=<run_id>/next_tick=<next_tick>/profile_id=<profile_id>/
        mode=<faulted|control>/
            <dataset>.faulted.jsonl   faulted rows (canonical JSON Lines)
            <dataset>.ledger.jsonl    one record per injected fault
            <dataset>.ledger.json     ledger envelope: lineage, hashes, expected and measured
            faults.json               partition document, written last (commit marker)

A retry or a restart recomputes the same bytes (nothing depends on attempts,
wall-clock time or row order) and resumes: a file already present with the same
bytes is kept, a missing one is written, and ``faults.json`` is written last. A
published partition is never overwritten: a different document, or a lost or
changed file, is an error. The canonical partition is only read; its digest is
checked before and after.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from sose.export import ExportContractError
from sose.export.faults import FaultProfile

from ..canonical_export.bindings import read_partition
from .build import MARKER, build_faults, to_json

ROOT = "sose_faults"
LAYOUT = "v1"
CANONICAL_ROOT = "sose_export"


class FaultConflictError(ExportContractError):
    """The fault partition already holds different content; it is never overwritten."""


class FaultIsolationError(ExportContractError):
    """The canonical export changed while its faulted copy was built or written."""


@dataclass(frozen=True, slots=True)
class FaultPublishResult:
    path: Path
    document: Mapping
    # False when the same partition was already published, byte for byte.
    written: bool


def fault_partition(root: Path | str, document: Mapping) -> Path:
    mode = "control" if document["control"] else "faulted"
    return (Path(root) / ROOT / LAYOUT / f"run_id={document['run_id']}"
            / f"next_tick={document['next_tick']}" / f"profile_id={document['profile_id']}"
            / f"mode={mode}")


def tree_digest(directory: Path | str) -> str:
    """SHA-256 over every file below ``directory``: relative path and content."""
    directory = Path(directory)
    digest = hashlib.sha256()
    for path in sorted(p for p in directory.rglob("*") if p.is_file()):
        digest.update(path.relative_to(directory).as_posix().encode() + b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def _canonical_tree(partition: Path) -> Path:
    """The ``sose_export`` directory holding ``partition``, or the partition itself."""
    resolved = partition.resolve()
    return next((p for p in resolved.parents if p.name == CANONICAL_ROOT), resolved)


def _refuse_inside(directory: Path, partition: Path) -> None:
    tree = _canonical_tree(partition)
    if directory.resolve().is_relative_to(tree):
        raise FaultIsolationError(
            f"{directory} is inside the canonical export {tree}; a faulted copy is written "
            "outside it"
        )


def _write_atomic(path: Path, data: bytes) -> None:
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_bytes(data)
    os.replace(temporary, path)


def _write_once(path: Path, data: bytes) -> None:
    if path.exists():
        if path.read_bytes() != data:
            raise FaultConflictError(f"{path} holds different content; it is never overwritten")
        return
    _write_atomic(path, data)


def _check_published(directory: Path, document: bytes, files: Mapping[str, bytes]) -> None:
    if (directory / MARKER).read_bytes() != document:
        raise FaultConflictError(f"{directory} is already published with a different document")
    for name, data in files.items():
        path = directory / name
        if not path.is_file() or path.read_bytes() != data:
            raise FaultConflictError(f"published fault file {path} is lost or changed")


def publish_faults(directory: Path, document: bytes, files: Mapping[str, bytes]) -> bool:
    """Write ``files`` and then ``faults.json``; ``False`` if already published."""
    if (directory / MARKER).exists():
        _check_published(directory, document, files)
        return False
    directory.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        _write_once(directory / name, data)
    _write_atomic(directory / MARKER, document)
    return True


def inject_partition(partition: Path | str, profile: FaultProfile, root: Path | str, *,
                     control: bool = False) -> FaultPublishResult:
    """Publish the faulted (or control) copy of the export at ``partition`` under ``root``."""
    partition = Path(partition)
    before = tree_digest(partition)
    manifest_raw, sources = read_partition(partition)
    document, files = build_faults(manifest_raw, sources, profile, control=control)
    directory = fault_partition(root, document)
    _refuse_inside(directory, partition)
    written = publish_faults(directory, to_json(document), files)
    if tree_digest(partition) != before:
        raise FaultIsolationError(f"the canonical export at {partition} changed")
    return FaultPublishResult(directory, document, written)
