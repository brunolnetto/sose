"""Validate a corrupted variant (#776) with the batch validator (#775) (#777).

The validator does not decide what is intentional: a subject breaks a rule as a
labelled anomaly only when it carries a provenance flag that an ``Allowance`` names
for that rule (``diagnostics.classify``). This module supplies both from #776:

- **Provenance.** Every mark of a variant row (``anomaly_variants.MARK_COLUMN``)
  becomes the flag ``anomaly:<kind>`` of the row's subject: ``("telemetry",
  observation_id)`` for an observation, ``(entity_type, id)`` for a transaction.
- **Allowances** (``ANOMALY_RULES``): the rules each kind is declared to break. Only
  ``duplication`` breaks one: a redelivered observation repeats its sample with the
  same ``delivery``, so its vehicle and channel have two first deliveries of one
  ordinal (FLEET-T5). Every other kind leaves a variant that passes every hard rule:
  an ambiguous reference is ``unresolved`` (never a violation), a reassignment names
  another vehicle of the tenant, a delay only moves ingestion later and a revision is
  a valid successor record. Any other broken rule stays a ``violation``.

``validate_variant`` puts the variant's transactions in place of the stored ones
(``VariantStore``, read-only, the store is never written) and validates every tenant
partition with the variant's telemetry as its batch.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from types import MappingProxyType
from typing import Any

from sose.domain.entity import Entity

from .anomaly_variants import MARK_COLUMN
from .assignment import Interval
from .config import ANOMALY_KIND_ORDER
from .diagnostics import TELEMETRY, Allowance
from .export_schemas import COPY
from .telemetry import TelemetryObservation
from .transactions import TRANSACTION_CLASSES, TRANSACTION_TYPES
from .validation import Snapshot, ValidationReport, partitions, validate_partition

FLAG_PREFIX = "anomaly:"
# The hard rules each declared kind may break (module docstring).
ANOMALY_RULES: Mapping[str, frozenset[str]] = MappingProxyType({
    "absence": frozenset(), "association_ambiguity": frozenset(),
    "resolution_inconsistency": frozenset(), "delay": frozenset(),
    "duplication": frozenset({"FLEET-T5"}), "revision": frozenset(),
})
# Columns of an exported transaction row that are not attributes of the record.
_TRANSACTION_FIELDS = frozenset({"id", "entity_type", "created_at", MARK_COLUMN, COPY})


def anomaly_flag(kind: str) -> str:
    return f"{FLAG_PREFIX}{kind}"


def anomaly_allowances() -> tuple[Allowance, ...]:
    """One ``Allowance`` per kind that is declared to break a rule, in kind order."""
    return tuple(Allowance(anomaly_flag(kind), ANOMALY_RULES[kind])
                 for kind in ANOMALY_KIND_ORDER if ANOMALY_RULES[kind])


def subject(row: Mapping[str, Any]) -> tuple[str, str]:
    """The validator subject of a variant row."""
    if "observation_id" in row:
        return TELEMETRY, row["observation_id"]
    return row["entity_type"], row["id"]


def provenance(rows: Iterable[Mapping[str, Any]]) -> dict[tuple[str, str], tuple[str, ...]]:
    """The ``anomaly:<kind>`` flags of every marked subject, sorted."""
    found: dict[tuple[str, str], set[str]] = {}
    for row in rows:
        marks = row.get(MARK_COLUMN) or ()
        if marks:
            found.setdefault(subject(row), set()).update(
                anomaly_flag(mark["kind"]) for mark in marks)
    return {key: tuple(sorted(flags)) for key, flags in sorted(found.items())}


def observation(row: Mapping[str, Any]) -> TelemetryObservation:
    """A telemetry row (reference or variant) as the validator's record."""
    values = {name: row[name] for name in TelemetryObservation.__slots__}
    values["observed_at"] = datetime.fromisoformat(row["observed_at"])
    values["ingested_at"] = datetime.fromisoformat(row["ingested_at"])
    values["flags"] = tuple(row["flags"])
    return TelemetryObservation(**values)


def transaction_entity(row: Mapping[str, Any]) -> Entity:
    """A transaction row (``anomaly_records.transaction_row``, or its exported variant
    row) as a stored record."""
    created = datetime.fromisoformat(row["created_at"])
    attributes = {name: value for name, value in row.items() if name not in _TRANSACTION_FIELDS}
    return TRANSACTION_CLASSES[row["entity_type"]](
        id=row["id"], attributes=attributes, created_at=created, updated_at=created)


class VariantStore:
    """A store's records with its transactions replaced by a variant's. Read-only.

    Offers the reads of ``validation.Snapshot``. A redelivered transaction is listed
    twice and resolves to its last delivery.
    """

    def __init__(self, persistence: Any, transactions: Sequence[Entity]) -> None:
        base = Snapshot.of(persistence)
        kept = tuple(entity for entity in base.entities()
                     if entity.entity_type not in TRANSACTION_TYPES)
        self._entities = (*kept, *transactions)
        self._events = base.events()
        self._index = {(entity.entity_type, entity.id): entity for entity in self._entities}

    def entities(self) -> tuple[Any, ...]:
        return self._entities

    def events(self) -> tuple[Any, ...]:
        return self._events

    def entity(self, entity_type: str, entity_id: str) -> Any:
        return self._index.get((entity_type, entity_id))


def validate_variant(persistence: Any, rows: Sequence[Mapping[str, Any]], *,
                     window: Interval | None = None) -> tuple[ValidationReport, ...]:
    """One report per tenant of the store, for the variant ``rows`` (any record types)."""
    telemetry = [observation(row) for row in rows if "observation_id" in row]
    store = VariantStore(persistence, [transaction_entity(row) for row in rows
                                       if row.get("entity_type") in TRANSACTION_TYPES])
    allowances, declared = anomaly_allowances(), provenance(rows)
    return tuple(
        validate_partition(store, tenant,
                           telemetry=[item for item in telemetry if item.tenant_id == tenant],
                           window=window, allowances=allowances, provenance=declared)
        for tenant in partitions(store))

