"""Record, reference, existence and maintenance rules of the Fleet validator (#775).

Each function reads the records of one tenant and yields ``Diagnostic`` findings;
none writes. The rules are listed in ``docs/examples/fleet-management/validation.md``:

- **record:** each record passes its type's validator (``validate_entity``,
  ``validate_assignment``, ``validate_trip``, ``validate_maintenance``,
  ``validate_transaction``); the rule is the one the validator names (for example
  ``FLEET-T2``), else ``RECORD``.
- **references:** every reference names a recorded entity of its type
  (``REF-TENANT``, ``REF-FLEET``, ``REF-VEHICLE``, ``REF-DRIVER``,
  ``REF-ASSIGNMENT``, ``REF-TRIP``, ``REF-TRANSACTION``, ``REF-WORK-ORDER``), of
  the record's own tenant (``FLEET-R1``).
- **existence (FLEET-T3):** an assignment that took effect, and an attributed
  transaction, lie within the existence of their vehicle (``check_history`` checks
  trips).
- **MNT-WINDOW:** a maintenance association names a window its vehicle entered, and
  was recorded inside it.
- **unresolved:** an unattributed transaction (``UNRESOLVED-VEHICLE``), a toll that
  falls into no trip of its vehicle (``UNRESOLVED-TRIP``, FLEET-P3 is soft) and a fuel
  purchase with no assignment in force (``UNRESOLVED-ASSIGNMENT``).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator, Mapping
from typing import Any

from sose.core.entity_reads import entity_reads_of
from sose.domain.entity import Entity

from .assignment import ASSIGNMENT_TYPE, as_assignment, validate_assignment
from .diagnostics import UNRESOLVED, Diagnostic
from .entities import ENTITY_TYPES, FleetEntityError, validate_entity
from .history_checks import vehicle_life, within
from .maintenance import (
    MAINTENANCE_TYPE,
    PART_DEMAND_TYPE,
    WORK_ORDER_TYPE,
    as_maintenance,
    validate_maintenance,
    windows,
)
from .transactions import (
    FUEL_TRANSACTION_TYPE,
    TOLL_TRANSACTION_TYPE,
    TRANSACTION_TYPES,
    as_transaction,
    correlate_assignment,
    correlate_trip,
    validate_transaction,
)
from .trip import TRIP_TYPE, validate_trip

VEHICLE, DRIVER, FLEET, TENANT = "fleet_vehicle", "fleet_driver", "fleet_fleet", "fleet_tenant"
RECORD_TYPES = (*ENTITY_TYPES, ASSIGNMENT_TYPE, TRIP_TYPE, MAINTENANCE_TYPE, *TRANSACTION_TYPES)
VALIDATORS: Mapping[str, Callable[[Entity], Any]] = {
    **dict.fromkeys(ENTITY_TYPES, validate_entity), ASSIGNMENT_TYPE: validate_assignment,
    TRIP_TYPE: validate_trip, MAINTENANCE_TYPE: validate_maintenance,
    **dict.fromkeys(TRANSACTION_TYPES, validate_transaction),
}
_TRANSACTION = (("vehicle_id", VEHICLE),)
# Attribute -> the entity type it references, per record type.
REFERENCES: Mapping[str, tuple[tuple[str, str], ...]] = {
    VEHICLE: (("fleet_id", FLEET),),
    DRIVER: (("home_fleet_id", FLEET),),
    ASSIGNMENT_TYPE: (("vehicle_id", VEHICLE), ("driver_id", DRIVER)),
    TRIP_TYPE: (("vehicle_id", VEHICLE), ("assignment_id", ASSIGNMENT_TYPE)),
    MAINTENANCE_TYPE: (("vehicle_id", VEHICLE), ("work_order_id", WORK_ORDER_TYPE),
                       ("part_demand_id", PART_DEMAND_TYPE)),
    FUEL_TRANSACTION_TYPE: (*_TRANSACTION, ("driver_id", DRIVER),
                            ("supersedes", FUEL_TRANSACTION_TYPE)),
    TOLL_TRANSACTION_TYPE: (*_TRANSACTION, ("supersedes", TOLL_TRANSACTION_TYPE)),
}
REFERENCE_RULES: Mapping[str, str] = {
    TENANT: "REF-TENANT", FLEET: "REF-FLEET", VEHICLE: "REF-VEHICLE", DRIVER: "REF-DRIVER",
    ASSIGNMENT_TYPE: "REF-ASSIGNMENT", TRIP_TYPE: "REF-TRIP",
    FUEL_TRANSACTION_TYPE: "REF-TRANSACTION", TOLL_TRANSACTION_TYPE: "REF-TRANSACTION",
    WORK_ORDER_TYPE: "REF-WORK-ORDER", PART_DEMAND_TYPE: "REF-WORK-ORDER",
}
_NAMED_RULE = re.compile(r"\((FLEET-[A-Z]+\d+)\)")


def tenant_records(persistence: Any, tenant: str) -> tuple[Entity, ...]:
    """The Fleet records owned by ``tenant``, by type and identity."""
    persistence = entity_reads_of(persistence)
    return tuple(sorted(
        (entity for entity in persistence.entities()
         if entity.entity_type in RECORD_TYPES and entity.attributes.get("tenant_id") == tenant),
        key=lambda entity: (entity.entity_type, entity.id)))


def _finding(rule: str, record: Entity, detail: str, verdict: str | None = None) -> Diagnostic:
    if verdict is None:
        return Diagnostic(rule, record.entity_type, record.id, detail)
    return Diagnostic(rule, record.entity_type, record.id, detail, verdict)


def record_rules(records: Iterable[Entity]) -> Iterator[Diagnostic]:
    """Each record against its type's validator."""
    for record in records:
        try:
            VALIDATORS[record.entity_type](record)
        except FleetEntityError as exc:
            named = _NAMED_RULE.search(str(exc))
            yield _finding("RECORD" if named is None else named.group(1), record, str(exc))


def _resolve(persistence: Any, record: Entity, attribute: str, target_type: str
             ) -> Diagnostic | None:
    persistence = entity_reads_of(persistence)
    value = record.attributes.get(attribute)
    if value is None:
        return None
    target = persistence.entity(target_type, value)
    if target is None:
        return _finding(REFERENCE_RULES[target_type], record,
                        f"{attribute} {value}: no {target_type} is recorded")
    owner = target.attributes.get("tenant_id")
    tenant = record.attributes.get("tenant_id")
    if owner is not None and owner != tenant:
        return _finding("FLEET-R1", record,
                        f"{attribute} {value} belongs to tenant {owner}, not {tenant}")
    return None


def reference_rules(persistence: Any, tenant: str, records: Iterable[Entity]
                    ) -> Iterator[Diagnostic]:
    """Every reference of every record resolves inside the record's tenant."""
    persistence = entity_reads_of(persistence)
    tenant_known = persistence.entity(TENANT, tenant) is not None
    for record in records:
        if not tenant_known:
            yield _finding("REF-TENANT", record, f"tenant_id {tenant}: no {TENANT} is recorded")
        for attribute, target_type in REFERENCES.get(record.entity_type, ()):
            found = _resolve(persistence, record, attribute, target_type)
            if found is not None:
                yield found


class _Lives:
    """Vehicle existences, read once per vehicle."""

    def __init__(self, persistence: Any) -> None:
        self.persistence, self.cache = persistence, {}

    def __call__(self, vehicle_id: str):
        if vehicle_id not in self.cache:
            vehicle = self.persistence.entity(VEHICLE, vehicle_id)
            self.cache[vehicle_id] = vehicle_life(self.persistence, vehicle)
        return self.cache[vehicle_id]


def existence_rules(persistence: Any, records: Iterable[Entity]) -> Iterator[Diagnostic]:
    """FLEET-T3 for assignments that took effect and for attributed transactions."""
    life = _Lives(persistence)
    for record in records:
        if record.entity_type == ASSIGNMENT_TYPE:
            assignment = as_assignment(record)
            if assignment.state in {"active", "ended"} and not within(
                    assignment.interval, life(assignment.vehicle_id)):
                yield _finding("FLEET-T3", record,
                               f"outside the existence of vehicle {assignment.vehicle_id}")
        elif record.entity_type in TRANSACTION_TYPES:
            transaction = as_transaction(record)
            if (transaction.vehicle_id is not None
                    and not life(transaction.vehicle_id).contains(transaction.occurred_at)):
                yield _finding("FLEET-T3", record, f"occurred outside the existence of vehicle "
                                                   f"{transaction.vehicle_id}")


def maintenance_rules(persistence: Any, records: Iterable[Entity]) -> Iterator[Diagnostic]:
    """MNT-WINDOW: the association's window exists and it was recorded inside it."""
    persistence = entity_reads_of(persistence)
    for record in records:
        if record.entity_type != MAINTENANCE_TYPE:
            continue
        link = as_maintenance(record)
        found = windows(persistence, persistence.entity(VEHICLE, link.vehicle_id))
        if link.window >= len(found):
            yield _finding("MNT-WINDOW", record, f"names window {link.window}; vehicle "
                                                 f"{link.vehicle_id} entered {len(found)}")
            continue
        window = found[link.window]
        if not window.contains(link.created_at):
            yield _finding("MNT-WINDOW", record, f"recorded at {link.created_at.isoformat()}, "
                                                 f"outside window {link.window}")


def unresolved_rules(persistence: Any, records: Iterable[Entity]) -> Iterator[Diagnostic]:
    """Associations the domain allows to be unknown, reported as ``unresolved``."""
    for record in records:
        if record.entity_type not in TRANSACTION_TYPES:
            continue
        transaction = as_transaction(record)
        correlation = correlate_trip(persistence, transaction)
        if correlation.status == "unattributed":
            yield _finding("UNRESOLVED-VEHICLE", record,
                           f"reference did not resolve; {len(correlation.candidates)} "
                           f"candidate trips, none chosen", UNRESOLVED)
        elif transaction.entity_type == TOLL_TRANSACTION_TYPE and correlation.trip is None:
            yield _finding("UNRESOLVED-TRIP", record,
                           f"no trip of vehicle {transaction.vehicle_id} contains occurred_at",
                           UNRESOLVED)
        elif (transaction.entity_type == FUEL_TRANSACTION_TYPE
              and not correlate_assignment(persistence, transaction)):
            yield _finding("UNRESOLVED-ASSIGNMENT", record,
                           f"no assignment of vehicle {transaction.vehicle_id} in force at "
                           f"occurred_at", UNRESOLVED)
