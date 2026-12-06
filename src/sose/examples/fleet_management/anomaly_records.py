"""The clean reference set that anomaly profiles corrupt copies of (#776).

A ``ReferenceRecord`` is one generated record as a read-only JSON-ready row plus the
values a profile reads: its type, key, tenant, reporting source, vehicle, event time
and ingestion time. Adapters build one from a telemetry observation (#774) or a fuel
or toll transaction (#767); ``transaction_records`` reads a store, read-only.

A ``ReferenceSet`` is never changed: ``anomaly_variants`` deep-copies every row it
emits, and ``ReferenceSet.sha256`` lets a caller check the reference bytes before and
after generating variants.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType
from typing import Any

from sose.export import encode_row

from .anomalies import AnomalyError
from .telemetry import TelemetryObservation
from .transactions import TRANSACTION_TYPES, FleetTransaction, transactions

TELEMETRY_TYPE = "telemetry_observation"


@dataclass(frozen=True)
class RecordSpec:
    """Where a record type keeps the fields the profiles read and write.

    ``association`` is the vehicle reference Fleet resolved from what the source
    reported (``None``: the type has no resolvable reference); ``reported`` is the
    third party's own instant, and ``supersedable`` says whether a revision can
    supersede a record of the type (``transactions.md``, section 3).
    """

    record_type: str
    occurred: str
    ingested: str
    association: str | None = None
    reported: str | None = None

    @property
    def supersedable(self) -> bool:
        return self.reported is not None


SPECS: Mapping[str, RecordSpec] = MappingProxyType({
    TELEMETRY_TYPE: RecordSpec(TELEMETRY_TYPE, "observed_at", "ingested_at"),
    "fleet_fuel_transaction": RecordSpec("fleet_fuel_transaction", "occurred_at",
                                         "created_at", "vehicle_id", "recorded_at"),
    "fleet_toll_transaction": RecordSpec("fleet_toll_transaction", "occurred_at",
                                         "created_at", "vehicle_id", "posted_at"),
})


@dataclass(frozen=True)
class ReferenceRecord:
    """One clean record: ``row`` is its exported shape, read-only (lists become tuples).

    ``key`` is unique in a reference set and stable across sets: the record id, and
    for telemetry the delivery too (a #774 duplicate shares its ``observation_id``).
    Anomaly selection is keyed by it, never by a position.
    """

    record_type: str
    record_id: str
    key: str
    tenant_id: str
    source: str
    entity_id: str | None
    occurred_at: datetime
    ingested_at: datetime
    row: Mapping[str, Any]

    def __post_init__(self) -> None:
        if self.record_type not in SPECS:
            raise AnomalyError(f"unknown record type {self.record_type!r}")
        if self.ingested_at < self.occurred_at:
            raise AnomalyError(f"record {self.key} is ingested before it occurred")
        frozen = {name: tuple(value) if isinstance(value, list) else value
                  for name, value in self.row.items()}
        object.__setattr__(self, "row", MappingProxyType(frozen))

    @property
    def spec(self) -> RecordSpec:
        return SPECS[self.record_type]

    @property
    def supersedes(self) -> str | None:
        return self.row.get("supersedes")


def observation_record(observation: TelemetryObservation) -> ReferenceRecord:
    """A telemetry observation; its source is ``telemetry:<channel>``."""
    return ReferenceRecord(
        TELEMETRY_TYPE, observation.observation_id,
        f"{observation.observation_id}#{observation.delivery}", observation.tenant_id,
        f"telemetry:{observation.channel}", observation.vehicle_id, observation.observed_at,
        observation.ingested_at, observation.as_row())


def transaction_row(record: FleetTransaction) -> dict[str, Any]:
    """The exported shape of a transaction: identity, attributes and ``created_at``."""
    if record.created_at is None:
        raise AnomalyError(f"transaction {record.id} has no ingestion instant (created_at)")
    return {"id": record.id, "entity_type": record.entity_type, **record.attributes,
            "created_at": record.created_at.isoformat()}


def transaction_record(record: FleetTransaction) -> ReferenceRecord:
    """A fuel or toll transaction; its source is the issuer or operator."""
    row = transaction_row(record)
    return ReferenceRecord(record.entity_type, record.id, record.id, record.tenant_id,
                           record.source, record.vehicle_id, record.occurred_at,
                           datetime.fromisoformat(row["created_at"]), row)


def transaction_records(persistence: Any, tenant: str) -> Iterator[ReferenceRecord]:
    """The stored fuel and toll transactions of ``tenant``. Reads only."""
    for entity_type in TRANSACTION_TYPES:
        for record in transactions(persistence, tenant, entity_type):
            yield transaction_record(record)


@dataclass(frozen=True)
class ReferenceSet:
    """The clean records, in their given order; keys are unique."""

    records: tuple[ReferenceRecord, ...]

    def __post_init__(self) -> None:
        records = tuple(self.records)
        object.__setattr__(self, "records", records)
        keys = [record.key for record in records]
        if len(set(keys)) != len(keys):
            raise AnomalyError("reference record keys must be unique")

    @classmethod
    def of(cls, records: Iterable[ReferenceRecord]) -> ReferenceSet:
        return cls(tuple(records))

    def superseded(self) -> frozenset[str]:
        """The ids that another reference record supersedes (TX-3)."""
        return frozenset(record.supersedes for record in self.records
                         if record.supersedes is not None)

    def vehicles(self) -> Mapping[str, tuple[str, ...]]:
        """The vehicles each tenant's records reference, sorted."""
        found: dict[str, set[str]] = {}
        for record in self.records:
            if record.entity_id is not None:
                found.setdefault(record.tenant_id, set()).add(record.entity_id)
        return {tenant: tuple(sorted(ids)) for tenant, ids in found.items()}

    def sha256(self) -> str:
        """SHA-256 of the canonical JSON rows, one per line, in order."""
        return rows_sha256(record.row for record in self.records)


def rows_sha256(rows: Iterable[Mapping[str, Any]]) -> str:
    digest = hashlib.sha256()
    for row in rows:
        digest.update(encode_row(dict(row)).encode("utf-8") + b"\n")
    return digest.hexdigest()
