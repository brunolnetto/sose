"""Fuel and toll transactions: immutable third-party evidence (#767).

A fuel transaction is what a card issuer recorded; a toll transaction is what a toll
operator posted (specification, sections 4.8 and 4.9). Both are immutable records of
the tenant aggregate, without a lifecycle: Fleet never edits one. This module holds
the typed records, their validation and the read side; ``transaction_ingest``
records them. See ``docs/examples/fleet-management/transactions.md``.

Correction policy (``transactions.md``, section 3): a record is never rewritten or
deleted. A reversal or a correction is a new record whose ``supersedes`` names the
record it reverses or corrects; a record is superseded at most once, so the records
of one fact form a chain. ``TransactionHistory`` reads a chain and derives its
status and effective values; nothing is written back on the superseded record.

A purchase is evidence, not consumption: nothing here, and nothing that records a
transaction, changes a vehicle, a tank level or a trip. The trip and the assignment
of a transaction are derived (specification 6.4) and may be empty or unresolved.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, fields
from datetime import datetime
from typing import Any, ClassVar

from sose.core.entity_reads import entity_reads_of
from sose.domain.entity import Entity

from . import identity, vocabulary
from .assignment import AssignmentFact, effective_at, parse_instant
from .entities import Check, FleetEntity, FleetEntityError, _check_attributes, _identifier
from .trip import FleetTrip, trip_at, trips

FUEL_TRANSACTION_TYPE = "fleet_fuel_transaction"
TOLL_TRANSACTION_TYPE = "fleet_toll_transaction"
TRANSACTION_TYPES = (FUEL_TRANSACTION_TYPE, TOLL_TRANSACTION_TYPE)
# Kinds that report a fact, and kinds that supersede an earlier record of it.
SUCCESSOR_KINDS = ("reversal", "correction")
FUEL_KINDS = ("purchase", "declined", *SUCCESSOR_KINDS)
TOLL_KINDS = ("charge", *SUCCESSOR_KINDS)
# Kinds that cannot be superseded: nothing was sold, or the fact was withdrawn.
FINAL_KINDS = frozenset({"declined", "reversal"})
# The unit of every quantity a record stores (``transactions.md``, section 2).
UNITS: Mapping[str, str] = {
    "volume_ml": "millilitre",
    "amount_minor": "minor unit of `currency` (exponent: vocabulary.CURRENCY_EXPONENTS)",
}


class FleetTransactionError(FleetEntityError):
    """A transaction is invalid, conflicts with a recorded one, or breaks an invariant."""


def _optional_identifier(value: object) -> bool:
    return value is None or _identifier(value)


def _positive(value: object) -> bool:
    return type(value) is int and value > 0


def _optional_positive(value: object) -> bool:
    return value is None or _positive(value)


def _instant(value: object) -> bool:
    return parse_instant(value) is not None


def _one_of(values: tuple[str, ...]) -> Check:
    return lambda value: isinstance(value, str) and value in values


_COMMON: Mapping[str, Check] = {
    "tenant_id": _identifier, "source": _identifier, "external_id": _identifier,
    "supersedes": _optional_identifier, "vehicle_id": _optional_identifier,
    "currency": _one_of(tuple(vocabulary.CURRENCY_EXPONENTS)), "occurred_at": _instant,
}


@dataclass(slots=True)
class FleetTransaction(FleetEntity):
    """Common accessors of fuel and toll transactions. ``vehicle_id`` is the
    attributed vehicle and is ``None`` when the reported reference did not resolve."""

    KINDS: ClassVar[tuple[str, ...]] = ()
    REPORTED: ClassVar[str] = ""
    FACT: ClassVar[tuple[str, ...]] = ()

    @property
    def kind(self) -> str:
        return self.attributes["kind"]

    @property
    def source(self) -> str:
        return self.attributes["source"]

    @property
    def external_id(self) -> str:
        return self.attributes["external_id"]

    @property
    def supersedes(self) -> str | None:
        return self.attributes["supersedes"]

    @property
    def vehicle_id(self) -> str | None:
        return self.attributes["vehicle_id"]

    @property
    def amount_minor(self) -> int | None:
        return self.attributes["amount_minor"]

    @property
    def currency(self) -> str:
        return self.attributes["currency"]

    @property
    def occurred_at(self) -> datetime:
        return datetime.fromisoformat(self.attributes["occurred_at"])

    @property
    def reported_at(self) -> datetime:
        """When the third party recorded (fuel) or posted (toll) the record."""
        return datetime.fromisoformat(self.attributes[self.REPORTED])

    @property
    def ingested_at(self) -> datetime | None:
        """When Fleet recorded it: the logical ``created_at`` of the record."""
        return self.created_at

    @property
    def signed_amount_minor(self) -> int | None:
        """The amount with the sign of its kind: a reversal withdraws its amount."""
        amount = self.amount_minor
        if amount is None or self.kind != "reversal":
            return amount
        return -amount

    def fact(self) -> tuple[object, ...]:
        """The reported values that identify the fact, without the record identifiers."""
        return tuple(self.attributes[name] for name in self.FACT)


@dataclass(slots=True)
class FleetFuelTransaction(FleetTransaction):
    """A fuel purchase record of a card issuer (specification 4.8). Not consumption."""

    entity_type: str = FUEL_TRANSACTION_TYPE
    KINDS: ClassVar[tuple[str, ...]] = FUEL_KINDS
    REPORTED: ClassVar[str] = "recorded_at"
    FACT: ClassVar[tuple[str, ...]] = (
        "source", "card_ref", "station", "fuel_type", "volume_ml", "amount_minor", "currency",
        "occurred_at",
    )
    SCHEMA: ClassVar[Mapping[str, Check]] = {
        **_COMMON, "kind": _one_of(FUEL_KINDS), "driver_id": _optional_identifier,
        "card_ref": _identifier, "station": _identifier,
        "fuel_type": _one_of(vocabulary.FUEL_PRODUCTS), "volume_ml": _optional_positive,
        "amount_minor": _optional_positive, "recorded_at": _instant,
    }

    @property
    def driver_id(self) -> str | None:
        return self.attributes["driver_id"]

    @property
    def volume_ml(self) -> int | None:
        return self.attributes["volume_ml"]


@dataclass(slots=True)
class FleetTollTransaction(FleetTransaction):
    """A toll charge posted by a toll operator (specification 4.9). Carries no trip."""

    entity_type: str = TOLL_TRANSACTION_TYPE
    KINDS: ClassVar[tuple[str, ...]] = TOLL_KINDS
    REPORTED: ClassVar[str] = "posted_at"
    FACT: ClassVar[tuple[str, ...]] = (
        "source", "tag_ref", "toll_point", "amount_minor", "currency", "occurred_at",
    )
    SCHEMA: ClassVar[Mapping[str, Check]] = {
        **_COMMON, "kind": _one_of(TOLL_KINDS), "tag_ref": _identifier,
        "toll_point": _identifier, "amount_minor": _positive, "posted_at": _instant,
    }


TRANSACTION_CLASSES: Mapping[str, type[FleetTransaction]] = {
    FUEL_TRANSACTION_TYPE: FleetFuelTransaction, TOLL_TRANSACTION_TYPE: FleetTollTransaction,
}
_RECIPES = {
    FUEL_TRANSACTION_TYPE: identity.fuel_transaction_id,
    TOLL_TRANSACTION_TYPE: identity.toll_transaction_id,
}


def transaction_id(entity_type: str, tenant: str, source: str, external_id: str) -> str:
    return _RECIPES[entity_type](tenant, source, external_id)


def as_transaction(entity: Entity) -> FleetTransaction:
    """The typed transaction of ``entity``, as stored by any persistence adapter."""
    cls = TRANSACTION_CLASSES.get(entity.entity_type)
    if cls is None:
        raise FleetTransactionError(f"{entity.entity_type!r} is not a Fleet transaction type")
    if type(entity) is cls:
        return entity  # type: ignore[return-value]
    return cls(**{field.name: getattr(entity, field.name) for field in fields(Entity)})


def validate_transaction(entity: Entity) -> FleetTransaction:
    """Check attributes, identity, kind and timestamps of one record; return it typed."""
    typed = as_transaction(entity)
    try:
        _check_attributes(typed)
    except FleetEntityError as exc:
        raise FleetTransactionError(str(exc)) from exc
    name = f"{typed.entity_type} {typed.id}"
    if typed.state:
        raise FleetTransactionError(f"{name}: a transaction has no lifecycle state")
    expected = transaction_id(typed.entity_type, typed.tenant_id, typed.source, typed.external_id)
    if typed.id != expected:
        raise FleetTransactionError(f"{name}: id does not recompute from its tenant, source "
                                    f"and external_id")
    _check_kind(typed, name)
    _check_times(typed, name)
    return typed


def _check_kind(record: FleetTransaction, name: str) -> None:
    if (record.supersedes is None) == (record.kind in SUCCESSOR_KINDS):
        raise FleetTransactionError(f"{name}: exactly a reversal or a correction supersedes "
                                    f"a record")
    values = [record.attributes.get(key) for key in ("amount_minor", "volume_ml")
              if key in record.SCHEMA]
    if record.kind == "declined":
        if any(value is not None for value in values):
            raise FleetTransactionError(f"{name}: a declined purchase sold nothing")
    elif any(value is None for value in values):
        raise FleetTransactionError(f"{name}: a {record.kind} records its quantity and amount")


def _check_times(record: FleetTransaction, name: str) -> None:
    if record.reported_at < record.occurred_at:
        raise FleetTransactionError(f"{name}: {record.REPORTED} is before occurred_at "
                                    f"(FLEET-T4)")
    if record.ingested_at is not None and record.ingested_at < record.reported_at:
        raise FleetTransactionError(f"{name}: ingested before the third party reported it")


# --- read side ----------------------------------------------------------------------


def transactions(persistence: Any, tenant: str, entity_type: str, *,
                 vehicle_id: str | None = None) -> tuple[FleetTransaction, ...]:
    """A tenant's records of ``entity_type``, by ``(occurred_at, reported_at, id)``.

    With ``vehicle_id``, only the records attributed to it; ``unattributed`` reads
    the records whose vehicle did not resolve.
    """
    persistence = entity_reads_of(persistence)
    if entity_type not in TRANSACTION_CLASSES:
        raise FleetTransactionError(f"{entity_type!r} is not a Fleet transaction type")
    found = (as_transaction(entity) for entity in persistence.entities()
             if entity.entity_type == entity_type
             and entity.attributes.get("tenant_id") == tenant)
    return tuple(sorted(
        (item for item in found if vehicle_id in (None, item.vehicle_id)),
        key=lambda item: (item.occurred_at, item.reported_at, item.id),
    ))


def unattributed(persistence: Any, tenant: str, entity_type: str
                 ) -> tuple[FleetTransaction, ...]:
    """The records of ``entity_type`` whose vehicle reference did not resolve."""
    return tuple(item for item in transactions(persistence, tenant, entity_type)
                 if item.vehicle_id is None)


@dataclass(frozen=True, slots=True)
class TransactionHistory:
    """The records of one fact: the original first, each one superseding the previous."""

    records: tuple[FleetTransaction, ...]

    @property
    def original(self) -> FleetTransaction:
        return self.records[0]

    @property
    def latest(self) -> FleetTransaction:
        return self.records[-1]

    @property
    def status(self) -> str:
        """``declined``, ``reversed``, ``corrected`` or ``recorded`` (derived)."""
        latest = self.latest.kind
        if latest == "declined":
            return "declined"
        if latest == "reversal":
            return "reversed"
        return "corrected" if latest == "correction" else "recorded"

    @property
    def effective(self) -> FleetTransaction | None:
        """The record whose values stand: ``None`` when declined or reversed."""
        return None if self.latest.kind in FINAL_KINDS else self.latest


def histories(persistence: Any, tenant: str, entity_type: str
              ) -> tuple[TransactionHistory, ...]:
    """Every fact of a tenant, ordered by its original record."""
    records = transactions(persistence, tenant, entity_type)
    successor = {item.supersedes: item for item in records if item.supersedes is not None}
    result = []
    for original in (item for item in records if item.supersedes is None):
        chain = [original]
        while chain[-1].id in successor:
            chain.append(successor[chain[-1].id])
        result.append(TransactionHistory(tuple(chain)))
    return tuple(result)


def history_of(persistence: Any, record: FleetTransaction) -> TransactionHistory:
    """The history that contains ``record``."""
    for item in histories(persistence, record.tenant_id, record.entity_type):
        if any(member.id == record.id for member in item.records):
            return item
    raise FleetTransactionError(f"{record.entity_type} {record.id} is not recorded")


def duplicates(persistence: Any, tenant: str, entity_type: str
               ) -> tuple[tuple[TransactionHistory, ...], ...]:
    """Groups of standing facts whose effective records report the same values under
    different ``external_id`` (a double posting). Derived, never stored: the third
    party resolves a duplicate by reversing one of them."""
    groups: dict[tuple[object, ...], list[TransactionHistory]] = {}
    for item in histories(persistence, tenant, entity_type):
        if item.effective is not None:
            groups.setdefault(item.effective.fact(), []).append(item)
    return tuple(tuple(group) for group in groups.values() if len(group) > 1)


@dataclass(frozen=True, slots=True)
class TripCorrelation:
    """The trip a record falls into, by the rule of specification 6.4 (derived).

    ``status`` is ``trip`` (one trip of the attributed vehicle contains
    ``occurred_at``), ``no_trip`` (none does: ambiguity 5) or ``unattributed`` (the
    vehicle did not resolve). An unattributed record is never matched to a trip:
    ``candidates`` lists the tenant's trips that contain the instant, unchosen.
    """

    status: str
    trip: FleetTrip | None = None
    candidates: tuple[FleetTrip, ...] = ()


def correlate_trip(persistence: Any, record: FleetTransaction) -> TripCorrelation:
    """Correlate ``record`` with a trip on its ``occurred_at`` (``trip.trip_at``)."""
    at = record.occurred_at
    if record.vehicle_id is None:
        return TripCorrelation("unattributed", candidates=tuple(
            item for item in trips(persistence, record.tenant_id)
            if item.interval is not None and item.interval.contains(at)))
    found = trip_at(persistence, record.tenant_id, record.vehicle_id, at)
    return TripCorrelation("no_trip") if found is None else TripCorrelation("trip", found)


def correlate_assignment(persistence: Any, record: FleetTransaction
                         ) -> tuple[AssignmentFact, ...]:
    """The assignment of the attributed vehicle in force at ``occurred_at`` (at most one,
    FLEET-X1), as known now; empty when there is none or the vehicle did not resolve.
    Its driver is the derived driver of the record, not a stored one."""
    if record.vehicle_id is None:
        return ()
    return effective_at(persistence, record.tenant_id, record.occurred_at,
                        vehicle_id=record.vehicle_id)
