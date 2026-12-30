"""Export manifest, dataset entries and file validation (contract sections 3, 7, 8)."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import PurePosixPath

from . import identity
from .schema import Column, DatasetSchema, ExportContractError, major

CONTRACT = "sose.canonical_export"
# 1.1 (#838) adds the resource_occupancy dataset, 1.2 (#909) the
# resource_preemption dataset and 1.3 (#1033) the posting_entry dataset; earlier
# manifests stay valid.
CONTRACT_VERSION = "1.3"
# The contract minor that introduced each dataset kind (section 9). A manifest
# whose contract_version is lower than a kind it carries is refused. From 1.3 on,
# an export declares the lowest minor that has every kind it carries, never below
# BASE_CONTRACT_VERSION: an export without a posting_entry dataset keeps the bytes
# it had under 1.2.
BASE_CONTRACT_VERSION = "1.2"
KIND_CONTRACT_VERSIONS = {
    "entity": "1.0", "state_entry": "1.0", "resource_interval": "1.0", "job_trigger": "1.0",
    "resource_occupancy": "1.1", "resource_preemption": "1.2", "posting_entry": "1.3",
}
# Wall-clock export metadata would make equal runs hash differently.
FORBIDDEN_FIELDS = frozenset({"exported_at", "generated_at", "created_on", "wall_time", "now"})
_ORGANIZATION_FIELDS = frozenset(
    {"organization_id", "component_id", "definition_fingerprint", "config_epoch"}
)


def _sha256(value: object) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def minor(version: str) -> int:
    major(version)
    return int(version.split(".")[1])


def kind_contract_version(kind: str) -> str:
    """The contract minor that introduced dataset ``kind``."""
    try:
        return KIND_CONTRACT_VERSIONS[kind]
    except KeyError:
        raise ExportContractError(f"unknown dataset kind {kind!r}") from None


def in_contract(kind: str, contract_version: str) -> bool:
    """Whether an export of ``contract_version`` may carry a dataset of ``kind``."""
    return minor(kind_contract_version(kind)) <= minor(contract_version)


def contract_version_of(kinds: Iterable[str]) -> str:
    """The ``contract_version`` an export of these dataset kinds declares."""
    return max((BASE_CONTRACT_VERSION, *(kind_contract_version(kind) for kind in kinds)),
               key=minor)


def encode_row(row: Mapping[str, object]) -> str:
    """One canonical JSON line: sorted keys, compact separators, no ASCII escaping."""
    return json.dumps(dict(row), sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False)


def encode_rows(rows: Iterable[Mapping[str, object]]) -> bytes:
    return "".join(encode_row(row) + "\n" for row in rows).encode("utf-8")


@dataclass(frozen=True)
class Run:
    run_id: str
    store_namespace: str
    job_id: str
    owner_id: str
    domain_name: str
    config_revision: int
    config_sha256: str
    workload_sha256: str | None
    organization: Mapping[str, object] | None

    def __post_init__(self) -> None:
        if self.run_id != identity.run_id(self.store_namespace, self.job_id, self.domain_name):
            raise ExportContractError("run_id does not match its logical inputs")
        if self.config_revision < 1 or not _sha256(self.config_sha256):
            raise ExportContractError("run needs config_revision >= 1 and a config_sha256")
        if self.workload_sha256 is not None and not _sha256(self.workload_sha256):
            raise ExportContractError("workload_sha256 must be a SHA-256 or null")
        if self.organization is not None and set(self.organization) != _ORGANIZATION_FIELDS:
            raise ExportContractError("organization must be null or the job attestation")


@dataclass(frozen=True)
class Cut:
    next_tick: int
    logical_time: str
    source_event_offsets: Mapping[str, int]

    def __post_init__(self) -> None:
        if self.next_tick < 0 or datetime.fromisoformat(self.logical_time).tzinfo is None:
            raise ExportContractError("cut needs next_tick >= 0 and a timezone-aware logical_time")
        offsets = self.source_event_offsets
        if set(offsets) != {"from", "to"} or not 0 <= offsets["from"] <= offsets["to"]:
            raise ExportContractError("source_event_offsets must be {from <= to}, both >= 0")


@dataclass(frozen=True)
class DatasetEntry:
    schema: DatasetSchema
    dataset_id: str
    batch_id: str
    row_count: int
    content_sha256: str
    path: str

    def check(self, run: str, next_tick: int) -> None:
        if self.dataset_id != identity.dataset_id(run, self.schema.name, self.schema.major):
            raise ExportContractError(f"{self.schema.name}: dataset_id does not recompute")
        if self.batch_id != identity.batch_id(self.dataset_id, next_tick):
            raise ExportContractError(f"{self.schema.name}: batch_id does not recompute")
        if self.path != f"{self.schema.name}.jsonl" or PurePosixPath(self.path).is_absolute():
            raise ExportContractError(f"{self.schema.name}: path must be <name>.jsonl")
        if self.row_count < 0 or not _sha256(self.content_sha256):
            raise ExportContractError(f"{self.schema.name}: invalid row_count or content_sha256")

    def to_dict(self) -> dict:
        """The ``datasets[]`` entry of ``manifest.json``, in contract field order."""
        schema = self.schema
        return {"dataset_id": self.dataset_id, "batch_id": self.batch_id, "name": schema.name,
                "kind": schema.kind, "entity_type": schema.entity_type,
                "schema_version": schema.schema_version, "row_key": list(schema.row_key),
                "columns": [column.to_dict() for column in schema.columns],
                "row_count": self.row_count, "path": self.path,
                "content_sha256": self.content_sha256}

    @classmethod
    def from_dict(cls, data: Mapping) -> DatasetEntry:
        schema = DatasetSchema(
            name=data["name"], kind=data["kind"], entity_type=data["entity_type"],
            schema_version=data["schema_version"], row_key=tuple(data["row_key"]),
            columns=tuple(Column.from_dict(column) for column in data["columns"]),
        )
        return cls(schema=schema, dataset_id=data["dataset_id"], batch_id=data["batch_id"],
                   row_count=data["row_count"], content_sha256=data["content_sha256"],
                   path=data["path"])


@dataclass(frozen=True)
class Manifest:
    contract_version: str
    export_id: str
    run: Run
    cut: Cut
    producer: Mapping[str, str]
    datasets: tuple[DatasetEntry, ...]

    def __post_init__(self) -> None:
        if major(self.contract_version) != major(CONTRACT_VERSION):
            raise ExportContractError(f"unsupported contract_version {self.contract_version!r}")
        expected = identity.export_id(self.run.run_id, major(self.contract_version),
                                      self.cut.next_tick)
        if self.export_id != expected:
            raise ExportContractError("export_id does not recompute")
        names = [entry.schema.name for entry in self.datasets]
        if len(set(names)) != len(names):
            raise ExportContractError("dataset names must be unique")
        for entry in self.datasets:
            entry.check(self.run.run_id, self.cut.next_tick)
            if not in_contract(entry.schema.kind, self.contract_version):
                raise ExportContractError(
                    f"{entry.schema.name}: kind {entry.schema.kind!r} needs contract "
                    f"{kind_contract_version(entry.schema.kind)}, not {self.contract_version}")

    def to_dict(self) -> dict:
        """The ``manifest.json`` document; ``parse_manifest`` reads it back unchanged."""
        run = asdict(self.run)
        run["organization"] = None if self.run.organization is None else dict(self.run.organization)
        cut = {"next_tick": self.cut.next_tick, "logical_time": self.cut.logical_time,
               "source_event_offsets": dict(self.cut.source_event_offsets)}
        return {"contract": CONTRACT, "contract_version": self.contract_version,
                "export_id": self.export_id, "run": run, "cut": cut,
                "producer": dict(self.producer),
                "datasets": [entry.to_dict() for entry in self.datasets]}

    def to_json(self) -> bytes:
        """``manifest.json`` bytes: two-space indent, UTF-8, a final newline."""
        return (json.dumps(self.to_dict(), indent=2, ensure_ascii=False) + "\n").encode("utf-8")

    def schemas(self) -> dict[str, DatasetSchema]:
        return {entry.schema.name: entry.schema for entry in self.datasets}


def _walk_keys(value: object):
    if isinstance(value, Mapping):
        for key, item in value.items():
            yield key
            yield from _walk_keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from _walk_keys(item)


def parse_manifest(data: Mapping) -> Manifest:
    """Validate a ``manifest.json`` document and return its typed model."""
    if data.get("contract") != CONTRACT:
        raise ExportContractError(f"contract must be {CONTRACT!r}")
    if not FORBIDDEN_FIELDS.isdisjoint(_walk_keys(data)):
        raise ExportContractError("a manifest carries no wall-clock field")
    try:
        return Manifest(
            contract_version=data["contract_version"], export_id=data["export_id"],
            run=Run(**data["run"]), cut=Cut(**data["cut"]), producer=dict(data["producer"]),
            datasets=tuple(DatasetEntry.from_dict(entry) for entry in data["datasets"]),
        )
    except (KeyError, TypeError) as exc:
        raise ExportContractError(f"malformed manifest: {exc}") from exc


def validate_dataset_file(entry: DatasetEntry, raw: bytes, *, run: str) -> list[dict]:
    """Check a dataset file against its manifest entry; return its rows."""
    if hashlib.sha256(raw).hexdigest() != entry.content_sha256:
        raise ExportContractError(f"{entry.schema.name}: content_sha256 does not match")
    rows = [json.loads(line) for line in raw.decode("utf-8").splitlines()]
    if len(rows) != entry.row_count or encode_rows(rows) != raw:
        raise ExportContractError(f"{entry.schema.name}: rows are not canonical JSON Lines")
    keys = [tuple(row.get(key) for key in entry.schema.row_key) for row in rows]
    if keys != sorted(keys) or len(set(keys)) != len(keys):
        raise ExportContractError(f"{entry.schema.name}: rows must be unique and sorted by row_key")
    columns = entry.schema.by_name()
    for row in rows:
        _check_row(entry, columns, row, run)
    return rows


def _check_row(entry: DatasetEntry, columns: Mapping[str, Column], row: dict, run: str) -> None:
    if set(row) != set(columns):
        raise ExportContractError(f"{entry.schema.name}: row columns differ from the schema")
    if row["run_id"] != run or row["batch_id"] != entry.batch_id:
        raise ExportContractError(f"{entry.schema.name}: row run_id/batch_id mismatch")
    for name, value in row.items():
        if not value_matches(columns[name], value):
            raise ExportContractError(f"{entry.schema.name}.{name}: invalid value {value!r}")


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


_VALUE_CHECKS = {
    "timestamp": lambda value: isinstance(value, str) and _aware(value),
    "integer": _is_int,
    "number": _is_number,
    "boolean": lambda value: isinstance(value, bool),
    "string": lambda value: isinstance(value, str),
    "json": lambda value: isinstance(value, dict | list),
}


def value_matches(column: Column, value: object) -> bool:
    if value is None:
        return column.nullable
    return _VALUE_CHECKS[column.type](value)


def _aware(value: str) -> bool:
    try:
        return datetime.fromisoformat(value).tzinfo is not None
    except ValueError:
        return False
