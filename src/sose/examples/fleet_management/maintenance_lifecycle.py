"""Take vehicles to MRO maintenance and back through the ``Engine`` (#768).

Fleet decides that a vehicle needs maintenance, associates an MRO work order with it
and returns it to service when MRO has done the work. The work order's lifecycle is
MRO's: nothing here dispatches a ``work_order`` or ``part_demand`` event.

- ``raise_work_order`` records a new MRO ``WorkOrder`` and its ``PartDemand`` (MRO's
  entity classes, in MRO's initial states, with MRO's attributes) for a vehicle;
- ``link_work_order`` associates an existing MRO work order, such as MRO's own
  reference work order, with a vehicle;
- ``reconcile_maintenance`` reads the work order's MRO state and, once the work is
  done, dispatches the vehicle's ``maintenance_completed``.

The vehicle and the work order are separate aggregates, so one step is several
transactions, ordered so that a retry completes an interrupted step and a replay
changes nothing: the vehicle leaves service first (``schedule_maintenance``, unless a
fault triage already put it in ``under_maintenance``), then the association is saved,
with the new MRO records if Fleet raised them, in one transaction. Every vehicle
command is keyed by the association and the event, never by a version, so it commits
at most once (``Engine.dispatch(..., once=True)``, #811).
"""

from __future__ import annotations

from typing import Any

from sose.core.entity_reads import entity_reads_of
from sose.domain.entity import Entity
from sose.examples.mro.entities import PartDemand, WorkOrder
from sose.examples.mro.simulation_runtime import PART_SKU

from . import identity
from .assignment import assignment_open
from .lifecycle import lifecycle_kwargs
from .maintenance import (
    DONE_STATES,
    MAINTENANCE_STATE,
    MAINTENANCE_TYPE,
    REASONS,
    SETTLED_STATES,
    WORK_ORDER_TYPE,
    FleetMaintenance,
    FleetMaintenanceError,
    as_maintenance,
    completion_event,
    link_of_work_order,
    maintenance_links,
    validate_maintenance,
    window_count,
    work_order_state,
)

MAINTENANCE_SCOPE = "fleet.maintenance"
# Vehicle states ``schedule_maintenance`` leaves (#765): idle or assigned, in service.
SCHEDULABLE_STATES = frozenset({"available", "assigned"})
# Outcomes of ``reconcile_maintenance``.
NOT_IN_MAINTENANCE = "not_in_maintenance"
UNLINKED = "unlinked"
WAITING = "waiting"
CANCELLED = "cancelled"
RETURNED = "returned"


def raise_work_order(engine: Any, vehicle: Entity, *, ordinal: int, reason: str = "scheduled",
                     priority: str = "HIGH", part_sku: str = PART_SKU, quantity: float = 1.0,
                     caused_by: Any = None) -> FleetMaintenance:
    """Raise a ``planned`` MRO work order for ``vehicle`` as its ``ordinal``-th association.

    The work order and its part demand are MRO records (``WorkOrder``, ``PartDemand``)
    whose identities are minted by the entity factory from the association; Fleet
    mints no second identity for them. MRO's process takes it from there (release,
    material, capacity, execution, closure or cancellation).
    """
    link_id = identity.maintenance_id(vehicle.id, ordinal)
    factory = engine.context.entities
    work_order = factory.create(
        WorkOrder, key=(MAINTENANCE_SCOPE, link_id, WORK_ORDER_TYPE), state="planned",
        attributes={"priority": priority, "part_sku": part_sku, "quantity": quantity},
    )
    demand = factory.create(
        PartDemand, key=(MAINTENANCE_SCOPE, link_id, "part_demand"), state="open",
        attributes={"sku": part_sku, "quantity": quantity},
    )
    return _associate(engine, vehicle, ordinal, reason, caused_by,
                      work_order_id=work_order.id, records=(work_order, demand),
                      part_demand_id=demand.id)


def link_work_order(engine: Any, vehicle: Entity, work_order_id: str, *, ordinal: int,
                    reason: str = "scheduled", caused_by: Any = None) -> FleetMaintenance:
    """Associate the existing MRO work order ``work_order_id`` with ``vehicle``.

    The work order must not be done or cancelled yet, and no other vehicle may hold
    it. It is not changed: only the association is saved.
    """
    work_order = engine.persistence.entity(WORK_ORDER_TYPE, work_order_id)
    if work_order is None:
        raise FleetMaintenanceError(f"work order {work_order_id} is not recorded")
    return _associate(engine, vehicle, ordinal, reason, caused_by,
                      work_order_id=work_order_id, records=(), part_demand_id=None)


def reconcile_maintenance(engine: Any, vehicle: Entity, *, caused_by: Any = None) -> str:
    """Reflect the MRO state of the vehicle's current work order on the vehicle.

    Returns ``NOT_IN_MAINTENANCE`` (the vehicle is not ``under_maintenance``),
    ``UNLINKED`` (no work order is associated with its current window yet),
    ``WAITING`` (MRO is still working on it), ``CANCELLED`` (MRO cancelled it: the
    vehicle stays out of service until Fleet associates a successor) or ``RETURNED``
    (the work is done and the vehicle was returned to service). The return is caused
    by MRO's ``complete`` transition unless ``caused_by`` is given.
    """
    current = _vehicle(engine.persistence, vehicle)
    if current.state != MAINTENANCE_STATE:
        return NOT_IN_MAINTENANCE
    window = window_count(engine.persistence, current) - 1
    links = [link for link in maintenance_links(engine.persistence, current)
             if link.window == window]
    if not links:
        return UNLINKED
    link = links[-1]
    state = work_order_state(engine.persistence, link)
    if state in DONE_STATES:
        cause = caused_by if caused_by is not None else completion_event(engine.persistence, link)
        _vehicle_step(engine, current, link.id, "maintenance_completed", cause)
        return RETURNED
    return CANCELLED if state in SETTLED_STATES else WAITING


# --- steps ---------------------------------------------------------------------------


def _associate(engine: Any, vehicle: Entity, ordinal: int, reason: str, caused_by: Any, *,
               work_order_id: str, records: tuple[Entity, ...],
               part_demand_id: str | None) -> FleetMaintenance:
    persistence = engine.persistence
    current = _vehicle(persistence, vehicle)
    link_id = identity.maintenance_id(current.id, ordinal)
    stored = persistence.entity(MAINTENANCE_TYPE, link_id)
    if stored is not None:
        return _replayed(as_maintenance(stored), work_order_id, reason)
    _check_reason(current, reason)
    _check_work_order(persistence, work_order_id, link_id)
    _check_window(persistence, current)
    if current.state in SCHEDULABLE_STATES:
        _vehicle_step(engine, current, link_id, "schedule_maintenance", caused_by)
        current = _vehicle(persistence, current)
    attributes: dict[str, object] = {
        "tenant_id": current.attributes["tenant_id"], "ordinal": ordinal,
        "vehicle_id": current.id, "work_order_id": work_order_id, "reason": reason,
        "window": window_count(persistence, current) - 1,
    }
    if part_demand_id is not None:
        attributes["part_demand_id"] = part_demand_id
    now = engine.context.clock.now
    link = validate_maintenance(FleetMaintenance(
        id=link_id, state="", attributes=attributes, created_at=now, updated_at=now))
    with persistence.transaction() as uow:
        for record in records:
            uow.save_entity(record)
        uow.save_entity(link)
    return link


def _vehicle_step(engine: Any, vehicle: Entity, link_id: str, event: str, caused_by: Any
                  ) -> None:
    command = engine.context.commands.create(
        event, target=vehicle, caused_by=caused_by,
        payload=lifecycle_kwargs(assignment_open=assignment_open(engine.persistence, vehicle)),
        key=(MAINTENANCE_SCOPE, link_id, "vehicle", event),
    )
    engine.dispatch(command, once=True)


# --- checks --------------------------------------------------------------------------


def _vehicle(persistence: Any, vehicle: Entity) -> Entity:
    persistence = entity_reads_of(persistence)
    if vehicle.entity_type != "fleet_vehicle":
        raise FleetMaintenanceError(f"{vehicle.entity_type!r} is not maintained by Fleet")
    stored = persistence.entity("fleet_vehicle", vehicle.id)
    if stored is None:
        raise FleetMaintenanceError(f"vehicle {vehicle.id} is not recorded")
    return stored


def _replayed(stored: FleetMaintenance, work_order_id: str, reason: str) -> FleetMaintenance:
    if (stored.work_order_id, stored.reason) != (work_order_id, reason):
        raise FleetMaintenanceError(
            f"ordinal {stored.ordinal} of vehicle {stored.vehicle_id} is another association")
    return stored


def _check_reason(vehicle: Entity, reason: str) -> None:
    if reason not in REASONS:
        raise FleetMaintenanceError(f"{reason!r} is not a maintenance reason {list(REASONS)}")
    if vehicle.state == MAINTENANCE_STATE:
        return
    if reason == "fault" or vehicle.state not in SCHEDULABLE_STATES:
        raise FleetMaintenanceError(
            f"vehicle {vehicle.id} is {vehicle.state}: a {reason} work order needs it "
            f"{'under maintenance (fault triage)' if reason == 'fault' else 'in service and idle'}")


def _check_work_order(persistence: Any, work_order_id: str, link_id: str) -> None:
    persistence = entity_reads_of(persistence)
    holder = link_of_work_order(persistence, work_order_id)
    if holder is not None and holder.id != link_id:
        raise FleetMaintenanceError(
            f"work order {work_order_id} is associated with vehicle {holder.vehicle_id}")
    work_order = persistence.entity(WORK_ORDER_TYPE, work_order_id)
    if work_order is not None and work_order.state in SETTLED_STATES:
        raise FleetMaintenanceError(f"work order {work_order_id} is already {work_order.state}")


def _check_window(persistence: Any, vehicle: Entity) -> None:
    """At most one work order of a window is unsettled, and a done one closes it."""
    if vehicle.state != MAINTENANCE_STATE:
        return
    window = window_count(persistence, vehicle) - 1
    for link in maintenance_links(persistence, vehicle):
        if link.window != window:
            continue
        state = work_order_state(persistence, link)
        if state not in SETTLED_STATES or state in DONE_STATES:
            raise FleetMaintenanceError(
                f"vehicle {vehicle.id} already has work order {link.work_order_id} ({state})")
