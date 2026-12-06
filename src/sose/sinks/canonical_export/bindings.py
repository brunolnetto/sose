"""Write and check the dataset bindings manifest of a published export (#753).

The bindings document is written outside the export partition, so the
partition's files and its commit marker (``manifest.json``, written last) stay
exactly as the canonical export contract lays them out.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from pathlib import Path

from sose.export import AttributeColumn, ExportContractError, Manifest, parse_manifest
from sose.export.bindings import build_bindings, check_bindings, to_json

from .writer import MANIFEST


def read_partition(directory: Path | str) -> tuple[bytes, dict[str, bytes]]:
    """``manifest.json`` bytes and each dataset file's bytes, by manifest path."""
    directory = Path(directory)
    manifest_path = directory / MANIFEST
    if not manifest_path.is_file():
        raise ExportContractError(f"{directory} has no {MANIFEST}: not a published export")
    raw = manifest_path.read_bytes()
    manifest = parse_manifest(json.loads(raw))
    files = {entry.path: (directory / entry.path).read_bytes()
             for entry in manifest.datasets if (directory / entry.path).is_file()}
    return raw, files


def partition_bindings(directory: Path | str,
                       declared: Iterable[AttributeColumn] = ()) -> dict:
    """The bindings document of the export published at ``directory``, checked."""
    raw, files = read_partition(directory)
    manifest = parse_manifest(json.loads(raw))
    document = build_bindings(manifest, manifest_sha256=hashlib.sha256(raw).hexdigest(),
                              declared=declared)
    check_bindings(document, raw, files)
    return document


def write_bindings(directory: Path | str, output: Path | str,
                   declared: Iterable[AttributeColumn] = ()) -> dict:
    """Write the bindings document of the export at ``directory`` to ``output``."""
    document = partition_bindings(directory, declared)
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(to_json(document))
    return document


def check_published_bindings(bindings: Path | str, directory: Path | str) -> Manifest:
    """Fail unless the bindings file agrees with the export published at ``directory``."""
    document = json.loads(Path(bindings).read_text(encoding="utf-8"))
    raw, files = read_partition(directory)
    return check_bindings(document, raw, files)
