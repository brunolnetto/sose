"""Record tables of the Fleet export as partitioned JSON Lines files (#777).

A record table is written under ``records/<table>/variant=<variant>/`` as parts
``part-00000.jsonl``, ``part-00001.jsonl``, ... Rows are sorted by the table's row key,
which starts with ``tenant_id``, and encoded with the canonical export's row encoding
(``sose.export.encode_rows``): sorted keys, compact separators, UTF-8, one row per line.

Partitioning (``pack``): a part holds whole tenants, in tenant order, until adding the
next tenant would pass ``part_rows`` rows; a tenant larger than ``part_rows`` is split
over consecutive parts. So a small tenant never gets a file of its own (no swarm of
tiny files at 300 tenants) and a large one never gets an unbounded file. Each part
lists its tenants, so a reader can prune by tenant. Every value follows from the rows
and ``part_rows``, never from timing, so equal inputs give equal bytes.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from itertools import groupby
from typing import Any

from sose.export import ExportContractError, encode_row, encode_rows

from .export_schemas import PARTITION_KEY, RecordSchema

RECORDS_DIR = "records"
DEFAULT_PART_ROWS = 250_000


class FleetRecordError(ValueError):
    """A record table, its manifest entry or one of its files is invalid."""


@dataclass(frozen=True)
class RecordTable:
    """The rows of one table of one variant (``REFERENCE`` for the clean data)."""

    schema: RecordSchema
    variant: str
    rows: tuple[Mapping[str, Any], ...]

    @property
    def directory(self) -> str:
        return f"{RECORDS_DIR}/{self.schema.name}/variant={self.variant}"


@dataclass(frozen=True)
class RecordFile:
    path: str
    tenants: tuple[str, ...]
    row_count: int
    content_sha256: str

    def to_dict(self) -> dict[str, object]:
        return {"path": self.path, "tenants": list(self.tenants), "row_count": self.row_count,
                "content_sha256": self.content_sha256}


@dataclass(frozen=True)
class RecordDataset:
    """The manifest entry of one written record table."""

    schema: RecordSchema
    variant: str
    row_count: int
    files: tuple[RecordFile, ...]

    def to_dict(self) -> dict[str, object]:
        return {**self.schema.to_dict(), "variant": self.variant,
                "partition_by": [PARTITION_KEY], "row_count": self.row_count,
                "files": [item.to_dict() for item in self.files]}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> RecordDataset:
        if list(data["partition_by"]) != [PARTITION_KEY]:
            raise FleetRecordError(f"{data['name']}: partition_by must be [{PARTITION_KEY!r}]")
        files = tuple(RecordFile(item["path"], tuple(item["tenants"]), item["row_count"],
                                 item["content_sha256"]) for item in data["files"])
        return cls(RecordSchema.from_dict(data), data["variant"], data["row_count"], files)


def pack(rows: Sequence[Mapping[str, Any]], part_rows: int) -> list[list[Mapping[str, Any]]]:
    """Split rows sorted by tenant into parts of whole tenants (module docstring)."""
    if part_rows < 1:
        raise FleetRecordError("part_rows must be >= 1")
    parts: list[list[Mapping[str, Any]]] = []
    current: list[Mapping[str, Any]] = []
    for _, group in groupby(rows, key=lambda row: row[PARTITION_KEY]):
        tenant_rows = list(group)
        if current and len(current) + len(tenant_rows) > part_rows:
            parts.append(current)
            current = []
        current.extend(tenant_rows)
        while len(current) > part_rows:
            parts.append(current[:part_rows])
            current = current[part_rows:]
    if current:
        parts.append(current)
    return parts


def _tenants(rows: Sequence[Mapping[str, Any]]) -> tuple[str, ...]:
    return tuple(sorted({row[PARTITION_KEY] for row in rows}))


def sorted_rows(table: RecordTable) -> list[Mapping[str, Any]]:
    """The table's rows as plain JSON (a tuple becomes a list), checked against its
    schema and sorted by row key; keys must be unique."""
    rows = [json.loads(encode_row(row)) for row in table.rows]
    for row in rows:
        table.schema.check_row(row)
    rows.sort(key=table.schema.key)
    keys = [table.schema.key(row) for row in rows]
    if len(set(keys)) != len(keys):
        raise FleetRecordError(f"{table.directory}: row keys are not unique")
    return rows


def encode_table(table: RecordTable, part_rows: int) -> tuple[RecordDataset, dict[str, bytes]]:
    """The manifest entry of ``table`` and the bytes of each of its parts, by path."""
    files, contents = [], {}
    for index, part in enumerate(pack(sorted_rows(table), part_rows)):
        raw = encode_rows(part)
        path = f"{table.directory}/part-{index:05d}.jsonl"
        files.append(RecordFile(path, _tenants(part), len(part), hashlib.sha256(raw).hexdigest()))
        contents[path] = raw
    dataset = RecordDataset(table.schema, table.variant, len(table.rows), tuple(files))
    return dataset, contents


def _file_rows(dataset: RecordDataset, item: RecordFile, raw: bytes) -> list[dict[str, Any]]:
    label = item.path
    if hashlib.sha256(raw).hexdigest() != item.content_sha256:
        raise FleetRecordError(f"{label}: content_sha256 does not match")
    rows = [json.loads(line) for line in raw.decode("utf-8").splitlines()]
    if len(rows) != item.row_count or encode_rows(rows) != raw:
        raise FleetRecordError(f"{label}: rows are not canonical JSON Lines of row_count rows")
    if _tenants(rows) != item.tenants:
        raise FleetRecordError(f"{label}: tenants do not match its rows")
    for row in rows:
        try:
            dataset.schema.check_row(row)
        except ExportContractError as exc:
            raise FleetRecordError(f"{label}: {exc}") from exc
    return rows


def verify_record_dataset(dataset: RecordDataset, read: Callable[[str], bytes]) -> None:
    """Check every part of ``dataset``: existence, hash, rows, order and counts."""
    prefix = f"{RECORDS_DIR}/{dataset.schema.name}/variant={dataset.variant}/part-"
    keys: list[tuple[Any, ...]] = []
    for index, item in enumerate(dataset.files):
        if item.path != f"{prefix}{index:05d}.jsonl":
            raise FleetRecordError(f"{item.path}: path does not follow the record layout")
        keys.extend(dataset.schema.key(row) for row in _file_rows(dataset, item, read(item.path)))
    if keys != sorted(keys) or len(set(keys)) != len(keys):
        raise FleetRecordError(f"{prefix}*: rows must be unique and sorted by row_key")
    if len(keys) != dataset.row_count:
        raise FleetRecordError(f"{prefix}*: row_count does not match its files")

