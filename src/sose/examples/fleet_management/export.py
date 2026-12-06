"""Export a Fleet workload run as a Fleet dataset (#777, ``docs/examples/fleet-management/export.md``).

``export_fleet_dataset(job, root)`` writes, under
``<root>/sose_fleet/v1/fleet_dataset_id=<fleet_dataset_id>/``:

1. the run's canonical export (ADR-0013), built by the canonical producer
   (``build_export``) with the Fleet attribute columns and the Fleet records no
   transition names (``export_records.entity_builder``), under its own layout;
2. the record tables (``export_records``): telemetry, corrupted variants, anomaly
   ledgers and validation diagnostics, partitioned by tenant (``export_files``);
3. ``fleet_manifest.json`` (contract 1.1, ``dataset.py``), written last.

**Atomicity.** Everything is written into a sibling temporary directory
``.fleet_dataset_id=<id>.partial``, which is renamed to the dataset directory only
after ``fleet_manifest.json`` is written. A reader sees either no dataset or a complete
one: an interrupted export leaves only the temporary directory, which the next export
removes and rebuilds. **Idempotency.** Every byte follows from the run's committed
state, its configuration and the export parameters, never from wall-clock time or
attempts (the manifest's ``producer.version`` aside). Exporting again finds the
dataset directory, checks that its manifest is byte-identical and verifies it, and
writes nothing; a different manifest for the same ``fleet_dataset_id`` is a conflict,
never an overwrite.

The job's identity is part of the contract: a Fleet dataset's shard 0 is the job
``fleet_job_id(fleet_dataset_id, 0)`` (``shard_job_id``), so the run is created with
that id. The export reads the store; it never runs a tick or writes to it.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sose import __version__
from sose.export import ExportContractError, Manifest
from sose.sinks.canonical_export import DATASET_BUILDERS, ExportSource, build_export, partition
from sose.sinks.canonical_export.producer import run_namespace
from sose.sinks.canonical_export.run import require_committed_cut, select_run

from . import identity
from .config import FleetDatasetConfig
from .dataset import (
    MANIFEST_FILE,
    ExportRef,
    FleetManifest,
    FleetManifestError,
    build_fleet_manifest,
    export_path,
    parse_fleet_manifest,
    verify_fleet_dataset,
)
from .domain_config import FleetDomainConfig
from .export_files import DEFAULT_PART_ROWS, encode_table
from .export_records import build_records, entity_builder, run_data
from .export_schemas import EXPORT_ATTRIBUTES, PARTITION_KEY
from .telemetry import TelemetryPolicy
from .telemetry_generation import DEFAULT_POLICY
from .workload_telemetry import job_runtime

ROOT = "sose_fleet"
LAYOUT = "v1"
PRODUCER = {"name": "sose", "version": __version__}


class FleetExportError(ValueError):
    """The run cannot be exported as a Fleet dataset."""


class FleetExportConflictError(FleetExportError):
    """The dataset directory already holds a different export; it is never overwritten."""


def shard_job_id(config: FleetDomainConfig | Mapping[str, Any]) -> str:
    """The job id a Fleet run must have to be shard 0 of its dataset."""
    domain = config if isinstance(config, FleetDomainConfig) else \
        FleetDomainConfig.model_validate(dict(config))
    return identity.fleet_job_id(identity.fleet_dataset_id(domain.dataset()), 0)


def dataset_directory(root: Path | str, config: FleetDatasetConfig) -> Path:
    return (Path(root) / ROOT / LAYOUT
            / f"fleet_dataset_id={identity.fleet_dataset_id(config)}")


def _write(path: Path, data: bytes) -> None:
    """Write one file of the temporary directory (a test hook for interruptions)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def _commit(temporary: Path, directory: Path) -> None:
    """Publish the complete temporary directory: one rename (a test hook)."""
    os.rename(temporary, directory)


@dataclass(frozen=True)
class FleetExport:
    """A built export: the manifest and the bytes of every file, by relative path."""

    manifest: FleetManifest
    files: Mapping[str, bytes]

    def manifest_json(self) -> bytes:
        return (json.dumps(self.manifest.to_dict(), indent=2, ensure_ascii=False) + "\n"
                ).encode("utf-8")


@dataclass(frozen=True)
class FleetExportResult:
    manifest: FleetManifest
    path: Path
    # False when the dataset was already exported with an identical manifest.
    written: bool


def _canonical(job: Any, config: FleetDatasetConfig, tenants: tuple[str, ...],
               namespace: str | None) -> tuple[Manifest, dict[str, bytes]]:
    state = job.state()
    records = select_run(job.persistence.events(), job.domain_persistence, owner_id=job.job_id)
    source = ExportSource(persistence=job.persistence, state=state, records=records,
                          attribute_columns=EXPORT_ATTRIBUTES)
    return build_export(source, namespace=run_namespace(job.persistence, namespace),
                        builders=(*DATASET_BUILDERS, entity_builder(tenants)))


def _ref(manifest: Manifest, files: Mapping[str, bytes]) -> tuple[ExportRef, dict[str, bytes]]:
    directory = str(partition(Path("."), manifest).as_posix())
    raw = manifest.to_json()
    run = manifest.run
    ref = ExportRef(shard=0, store_namespace=run.store_namespace, job_id=run.job_id,
                    run_id=run.run_id, export_id=manifest.export_id,
                    next_tick=manifest.cut.next_tick,
                    path=export_path(run.run_id, manifest.cut.next_tick),
                    manifest_sha256=hashlib.sha256(raw).hexdigest())
    written = {f"{directory}/{name}": data for name, data in files.items()}
    written[ref.path] = raw
    return ref, written


def _config(job: Any) -> FleetDatasetConfig:
    state = require_committed_cut(job.state())
    config = FleetDomainConfig.model_validate_json(state.config_json)
    if job.job_id != shard_job_id(config):
        raise FleetExportError(
            f"job {job.job_id!r} is not shard 0 of its dataset; create the run with "
            f"job_id={shard_job_id(config)!r} (export.shard_job_id)")
    return config.dataset()


def build_fleet_export(job: Any, *, policy: TelemetryPolicy = DEFAULT_POLICY,
                       part_rows: int = DEFAULT_PART_ROWS, namespace: str | None = None,
                       require_valid: bool = True) -> FleetExport:
    """Build every file of the export in memory; nothing is written.

    With ``require_valid`` (the default) a run whose reference data has a validation
    violation is refused: a violation is a generator bug, never an intended anomaly.
    """
    try:
        config = _config(job)
    except ExportContractError as exc:
        raise FleetExportError(str(exc)) from exc
    dataset = identity.fleet_dataset_id(config)
    tenants = tuple(sorted(identity.tenant_id(dataset, index)
                           for index in range(config.population.tenants)))
    canonical, canonical_files = _canonical(job, config, tenants, namespace)
    ref, files = _ref(canonical, canonical_files)
    engine, _ = job_runtime(job)
    records = build_records(run_data(engine, config, tenants, policy))
    if require_valid and not records.reference_validation["ok"]:
        raise FleetExportError(f"the reference data does not validate: "
                               f"{records.reference_validation['rules']}")
    entries = []
    for table in records.tables:
        entry, contents = encode_table(table, part_rows)
        entries.append(entry)
        files.update(contents)
    extension = {**records.provenance,
                 "partitioning": {"key": PARTITION_KEY, "part_rows": part_rows}}
    counts = {entry.schema.name: entry.row_count for entry in canonical.datasets}
    manifest = build_fleet_manifest(config, (ref,), counts, PRODUCER, entries, extension)
    return FleetExport(manifest, files)


def _existing(directory: Path, export: FleetExport) -> FleetExportResult:
    marker = directory / MANIFEST_FILE
    if not marker.is_file() or marker.read_bytes() != export.manifest_json():
        raise FleetExportConflictError(
            f"{directory} already holds a different export of this dataset; it is never "
            "overwritten")
    return FleetExportResult(read_fleet_dataset(directory), directory, written=False)


def write_fleet_export(root: Path | str, export: FleetExport) -> FleetExportResult:
    """Publish a built export atomically (module docstring)."""
    directory = dataset_directory(root, export.manifest.config)
    if directory.exists():
        return _existing(directory, export)
    temporary = directory.with_name(f".{directory.name}.partial")
    if temporary.exists():
        shutil.rmtree(temporary)
    for relative, data in sorted(export.files.items()):
        _write(temporary / relative, data)
    _write(temporary / MANIFEST_FILE, export.manifest_json())
    _commit(temporary, directory)
    return FleetExportResult(export.manifest, directory, written=True)


def export_fleet_dataset(job: Any, root: Path | str, *, policy: TelemetryPolicy = DEFAULT_POLICY,
                         part_rows: int = DEFAULT_PART_ROWS, namespace: str | None = None,
                         require_valid: bool = True) -> FleetExportResult:
    """Build and publish the Fleet dataset of ``job`` at its committed cut."""
    export = build_fleet_export(job, policy=policy, part_rows=part_rows, namespace=namespace,
                                require_valid=require_valid)
    return write_fleet_export(root, export)


def read_fleet_dataset(directory: Path | str) -> FleetManifest:
    """Parse ``fleet_manifest.json`` and verify every file it names (existence, rows, hash)."""
    directory = Path(directory)

    def read(relative: str) -> bytes:
        path = directory / relative
        if not path.is_file():
            raise FleetManifestError(f"{relative}: the manifest names a missing file")
        return path.read_bytes()

    marker = directory / MANIFEST_FILE
    if not marker.is_file():
        raise FleetManifestError(f"{directory} has no {MANIFEST_FILE}: it is not a complete "
                                 "Fleet dataset")
    manifest = parse_fleet_manifest(json.loads(marker.read_bytes()))
    verify_fleet_dataset(manifest, read)
    return manifest
