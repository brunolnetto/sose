"""Fleet dataset manifest v1 (#770, ``docs/examples/fleet-management/dataset.md``).

A Fleet dataset is one or more canonical exports (ADR-0013), one per generating
job. ``fleet_manifest.json`` names the seed, versions, resolved configuration,
enabled anomalies and row counts, and pins each export manifest by its SHA-256.
The export manifests carry the dataset schemas, files and file hashes. Nothing
here runs a simulation or writes files.

Contract 1.1 (#777, ``export.md``) adds optional fields: the record tables written
next to the exports (``records``, each file pinned by its SHA-256), the telemetry
policy, the anomaly manifest of #776, the validation summary of #775 and the
partitioning. A 1.0 manifest has none of them and stays valid unchanged.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath

from sose.export import (
    ExportContractError,
    Manifest,
    major,
    parse_manifest,
    validate_dataset_file,
)
from sose.export.manifest import FORBIDDEN_FIELDS

from . import identity
from .config import GENERATOR_NAME, FleetConfigError, FleetDatasetConfig, load_fleet_config
from .export_files import FleetRecordError, RecordDataset, verify_record_dataset
from .export_schemas import DIAGNOSTIC, REFERENCE, VARIANT_SCHEMAS

CONTRACT = "sose.fleet_dataset"
CONTRACT_VERSION = "1.0"
# The minor that adds the export fields (#777); a manifest without them stays 1.0.
EXPORT_CONTRACT_VERSION = "1.1"
EXTENSION_FIELDS = ("telemetry", "anomaly_manifest", "validation", "partitioning")
MANIFEST_FILE = "fleet_manifest.json"
RNG_MODE = "counter"


class FleetManifestError(ValueError):
    """A Fleet manifest, or an export it references, breaks the Fleet dataset contract."""


def export_path(run: str, next_tick: int) -> str:
    """Path of an export manifest relative to ``fleet_manifest.json``."""
    return f"sose_export/v1/run_id={run}/next_tick={next_tick}/manifest.json"


@dataclass(frozen=True)
class ExportRef:
    """One canonical export of the dataset, pinned by the hash of its manifest."""

    shard: int
    store_namespace: str
    job_id: str
    run_id: str
    export_id: str
    next_tick: int
    path: str
    manifest_sha256: str

    def check(self, dataset: str) -> None:
        if self.job_id != identity.fleet_job_id(dataset, self.shard):
            raise FleetManifestError(f"shard {self.shard}: job_id does not recompute")
        if self.run_id != identity.fleet_run_id(self.store_namespace, self.job_id):
            raise FleetManifestError(f"shard {self.shard}: run_id does not recompute")
        if self.path != export_path(self.run_id, self.next_tick):
            raise FleetManifestError(f"shard {self.shard}: path must follow the export layout")
        if not _is_sha256(self.manifest_sha256):
            raise FleetManifestError(f"shard {self.shard}: manifest_sha256 must be a SHA-256")

    def to_dict(self) -> dict[str, object]:
        return dict(self.__dict__)


@dataclass(frozen=True)
class FleetManifest:
    contract_version: str
    fleet_dataset_id: str
    seed: int
    schema_version: str
    generator: Mapping[str, object]
    config: FleetDatasetConfig
    config_sha256: str
    anomalies: tuple[str, ...]
    producer: Mapping[str, str]
    exports: tuple[ExportRef, ...]
    counts: Mapping[str, int]
    records: tuple[RecordDataset, ...] = ()
    extension: Mapping[str, object] | None = None

    def __post_init__(self) -> None:
        if major(self.contract_version) != major(CONTRACT_VERSION):
            raise FleetManifestError(f"unsupported contract_version {self.contract_version!r}")
        if self.config_sha256 != identity.config_sha256(self.config):
            raise FleetManifestError("config_sha256 does not match the configuration")
        if self.fleet_dataset_id != identity.fleet_dataset_id(self.config):
            raise FleetManifestError("fleet_dataset_id does not recompute")
        if self._summary() != self._expected_summary():
            raise FleetManifestError("seed, versions or anomalies differ from the configuration")
        self._check_exports()
        self._check_extension()

    def _check_extension(self) -> None:
        minor = int(self.contract_version.split(".")[1])
        if self.extension is None:
            if self.records or minor >= 1:
                raise FleetManifestError(
                    f"contract {self.contract_version} needs the export fields; 1.0 has none")
            return
        if minor < 1 or set(self.extension) != set(EXTENSION_FIELDS):
            raise FleetManifestError(f"the export fields are {', '.join(EXTENSION_FIELDS)}, "
                                     f"from contract {EXPORT_CONTRACT_VERSION}")
        names = [(item.schema.name, item.variant) for item in self.records]
        if len(set(names)) != len(names):
            raise FleetManifestError("record tables must be unique by name and variant")

    def _summary(self) -> tuple[object, ...]:
        return (self.seed, self.schema_version, dict(self.generator), self.anomalies)

    def _expected_summary(self) -> tuple[object, ...]:
        generator = {"name": GENERATOR_NAME, "version": self.config.generator_version,
                     "rng_mode": RNG_MODE}
        return (self.config.seed, self.config.schema_version, generator,
                tuple(sorted(self.config.anomalies)))

    def _check_exports(self) -> None:
        shards = [ref.shard for ref in self.exports]
        if not self.exports or shards != list(range(len(shards))):
            raise FleetManifestError("exports must be shards 0..N-1, in order")
        for ref in self.exports:
            ref.check(self.fleet_dataset_id)
        if any(not isinstance(rows, int) or rows < 0 for rows in self.counts.values()):
            raise FleetManifestError("counts must be non-negative integers")

    def to_dict(self) -> dict[str, object]:
        return {
            "contract": CONTRACT, "contract_version": self.contract_version,
            "fleet_dataset_id": self.fleet_dataset_id, "seed": self.seed,
            "schema_version": self.schema_version, "generator": dict(self.generator),
            "config": self.config.model_dump(mode="json"), "config_sha256": self.config_sha256,
            "anomalies": list(self.anomalies), "producer": dict(self.producer),
            "exports": [ref.to_dict() for ref in self.exports],
            "counts": dict(sorted(self.counts.items())),
            **self._extension_dict(),
        }

    def _extension_dict(self) -> dict[str, object]:
        if self.extension is None:
            return {}
        return {"records": [item.to_dict() for item in self.records],
                **{name: self.extension[name] for name in EXTENSION_FIELDS}}


def _is_sha256(value: object) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def _walk_keys(value: object):
    if isinstance(value, Mapping):
        for key, item in value.items():
            yield key
            yield from _walk_keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from _walk_keys(item)


def build_fleet_manifest(
    config: FleetDatasetConfig, exports: Sequence[ExportRef], counts: Mapping[str, int],
    producer: Mapping[str, str], records: Sequence[RecordDataset] = (),
    extension: Mapping[str, object] | None = None,
) -> FleetManifest:
    """Assemble and validate the manifest of a generated dataset.

    With ``extension`` (the export fields, #777) the manifest is contract 1.1.
    """
    return FleetManifest(
        contract_version=CONTRACT_VERSION if extension is None else EXPORT_CONTRACT_VERSION,
        fleet_dataset_id=identity.fleet_dataset_id(config),
        seed=config.seed, schema_version=config.schema_version,
        generator={"name": GENERATOR_NAME, "version": config.generator_version,
                   "rng_mode": RNG_MODE},
        config=config, config_sha256=identity.config_sha256(config),
        anomalies=tuple(sorted(config.anomalies)), producer=dict(producer),
        exports=tuple(exports), counts=dict(counts), records=tuple(records),
        extension=None if extension is None else dict(extension),
    )


def parse_fleet_manifest(data: Mapping) -> FleetManifest:
    """Validate a ``fleet_manifest.json`` document and return its typed model."""
    if data.get("contract") != CONTRACT:
        raise FleetManifestError(f"contract must be {CONTRACT!r}")
    if not FORBIDDEN_FIELDS.isdisjoint(_walk_keys(data)):
        raise FleetManifestError("a Fleet manifest carries no wall-clock field")
    try:
        return FleetManifest(
            contract_version=data["contract_version"], fleet_dataset_id=data["fleet_dataset_id"],
            seed=data["seed"], schema_version=data["schema_version"],
            generator=dict(data["generator"]), config=load_fleet_config(data["config"]),
            config_sha256=data["config_sha256"], anomalies=tuple(data["anomalies"]),
            producer=dict(data["producer"]),
            exports=tuple(ExportRef(**ref) for ref in data["exports"]),
            counts=dict(data["counts"]), **_parse_extension(data),
        )
    except (KeyError, TypeError, FleetConfigError, ExportContractError, FleetRecordError) as exc:
        raise FleetManifestError(f"malformed Fleet manifest: {exc}") from exc


def _parse_extension(data: Mapping) -> dict[str, object]:
    if "records" not in data:
        return {}
    return {"records": tuple(RecordDataset.from_dict(item) for item in data["records"]),
            "extension": {name: data[name] for name in EXTENSION_FIELDS}}


def verify_fleet_dataset(manifest: FleetManifest, read: Callable[[str], bytes]) -> None:
    """Check every referenced export and file against the Fleet manifest.

    ``read`` returns the bytes of a path relative to ``fleet_manifest.json``.
    """
    counts: Counter[str] = Counter()
    for ref in manifest.exports:
        export = _verified_export(ref, read)
        directory = PurePosixPath(ref.path).parent
        for entry in export.datasets:
            raw = read(str(directory / entry.path))
            try:
                validate_dataset_file(entry, raw, run=ref.run_id)
            except ExportContractError as exc:
                raise FleetManifestError(f"shard {ref.shard}: {exc}") from exc
            counts[entry.schema.name] += entry.row_count
    if dict(counts) != dict(manifest.counts):
        raise FleetManifestError("counts do not match the row counts of the exports")
    for dataset in manifest.records:
        try:
            verify_record_dataset(dataset, read)
        except FleetRecordError as exc:
            raise FleetManifestError(str(exc)) from exc
    if manifest.extension is not None:
        _check_record_counts(manifest)


def _check_record_counts(manifest: FleetManifest) -> None:
    """The anomaly manifest and the validation summary agree with the record tables."""
    rows = {(item.schema.name, item.variant): item.row_count for item in manifest.records}
    extension = manifest.extension or {}
    fragment = extension["anomaly_manifest"] or {"variants": []}
    for variant in fragment["variants"]:  # type: ignore[index]
        written = sum(rows.get((kind, variant["variant"]), -1) for kind in VARIANT_SCHEMAS)
        if written != variant["rows"]:
            raise FleetManifestError(f"variant {variant['variant']}: rows do not match its tables")
    validation = extension["validation"]
    summaries = {REFERENCE: validation["reference"], **validation["variants"]}  # type: ignore[index]
    for name, summary in summaries.items():
        if sum(summary["verdicts"].values()) != rows.get((DIAGNOSTIC, name)):
            raise FleetManifestError(f"validation of {name}: diagnostics do not match its table")


def _verified_export(ref: ExportRef, read: Callable[[str], bytes]) -> Manifest:
    raw = read(ref.path)
    if hashlib.sha256(raw).hexdigest() != ref.manifest_sha256:
        raise FleetManifestError(f"shard {ref.shard}: manifest_sha256 does not match")
    try:
        export = parse_manifest(json.loads(raw))
    except ExportContractError as exc:
        raise FleetManifestError(f"shard {ref.shard}: {exc}") from exc
    run = export.run
    expected = (ref.store_namespace, ref.job_id, ref.job_id, identity.DOMAIN_NAME,
                ref.export_id, ref.next_tick)
    actual = (run.store_namespace, run.job_id, run.owner_id, run.domain_name,
              export.export_id, export.cut.next_tick)
    if actual != expected:
        raise FleetManifestError(f"shard {ref.shard}: export does not belong to this shard")
    return export
