"""Record fuel and toll transactions through the ``Engine`` (#767).

A third party reports a record (``FuelReport``, ``TollReport``); Fleet appends it as an
immutable entity and one ``fleet.*_transaction_recorded`` event, in one transaction,
at the engine's logical ``now`` (the ingestion instant). Nothing else is written: no
vehicle, trip, assignment, tank level or consumption changes because a fuel or toll
record exists (specification, rule 6.2.1).

Idempotency: the identity is the tenant, the source and the source's ``external_id``.
Recording the same report again returns the stored record and writes nothing; the
same ``external_id`` with other values is refused, because the third party corrects
a record with a new one (``transactions.md``, section 3).

Each event has the causation of the step that recorded it (``caused_by``) and the
identity of the fact's original record as correlation id, so every record of one
fact is correlated; the trip is never stored on it (specification 4.9).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from sose.accounting.chart import AccountingContractError
from sose.accounting.effects import to_minor_units
from sose.core.entity_reads import entity_reads_of

from . import vocabulary
from .factories import tenant_entity
from .transactions import (
    FINAL_KINDS,
    FUEL_TRANSACTION_TYPE,
    TOLL_TRANSACTION_TYPE,
    TRANSACTION_CLASSES,
    FleetFuelTransaction,
    FleetTollTransaction,
    FleetTransaction,
    FleetTransactionError,
    as_transaction,
    transaction_id,
    transactions,
    validate_transaction,
)

TRANSACTION_SCOPE = "fleet.transaction"
RECORDED_EVENTS = {
    FUEL_TRANSACTION_TYPE: "fleet.fuel_transaction_recorded",
    TOLL_TRANSACTION_TYPE: "fleet.toll_transaction_recorded",
}
TRANSITION_EVENT = "entity.state_transition"


@dataclass(frozen=True, kw_only=True)
class _Report:
    tenant_id: str
    source: str
    external_id: str
    kind: str
    occurred_at: datetime
    currency: str
    amount_minor: int | None
    vehicle_id: str | None = None
    supersedes: str | None = None


@dataclass(frozen=True, kw_only=True)
class FuelReport(_Report):
    """A card issuer's record. ``volume_ml`` and ``amount_minor`` are ``None`` only for
    a ``declined`` purchase; ``driver_id`` is set when the card identifies a driver."""

    recorded_at: datetime
    card_ref: str
    station: str
    fuel_type: str
    volume_ml: int | None
    driver_id: str | None = None


@dataclass(frozen=True, kw_only=True)
class TollReport(_Report):
    """A toll operator's posting. ``tag_ref`` is the tag or plate the operator read."""

    posted_at: datetime
    tag_ref: str
    toll_point: str


def minor_units(amount: float | str | Decimal, currency: str) -> int:
    """``amount`` in integer minor units of ``currency``, exactly; more decimals than
    the currency has are refused, never rounded (``sose.accounting`` convention)."""
    exponent = vocabulary.CURRENCY_EXPONENTS.get(currency)
    if exponent is None:
        raise FleetTransactionError(f"unknown currency {currency!r}")
    try:
        return to_minor_units(amount, exponent)
    except AccountingContractError as exc:
        raise FleetTransactionError(str(exc)) from exc


def millilitres(volume_l: float | str | Decimal) -> int:
    """A volume in litres as integer millilitres, exactly (at most three decimals)."""
    try:
        return to_minor_units(volume_l, 3)
    except AccountingContractError as exc:
        raise FleetTransactionError(str(exc)) from exc


def record_fuel_transaction(engine: Any, report: FuelReport, *, caused_by: Any = None
                            ) -> FleetFuelTransaction:
    """Record a card issuer's fuel record; see the module docstring."""
    return _record(engine, FUEL_TRANSACTION_TYPE, report, caused_by)  # type: ignore[return-value]


def record_toll_transaction(engine: Any, report: TollReport, *, caused_by: Any = None
                            ) -> FleetTollTransaction:
    """Record a toll operator's posting; see the module docstring."""
    return _record(engine, TOLL_TRANSACTION_TYPE, report, caused_by)  # type: ignore[return-value]


def _record(engine: Any, entity_type: str, report: _Report, caused_by: Any) -> FleetTransaction:
    persistence, now = engine.persistence, engine.context.clock.now
    attributes = {name: value.isoformat() if isinstance(value, datetime) else value
                  for name, value in asdict(report).items()}
    candidate = TRANSACTION_CLASSES[entity_type](
        id=transaction_id(entity_type, report.tenant_id, report.source, report.external_id),
        attributes=attributes, created_at=now, updated_at=now)
    stored = persistence.entity(entity_type, candidate.id)
    if stored is not None:
        return _replayed(as_transaction(stored), candidate)
    validate_transaction(candidate)
    _check_tenant(persistence, candidate)
    _check_vehicle(persistence, candidate)
    original = _check_successor(persistence, candidate)
    event = engine.context.events.create(
        RECORDED_EVENTS[entity_type], entity=candidate, caused_by=caused_by,
        correlation_id=original, key=(TRANSACTION_SCOPE, candidate.id, "recorded"),
        kind=candidate.kind, source=candidate.source, external_id=candidate.external_id,
        supersedes=candidate.supersedes,
    )
    with persistence.transaction() as uow:
        uow.save_entity(candidate)
        uow.append_event(event)
    return candidate


def _replayed(stored: FleetTransaction, candidate: FleetTransaction) -> FleetTransaction:
    if stored.attributes != candidate.attributes:
        raise FleetTransactionError(
            f"{candidate.source} record {candidate.external_id} was recorded with other "
            f"values; a correction is a new record that supersedes it")
    return stored


# --- checks --------------------------------------------------------------------------


def _check_tenant(persistence: Any, record: FleetTransaction) -> None:
    tenant = tenant_entity(persistence, record.tenant_id, "fleet_tenant", record.tenant_id)
    if tenant is None:
        raise FleetTransactionError(f"tenant {record.tenant_id} is not recorded")
    if record.currency != tenant.attributes["currency"]:
        raise FleetTransactionError(f"amounts of tenant {record.tenant_id} are in "
                                    f"{tenant.attributes['currency']}, not {record.currency}")
    driver = record.attributes.get("driver_id")
    if driver is not None and tenant_entity(persistence, record.tenant_id, "fleet_driver",
                                            driver) is None:
        raise FleetTransactionError(f"driver {driver} is not a driver of tenant "
                                    f"{record.tenant_id} (FLEET-R1)")


def _check_vehicle(persistence: Any, record: FleetTransaction) -> None:
    """An attributed vehicle is the tenant's and exists at ``occurred_at`` (FLEET-T3)."""
    if record.vehicle_id is None:
        return
    vehicle = tenant_entity(persistence, record.tenant_id, "fleet_vehicle", record.vehicle_id)
    if vehicle is None:
        raise FleetTransactionError(f"vehicle {record.vehicle_id} is not a vehicle of tenant "
                                    f"{record.tenant_id} (FLEET-R1)")
    if vehicle.created_at is not None and record.occurred_at < vehicle.created_at:
        raise FleetTransactionError(f"vehicle {vehicle.id} did not exist at "
                                    f"{record.occurred_at.isoformat()} (FLEET-T3)")
    retired = _retired_at(persistence, vehicle.id)
    if retired is not None and record.occurred_at >= retired:
        raise FleetTransactionError(f"vehicle {vehicle.id} was retired at "
                                    f"{retired.isoformat()} (FLEET-T3)")


def _retired_at(persistence: Any, vehicle_id: str) -> datetime | None:
    return next((event.occurred_at for event in persistence.events()
                 if event.name == TRANSITION_EVENT and event.entity_type == "fleet_vehicle"
                 and event.entity_id == vehicle_id and event.payload["to_state"] == "retired"),
                None)


def _check_successor(persistence: Any, record: FleetTransaction) -> str:
    """Check what a reversal or correction supersedes; return the original's id."""
    if record.supersedes is None:
        return record.id
    target = _target(persistence, record)
    name = f"{record.kind} {record.id}"
    if record.reported_at < target.reported_at:
        raise FleetTransactionError(f"{name}: reported before the record it supersedes")
    if record.kind == "reversal":
        if record.occurred_at < target.occurred_at:
            raise FleetTransactionError(f"{name}: occurs before the record it reverses")
        if _amounts(record) != _amounts(target):
            raise FleetTransactionError(f"{name}: a reversal withdraws the whole record: "
                                        f"{_amounts(target)}, not {_amounts(record)}")
    return _original(persistence, target)


def _target(persistence: Any, record: FleetTransaction) -> FleetTransaction:
    persistence = entity_reads_of(persistence)
    stored = persistence.entity(record.entity_type, record.supersedes)
    if stored is None or stored.attributes.get("tenant_id") != record.tenant_id:
        raise FleetTransactionError(f"{record.supersedes} is not a {record.entity_type} of "
                                    f"tenant {record.tenant_id}")
    target = as_transaction(stored)
    if target.kind in FINAL_KINDS:
        raise FleetTransactionError(f"a {target.kind} record cannot be superseded")
    taken = [item.id for item in transactions(persistence, record.tenant_id, record.entity_type)
             if item.supersedes == target.id]
    if taken:
        raise FleetTransactionError(f"{target.id} is already superseded by {taken[0]}")
    return target


def _amounts(record: FleetTransaction) -> tuple[object, ...]:
    return (record.amount_minor, record.currency, record.attributes.get("volume_ml"))


def _original(persistence: Any, record: FleetTransaction) -> str:
    persistence = entity_reads_of(persistence)
    while record.supersedes is not None:
        record = as_transaction(persistence.entity(record.entity_type, record.supersedes))
    return record.id
