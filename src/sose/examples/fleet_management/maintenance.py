"""Fleet maintenance composed with the MRO domain (#768): the association and reads.

MRO owns the maintenance work order: its ``WorkOrder`` and ``PartDemand`` entities,
their StateCharts (``sose.examples.mro.statecharts``), technicians, bays and spare
parts. Fleet does not copy or extend any of it (specification, section 10.1). Fleet
owns only three things, all here or in ``maintenance_lifecycle``:

- the **association** of one MRO work order with one vehicle: a ``fleet_maintenance``
  record (``FleetMaintenance``), immutable, with no lifecycle, saved once;
- the **effect** on the vehicle: the vehicle chart's ``schedule_maintenance`` and
  ``maintenance_completed`` events (#765), dispatched by ``maintenance_lifecycle``;
- the **unavailability windows**, derived from the vehicle's own transition events
  (``windows``, ``window_at``), never stored.

``build_composed_registry`` is the composition of the two domains in one ``Engine``:
the Fleet registry plus MRO's two charts, imported, not copied. The rules and their
limits are documented in ``docs/examples/fleet-management/maintenance.md``.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, fields
from datetime import datetime
from typing import Any, ClassVar

from sose.core.entity_reads import entity_reads_of
from sose.domain.entity import Entity
from sose.domain.registry import DomainRegistry, EntityType
from sose.examples.mro.statecharts import PartDemandChart, WorkOrderChart

from . import identity
from .entities import (
    _OWNED,
    Check,
    FleetEntity,
    FleetEntityError,
    _check_attributes,
    _identifier,
    _one_of,
    build_registry,
)

MAINTENANCE_TYPE = "fleet_maintenance"
WORK_ORDER_TYPE = "work_order"
PART_DEMAND_TYPE = "part_demand"
TRANSITION_EVENT = "entity.state_transition"
MAINTENANCE_STATE = "under_maintenance"
# Why Fleet took the vehicle to the workshop: maintenance that fell due, or the
# ``request_maintenance`` outcome of a fault triage (#765).
REASONS = ("scheduled", "fault")
# MRO work-order states Fleet reads, never writes. The work is done once the order is
# ``completed`` (``closed`` follows it); ``cancelled`` ends it without the work.
DONE_STATES = frozenset({"completed", "closed"})
CANCELLED_STATES = frozenset({"cancelled"})
SETTLED_STATES = DONE_STATES | CANCELLED_STATES


class FleetMaintenanceError(FleetEntityError):
    """A maintenance association is invalid, conflicts, or cannot be made now."""


def _window(value: object) -> bool:
    return type(value) is int and value >= 0


@dataclass(slots=True)
class FleetMaintenance(FleetEntity):
    """One MRO work order associated with one vehicle (specification 4.10).

    ``ordinal`` numbers the vehicle's associations; ``window`` is the 0-based index of
    the vehicle's maintenance window (its entries into ``under_maintenance``) the work
    order belongs to. ``part_demand_id`` is set when Fleet raised the work order.
    """

    entity_type: str = MAINTENANCE_TYPE
    SCHEMA: ClassVar[Mapping[str, Check]] = {
        **_OWNED, "vehicle_id": _identifier, "work_order_id": _identifier,
        "part_demand_id": _identifier, "reason": _one_of(REASONS), "window": _window,
    }
    OPTIONAL: ClassVar[frozenset[str]] = frozenset({"part_demand_id"})

    @property
    def vehicle_id(self) -> str:
        return self.attributes["vehicle_id"]

    @property
    def work_order_id(self) -> str:
        return self.attributes["work_order_id"]

    @property
    def part_demand_id(self) -> str | None:
        return self.attributes.get("part_demand_id")

    @property
    def reason(self) -> str:
        return self.attributes["reason"]

    @property
    def window(self) -> int:
        return self.attributes["window"]


def build_composed_registry() -> DomainRegistry:
    """The Fleet registry plus MRO's ``work_order`` and ``part_demand`` charts.

    One ``Engine`` built on it dispatches both domains' transitions on one store; the
    MRO charts are MRO's own classes, so their legality is MRO's, unchanged.
    """
    registry = build_registry()
    registry.register(EntityType(WORK_ORDER_TYPE, WorkOrderChart))
    registry.register(EntityType(PART_DEMAND_TYPE, PartDemandChart))
    return registry


def as_maintenance(entity: Entity) -> FleetMaintenance:
    """The typed association of ``entity``, as stored by any persistence adapter."""
    if entity.entity_type != MAINTENANCE_TYPE:
        raise FleetMaintenanceError(f"{entity.entity_type!r} is not {MAINTENANCE_TYPE}")
    if type(entity) is FleetMaintenance:
        return entity
    return FleetMaintenance(**{field.name: getattr(entity, field.name) for field in fields(Entity)})


def validate_maintenance(entity: Entity) -> FleetMaintenance:
    """Check attributes, the empty state and the identity of one association."""
    typed = as_maintenance(entity)
    try:
        _check_attributes(typed)
    except FleetEntityError as exc:
        raise FleetMaintenanceError(str(exc)) from exc
    name = f"{MAINTENANCE_TYPE} {typed.id}"
    if typed.state:
        raise FleetMaintenanceError(f"{name}: an association has no lifecycle state")
    if typed.id != identity.maintenance_id(typed.vehicle_id, typed.ordinal):
        raise FleetMaintenanceError(f"{name}: id does not recompute from its vehicle and ordinal")
    return typed


# --- read side ----------------------------------------------------------------------


def maintenance_links(persistence: Any, vehicle: Entity) -> tuple[FleetMaintenance, ...]:
    """The associations of ``vehicle`` in its tenant, by ordinal."""
    persistence = entity_reads_of(persistence)
    tenant = vehicle.attributes["tenant_id"]
    found = (as_maintenance(entity) for entity in persistence.entities()
             if entity.entity_type == MAINTENANCE_TYPE
             and entity.attributes.get("tenant_id") == tenant
             and entity.attributes.get("vehicle_id") == vehicle.id)
    return tuple(sorted(found, key=lambda link: link.ordinal))


def link_of_work_order(persistence: Any, work_order_id: str) -> FleetMaintenance | None:
    """The association that holds ``work_order_id``, in any tenant (at most one)."""
    persistence = entity_reads_of(persistence)
    for entity in persistence.entities():
        if (entity.entity_type == MAINTENANCE_TYPE
                and entity.attributes.get("work_order_id") == work_order_id):
            return as_maintenance(entity)
    return None


def work_order_state(persistence: Any, link: FleetMaintenance) -> str:
    """The current MRO state of the associated work order."""
    persistence = entity_reads_of(persistence)
    work_order = persistence.entity(WORK_ORDER_TYPE, link.work_order_id)
    if work_order is None:
        raise FleetMaintenanceError(f"work order {link.work_order_id} is not recorded")
    return work_order.state


def completion_event(persistence: Any, link: FleetMaintenance) -> Any:
    """The MRO transition that completed the associated work order, if any."""
    return next((event for event in _transitions(persistence, WORK_ORDER_TYPE, link.work_order_id)
                 if event.payload["to_state"] == "completed"), None)


@dataclass(frozen=True, slots=True)
class MaintenanceWindow:
    """One stretch ``[start, end)`` a vehicle spent ``under_maintenance``.

    Derived from the vehicle's transition events: ``start`` is its entry into
    ``under_maintenance``, ``end`` its exit (``None`` while it lasts).
    ``work_order_ids`` are the MRO work orders associated with the window, in order; a
    cancelled one is followed by its successor.
    """

    vehicle_id: str
    index: int
    start: datetime
    end: datetime | None
    work_order_ids: tuple[str, ...]

    def contains(self, at: datetime) -> bool:
        return self.start <= at and (self.end is None or at < self.end)


def window_count(persistence: Any, vehicle: Entity) -> int:
    """How many times the vehicle has entered ``under_maintenance``."""
    return sum(1 for event in _transitions(persistence, "fleet_vehicle", vehicle.id)
               if event.payload["to_state"] == MAINTENANCE_STATE)


def windows(persistence: Any, vehicle: Entity) -> tuple[MaintenanceWindow, ...]:
    """The vehicle's maintenance windows, oldest first (the unavailability projection)."""
    links = maintenance_links(persistence, vehicle)
    bounds: list[list[Any]] = []
    for event in _transitions(persistence, "fleet_vehicle", vehicle.id):
        if event.payload["to_state"] == MAINTENANCE_STATE:
            bounds.append([event.occurred_at, None])
        elif event.payload["from_state"] == MAINTENANCE_STATE:
            bounds[-1][1] = event.occurred_at
    return tuple(
        MaintenanceWindow(vehicle.id, index, start, end,
                          tuple(link.work_order_id for link in links if link.window == index))
        for index, (start, end) in enumerate(bounds)
    )


def window_at(persistence: Any, vehicle: Entity, at: datetime) -> MaintenanceWindow | None:
    """The maintenance window the vehicle is in at instant ``at``, if any."""
    return next((window for window in windows(persistence, vehicle) if window.contains(at)),
                None)


def _transitions(persistence: Any, entity_type: str, entity_id: str) -> Iterable[Any]:
    return [event for event in persistence.events()
            if event.name == TRANSITION_EVENT and event.entity_type == entity_type
            and event.entity_id == entity_id]
