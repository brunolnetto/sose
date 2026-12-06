"""Versioned schemas of the Fleet export (#777, ``docs/examples/fleet-management/export.md``).

Two families:

- **Entity attribute columns** (``EXPORT_ATTRIBUTES``): the declared export columns
  of the Fleet attributes the canonical export cannot infer (an optional reference,
  an instant), so the canonical ``entity.*`` datasets of a Fleet run have one stable
  schema whatever the run holds (ADR-0013, decision 6).
- **Record tables** (``RecordSchema``): rows that are not entity snapshots and that
  the canonical export v1 has no kind for: telemetry observations (#774), the rows,
  ledger and diagnostics of the corrupted variants (#776) and the validation
  diagnostics (#775). A record table reuses the canonical ``Column`` (type, role,
  source, derivation) and JSON Lines encoding; its ``row_key`` starts with
  ``tenant_id``, the partition key.

A minor schema version may only add a nullable column (export contract, section 9);
anything else is a new major.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from sose.export import AttributeColumn, Column, ExportContractError, major
from sose.export.manifest import value_matches

from .anomaly_records import TELEMETRY_TYPE
from .anomaly_variants import MARK_COLUMN
from .assignment import ASSIGNMENT_TYPE
from .transactions import FUEL_TRANSACTION_TYPE, TOLL_TRANSACTION_TYPE
from .trip import TRIP_TYPE
from .workload_chart import CASE_TYPE

RECORD_SCHEMA_VERSION = "1.0"
PARTITION_KEY = "tenant_id"
COPY = "copy"
REFERENCE = "reference"
LEDGER = "anomaly_ledger"
DIAGNOSTIC = "validation_diagnostic"


def _attribute(entity_type: str, name: str, kind: str, meaning: str, *,
               nullable: bool = False) -> AttributeColumn:
    return AttributeColumn(entity_type, name, kind, nullable=nullable, meaning=meaning)


_REPORTED = "the third party's own instant (ISO 8601)"
EXPORT_ATTRIBUTES: tuple[AttributeColumn, ...] = (
    _attribute(ASSIGNMENT_TYPE, "valid_from", "timestamp", "start of the assignment"),
    _attribute(ASSIGNMENT_TYPE, "valid_to", "timestamp", "end of the assignment, exclusive",
               nullable=True),
    _attribute(ASSIGNMENT_TYPE, "transferred_from", "string",
               "assignment this one succeeds on a transfer", nullable=True),
    _attribute(TRIP_TYPE, "departed_at", "timestamp", "departure", nullable=True),
    _attribute(TRIP_TYPE, "arrived_at", "timestamp", "arrival, abort or cancellation",
               nullable=True),
    _attribute(CASE_TYPE, "tenant_id", "string", "tenant the request was routed to",
               nullable=True),
    _attribute(CASE_TYPE, "vehicle_id", "string", "vehicle the request was routed to",
               nullable=True),
    _attribute(CASE_TYPE, "trip_id", "string", "trip serving the request", nullable=True),
    _attribute(CASE_TYPE, "arrived_at", "timestamp", "arrival of the request", nullable=True),
    *(column for entity_type in (FUEL_TRANSACTION_TYPE, TOLL_TRANSACTION_TYPE) for column in (
        _attribute(entity_type, "occurred_at", "timestamp", "when the fact occurred"),
        _attribute(entity_type, "vehicle_id", "string",
                   "attributed vehicle; null when the reference did not resolve", nullable=True),
        _attribute(entity_type, "supersedes", "string", "record this one reverses or corrects",
                   nullable=True),
        _attribute(entity_type, "amount_minor", "integer", "amount in minor currency units",
                   nullable=True),
    )),
    _attribute(FUEL_TRANSACTION_TYPE, "recorded_at", "timestamp", _REPORTED),
    _attribute(FUEL_TRANSACTION_TYPE, "driver_id", "string", "driver the card identifies",
               nullable=True),
    _attribute(FUEL_TRANSACTION_TYPE, "volume_ml", "integer", "volume in millilitres",
               nullable=True),
    _attribute(TOLL_TRANSACTION_TYPE, "posted_at", "timestamp", _REPORTED),
)


@dataclass(frozen=True)
class RecordSchema:
    """One record table: name, version, row key and columns (canonical ``Column``)."""

    name: str
    schema_version: str
    row_key: tuple[str, ...]
    columns: tuple[Column, ...]

    def __post_init__(self) -> None:
        major(self.schema_version)
        names = [column.name for column in self.columns]
        if len(set(names)) != len(names):
            raise ExportContractError(f"record table {self.name!r}: duplicate column")
        identity = {column.name for column in self.columns if column.role == "identity"}
        if not self.row_key or self.row_key[0] != PARTITION_KEY or set(self.row_key) != identity:
            raise ExportContractError(f"record table {self.name!r}: row_key must start with "
                                      f"{PARTITION_KEY} and name exactly the identity columns")

    def by_name(self) -> dict[str, Column]:
        return {column.name: column for column in self.columns}

    def key(self, row: Mapping[str, Any]) -> tuple[Any, ...]:
        return tuple(row[name] for name in self.row_key)

    def check_row(self, row: Mapping[str, Any]) -> None:
        columns = self.by_name()
        if set(row) != set(columns):
            raise ExportContractError(f"{self.name}: row columns differ from the schema")
        for name, value in row.items():
            if not value_matches(columns[name], value):
                raise ExportContractError(f"{self.name}.{name}: invalid value {value!r}")

    def to_dict(self) -> dict[str, object]:
        return {"name": self.name, "schema_version": self.schema_version,
                "row_key": list(self.row_key),
                "columns": [column.to_dict() for column in self.columns]}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> RecordSchema:
        return cls(data["name"], data["schema_version"], tuple(data["row_key"]),
                   tuple(Column.from_dict(column) for column in data["columns"]))


def _col(name: str, kind: str, source: str, *, role: str = "authoritative",
         nullable: bool = False, derivation: str | None = None) -> Column:
    return Column(name=name, type=kind, nullable=nullable, role=role, source=source,
                  derivation=derivation)


def _key(name: str, kind: str, source: str, derivation: str | None = None) -> Column:
    return _col(name, kind, source, role="identity", derivation=derivation)


_TENANT = _key(PARTITION_KEY, "string", "record.tenant_id")
_COPY = _key(COPY, "integer", "variant", derivation=(
    "0 for the first variant row with this key in variant order, 1 for a redelivery"))
_MARKS = _col(MARK_COLUMN, "json", "anomaly.marks", derivation=None)
_TELEMETRY = (
    _TENANT, _key("vehicle_id", "string", "telemetry.vehicle_id"),
    _key("channel", "string", "telemetry.channel"),
    _key("ordinal", "integer", "telemetry.ordinal"),
    _key("delivery", "integer", "telemetry.delivery"),
    _col("observation_id", "string", "telemetry.observation_id"),
    _col("observed_at", "timestamp", "telemetry.observed_at"),
    _col("ingested_at", "timestamp", "telemetry.ingested_at"),
    _col("value", "number", "telemetry.value"),
    _col("trip_id", "string", "telemetry.trip_id", role="derived",
         derivation="the trip of the vehicle whose interval contains observed_at"),
    _col("assignment_id", "string", "telemetry.assignment_id", role="derived",
         derivation="the assignment of that trip"),
    _col("counter_epoch", "integer", "telemetry.counter_epoch"),
    _col("flags", "json", "telemetry.flags"),
)
_TRANSACTION = (
    _TENANT, _key("id", "string", "transaction.id"), _COPY,
    _col("entity_type", "string", "transaction.entity_type"),
    _col("source", "string", "transaction.source"),
    _col("external_id", "string", "transaction.external_id"),
    _col("kind", "string", "transaction.kind"),
    _col("occurred_at", "timestamp", "transaction.occurred_at"),
    _col("currency", "string", "transaction.currency"),
    _col("amount_minor", "integer", "transaction.amount_minor", nullable=True),
    _col("vehicle_id", "string", "transaction.vehicle_id", nullable=True),
    _col("supersedes", "string", "transaction.supersedes", nullable=True),
    _col("created_at", "timestamp", "transaction.created_at"),
    _MARKS,
)
_FUEL = (*_TRANSACTION, _col("recorded_at", "timestamp", "transaction.recorded_at"),
         _col("card_ref", "string", "transaction.card_ref"),
         _col("station", "string", "transaction.station"),
         _col("fuel_type", "string", "transaction.fuel_type"),
         _col("volume_ml", "integer", "transaction.volume_ml", nullable=True),
         _col("driver_id", "string", "transaction.driver_id", nullable=True))
_TOLL = (*_TRANSACTION, _col("posted_at", "timestamp", "transaction.posted_at"),
         _col("tag_ref", "string", "transaction.tag_ref"),
         _col("toll_point", "string", "transaction.toll_point"))
_LEDGER = (
    _TENANT, _key("anomaly_id", "string", "ledger.anomaly_id"),
    *(_col(name, "string", f"ledger.{name}") for name in (
        "profile_id", "kind", "rule", "record_type", "record_key", "original_record_id",
        "status")),
    _col("suppressed_by", "string", "ledger.suppressed_by", nullable=True),
    _col("details", "json", "ledger.details"),
)
_DIAGNOSTIC = (
    _TENANT, _key("position", "integer", "report", derivation=(
        "0-based position of the diagnostic in its report's deterministic order")),
    *(_col(name, "string", f"diagnostic.{name}") for name in (
        "rule", "subject_type", "subject_id", "detail", "verdict")),
    _col("flags", "json", "diagnostic.flags"),
)


def _schema(name: str, columns: Sequence[Column]) -> RecordSchema:
    keys = tuple(column.name for column in columns if column.role == "identity")
    return RecordSchema(name, RECORD_SCHEMA_VERSION, keys, tuple(columns))


TELEMETRY_SCHEMA = _schema(TELEMETRY_TYPE, _TELEMETRY)
# Variant tables carry the anomaly marks and the copy number of a redelivery.
VARIANT_SCHEMAS: Mapping[str, RecordSchema] = MappingProxyType({
    TELEMETRY_TYPE: _schema(TELEMETRY_TYPE, (*_TELEMETRY[:5], _COPY, *_TELEMETRY[5:], _MARKS)),
    FUEL_TRANSACTION_TYPE: _schema(FUEL_TRANSACTION_TYPE, _FUEL),
    TOLL_TRANSACTION_TYPE: _schema(TOLL_TRANSACTION_TYPE, _TOLL),
})
LEDGER_SCHEMA = _schema(LEDGER, _LEDGER)
DIAGNOSTIC_SCHEMA = _schema(DIAGNOSTIC, _DIAGNOSTIC)


def record_type(row: Mapping[str, Any]) -> str:
    """The record type of a variant row: telemetry, or the transaction's entity type."""
    return TELEMETRY_TYPE if "observation_id" in row else str(row["entity_type"])
