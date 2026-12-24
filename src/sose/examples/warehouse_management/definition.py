from __future__ import annotations

from datetime import datetime

from sose.core.entity_reads import entity_reads_of
from sose.domain.config import DomainDefinition
from sose.export.attributes import AttributeColumn
from sose.persistence.base import Persistence

from .config import WarehouseManagementConfig
from .simulation import (
    REGISTERED_ENTITY_TYPES,
    arrive_truck,
    assign_forklift,
    build_runtime,
    complete_unload,
    seed_reference,
    start_transfer,
)


def _build(
    persistence: Persistence,
    config: WarehouseManagementConfig,
    now: datetime,
    tick: int,
    owner_id: str,
):
    return build_runtime(
        persistence, owner_id=owner_id,
        now=now,
        tick=tick,
        step=config.tick_step,
        random_seed=config.random_seed,
    )


def _seed(persistence: Persistence, config: WarehouseManagementConfig, owner_id: str):
    return seed_reference(
        persistence, owner_id=owner_id,
        now=config.start_at,
        origin_on_hand=config.origin_on_hand,
        transfer_quantity=config.transfer_quantity,
        dock_count=config.dock_count,
        forklift_count=config.forklift_count,
        planned_completion_hours=config.planned_completion_hours,
    )


def _reconcile_tick(persistence, engine, backend, config, entities):
    persistence = entity_reads_of(persistence)
    if not config.auto_progress_transfer:
        return
    shipment = persistence.entity("warehouse_management_shipment", entities.shipment_id)
    if shipment is None:
        raise RuntimeError("configured warehouse shipment was not persisted")
    _advance_shipment(persistence, engine, entities, shipment.state)


def _advance_shipment(persistence, engine, entities, state: str) -> None:
    """Take the one durable step that the shipment's current state allows."""
    if state in {"completed", "handling"}:
        complete_unload(persistence, engine, entities=entities)
    elif state == "planned":
        start_transfer(persistence, engine, entities=entities)
    elif state == "in_transit":
        _advance_in_transit(persistence, engine, entities)
    elif state in {"arrived", "delayed"}:
        arrive_truck(persistence, engine, entities=entities)
    elif state == "docked":
        assign_forklift(persistence, engine, entities=entities)


def _advance_in_transit(persistence, engine, entities) -> None:
    # start_transfer is intentionally recovery-aware: an in-transit shipment may
    # still need the truck transition after a crash between durable phases.
    persistence = entity_reads_of(persistence)
    truck = persistence.entity("warehouse_management_truck", entities.truck_id)
    if truck is not None and truck.state == "scheduled":
        start_transfer(persistence, engine, entities=entities)
    else:
        arrive_truck(persistence, engine, entities=entities)


definition = DomainDefinition(
    name="warehouse_management",
    description=(
        "Multi-site warehouse operations reference domain covering stock, shipments, "
        "truck arrivals, dock occupancy, forklift assignment, and delivery KPIs."
    ),
    config_model=WarehouseManagementConfig,
    build_runtime=_build,
    registered_entity_types=REGISTERED_ENTITY_TYPES,
    seed=_seed,
    reconcile_tick=_reconcile_tick,
    runtime_mutable_fields=frozenset(
        ["tick_step", "random_seed", "auto_progress_transfer"]
    ),
    # Null until set, so the export cannot infer their types (#751).
    export_attributes=(
        AttributeColumn("warehouse_management_shipment", "arrived_at", "timestamp", nullable=True),
        AttributeColumn("warehouse_management_shipment", "assigned_dock_id", "string", nullable=True),
        AttributeColumn("warehouse_management_shipment", "assigned_forklift_id", "string", nullable=True),
        AttributeColumn("warehouse_management_shipment", "completed_at", "timestamp", nullable=True),
    ),
)
