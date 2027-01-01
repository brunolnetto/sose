from __future__ import annotations

from datetime import datetime

from sose.core.entity_reads import entity_reads_of
from sose.domain.config import DomainDefinition
from sose.export.attributes import AttributeColumn
from sose.persistence.base import Persistence

from .config import WarehouseManagementConfig
from .network import reconcile_network
from .network import seed as seed_network
from .network_chart import (
    COUNT_TYPE,
    MOVEMENT_TYPE,
    PICK_TYPE,
    POSITION_TYPE,
    REPLENISHMENT_TYPE,
    SITE_TYPE,
    TRANSFER_TYPE,
    register_network_types,
)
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
    context, engine = build_runtime(
        persistence, owner_id=owner_id,
        now=now,
        tick=tick,
        step=config.tick_step,
        random_seed=config.random_seed,
    )
    if config.network is not None:
        register_network_types(engine.registry, counts=config.network.count_calendars is not None)
    return context, engine


def _seed(persistence: Persistence, config: WarehouseManagementConfig, owner_id: str):
    if config.network is not None:
        # The network replaces the configured transfer (#1027).
        return seed_network(persistence, config, owner_id=owner_id)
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
    if config.network is not None:
        reconcile_network(persistence, engine, config)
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


def _column(entity_type, name, kind, meaning, value_kind=None, *, nullable=False, emit="always"):
    return AttributeColumn(entity_type, name, kind, nullable=nullable, meaning=meaning, value_kind=value_kind,
                           emit=emit)


# The opt-in network's facts (#1027): a daily snapshot is the opening units plus the
# movements up to the end of the day; a recorded count (#1062) names its adjustment.
# Present only in runs that set ``network``.
NETWORK_COLUMNS = (
    _column(SITE_TYPE, "substitute", "string", "warehouse that serves what this one cannot pick",
            "identifier", nullable=True),
    _column(POSITION_TYPE, "opening_on_hand", "integer", "on-hand units at the start of the run", "quantity"),
    _column(POSITION_TYPE, "on_order", "integer", "units ordered from the supplier and not yet received",
            "quantity"),
    _column(POSITION_TYPE, "replenish_from", "string", "warehouse that replenishes this position by transfer",
            "identifier", nullable=True),
    _column(MOVEMENT_TYPE, "moved_at", "timestamp", "logical instant of the stock movement", "timestamp"),
    _column(MOVEMENT_TYPE, "sequence", "integer", "order of the movement in the job's stock ledger", "ordinal"),
    _column(MOVEMENT_TYPE, "quantity", "integer", "signed change of on-hand units", "quantity"),
    _column(MOVEMENT_TYPE, "cause_type", "string", "entity type of the movement's cause", "category",
            nullable=True),
    _column(MOVEMENT_TYPE, "cause_id", "string", "entity id of the movement's cause", "identifier",
            nullable=True),
    _column(REPLENISHMENT_TYPE, "ordered_at", "timestamp", "when the units were ordered", "timestamp"),
    # Null while P2P has not received a purchased order (``purchasing``, #1028).
    _column(REPLENISHMENT_TYPE, "due_at", "timestamp", "when the units are received", "timestamp",
            nullable=True),
    _column(REPLENISHMENT_TYPE, "received_at", "timestamp", "when the receipt was booked", "timestamp",
            nullable=True),
    # Written only by a P2P decline (``purchasing``, #1028): columns of every cut of a run
    # with P2P purchasing (``_configured_columns``, #1067), null until a decline; a network
    # without purchasing exports as before (#1041).
    _column(REPLENISHMENT_TYPE, "cancelled_at", "timestamp", "when P2P's decline cancelled the order (#1028)",
            "timestamp", nullable=True, emit="when_observed"),
    _column(REPLENISHMENT_TYPE, "retry_at", "timestamp", "when a cancelled order's position may reorder: the "
            "next contract start; null when none starts later or not cancelled", "timestamp", nullable=True,
            emit="when_observed"),
    _column(TRANSFER_TYPE, "departed_at", "timestamp", "when the units left the source warehouse", "timestamp"),
    _column(TRANSFER_TYPE, "due_at", "timestamp", "when the units arrive", "timestamp"),
    _column(TRANSFER_TYPE, "arrived_at", "timestamp", "when the arrival was booked", "timestamp", nullable=True),
    _column(PICK_TYPE, "shipped_at", "timestamp", "when the fulfillment shipment left", "timestamp"),
    _column(PICK_TYPE, "substitute_warehouse", "string", "substitute of the origin warehouse", "identifier",
            nullable=True),
    # Recorded counts (#1062), only when the network sets ``count_calendars``.
    _column(COUNT_TYPE, "counted_at", "timestamp", "logical instant of the cycle count", "timestamp"),
    _column(COUNT_TYPE, "book_units", "integer", "on-hand units of the ledger before the count", "quantity"),
    _column(COUNT_TYPE, "counted_units", "integer", "on-hand units the count found", "quantity"),
    _column(COUNT_TYPE, "adjustment_movement_id", "string", "adjustment movement of the count's difference; "
            "null when it found none", "identifier", nullable=True),
    _column(COUNT_TYPE, "through_sequence", "integer", "last ledger movement the counted units include",
            "ordinal"),
)



def _configured_columns(config: WarehouseManagementConfig, _workload: bool) -> tuple[tuple[str, str], ...]:
    """With P2P purchasing a run exports the decline columns at every cut (#1067)."""
    if config.network is None or config.network.purchasing is None:
        return ()
    return ((REPLENISHMENT_TYPE, "cancelled_at"), (REPLENISHMENT_TYPE, "retry_at"))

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
        *NETWORK_COLUMNS,
    ),
    configured_columns=_configured_columns,
)
