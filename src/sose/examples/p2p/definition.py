from datetime import datetime

from sose.core.entity_reads import entity_reads_of
from sose.domain.config import DomainDefinition
from sose.export.attributes import AttributeColumn
from sose.persistence.base import Persistence

from .config import P2PConfig
from .population import reconcile_population
from .population import seed as seed_population
from .population_chart import CONTRACT_TYPE, PURCHASE_TYPE, register_population_types
from .requisition import REQUISITION_TYPE, reconcile_requisitions, register_requisition_type
from .simulation import (
    build_runtime,
    reconcile_consumption,
    reconcile_receiving_resources,
    reconcile_stocking,
    seed_happy_path,
)


def _build(
    persistence: Persistence,
    config: P2PConfig,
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
    if config.population is not None:
        register_population_types(engine.registry)
    if config.material_intake is not None:
        register_requisition_type(engine.registry)
    return context, engine


def _seed(persistence: Persistence, config: P2PConfig, owner_id: str):
    if config.population is not None:
        # The supplier population replaces the canonical happy path (#1028).
        return seed_population(persistence, config, owner_id=owner_id)
    return seed_happy_path(
        persistence, owner_id=owner_id,
        now=config.start_at,
        quantity=config.quantity,
    )


def _reconcile_tick(persistence, engine, backend, config, entities) -> None:
    persistence = entity_reads_of(persistence)
    if config.population is not None:
        reconcile_population(persistence, engine, config)
        if config.material_intake is not None:
            reconcile_requisitions(persistence, engine, config)
        return
    _reconcile_happy_path(persistence, engine, backend, config, entities)


def _reconcile_happy_path(persistence, engine, backend, config, entities) -> None:
    purchase_order = persistence.entity(
        "purchase_order",
        entities.purchase_order_id,
    )
    receipt = persistence.entity("receipt", entities.receipt_id)
    demand = persistence.entity(
        "material_demand",
        entities.material_demand_id,
    )
    if purchase_order is None or receipt is None or demand is None:
        raise RuntimeError("P2P reference entities were not persisted")

    # Supplier lead time is represented by the durable purchase-order schedule.
    if purchase_order.state not in {"received", "closed"}:
        return

    if receipt.state in {"pending", "receiving", "partial"}:
        reconcile_receiving_resources(
            persistence,
            engine,
            backend,
            entities=entities,
            outcome=config.receipt_outcome,
        )
        return

    if receipt.state == "inspected":
        reconcile_stocking(
            persistence,
            engine,
            backend,
            entities=entities,
            quantity=config.quantity,
        )
        return

    if (
        receipt.state == "stocked"
        and config.auto_consume_inventory
        and demand.state != "consumed"
    ):
        reconcile_consumption(
            persistence,
            engine,
            backend,
            entities=entities,
            quantity=config.quantity,
        )


def _column(entity_type, name, kind, meaning, value_kind=None, *, nullable=False):
    return AttributeColumn(entity_type, name, kind, nullable=nullable, meaning=meaning, value_kind=value_kind)


# The opt-in supplier population's facts (#1028); present only in runs that set
# ``population``. Missing values are null, never 0.
POPULATION_COLUMNS = (
    _column(CONTRACT_TYPE, "unit_price_minor", "integer", "contracted unit price in minor units of currency",
            "quantity"),
    _column(CONTRACT_TYPE, "currency", "string", "ISO 4217 currency of the contracted price", "category"),
    _column(CONTRACT_TYPE, "valid_from", "timestamp", "start of the contract; null when before the records",
            "timestamp", nullable=True),
    _column(CONTRACT_TYPE, "valid_to", "timestamp", "end of the contract, excluded; null while open",
            "timestamp", nullable=True),
    _column(PURCHASE_TYPE, "replenishment_id", "string", "warehouse reorder the purchase order buys",
            "identifier"),
    _column(PURCHASE_TYPE, "reordered_at", "timestamp", "when the warehouse reordered", "timestamp"),
    _column(PURCHASE_TYPE, "ordered_at", "timestamp", "when the purchase order was placed", "timestamp"),
    _column(PURCHASE_TYPE, "supplier", "string", "contracted supplier; null when unsourced", "identifier",
            nullable=True),
    _column(PURCHASE_TYPE, "supplier_id", "string", "entity id of the supplier; null when unsourced",
            "identifier", nullable=True),
    _column(PURCHASE_TYPE, "contract_id", "string", "entity id of the contract; null when unsourced",
            "identifier", nullable=True),
    _column(PURCHASE_TYPE, "unit_price_minor", "integer", "unit price in minor units; null when unsourced",
            "quantity", nullable=True),
    _column(PURCHASE_TYPE, "currency", "string", "ISO 4217 currency; null when unsourced", "category",
            nullable=True),
    _column(PURCHASE_TYPE, "amount_minor", "integer", "unit price times quantity, in minor units; null when "
            "unsourced", "quantity", nullable=True),
    _column(PURCHASE_TYPE, "due_at", "timestamp", "when the units are received; null when unsourced",
            "timestamp", nullable=True),
    _column(PURCHASE_TYPE, "retry_at", "timestamp", "when unsourced, the next contract start for the SKU; "
            "null when none starts later or when placed", "timestamp", nullable=True),
)


# The opt-in material requisitions' facts (#1077); present only in runs that set
# ``material_intake``. Missing values are null, never 0.
REQUISITION_COLUMNS = (
    _column(REQUISITION_TYPE, "requester_domain", "string", "domain that requested the material", "category"),
    _column(REQUISITION_TYPE, "requester_owner", "string", "job that requested the material", "identifier"),
    _column(REQUISITION_TYPE, "demand_id", "string", "entity id of the requester's demand", "identifier"),
    _column(REQUISITION_TYPE, "demand_type", "string", "entity type of the requester's demand", "category"),
    _column(REQUISITION_TYPE, "message_id", "string", "boundary message of the demand", "identifier"),
    _column(REQUISITION_TYPE, "site", "string", "where the material is needed; null without sites", "category",
            nullable=True),
    _column(REQUISITION_TYPE, "material", "string", "requester's material code", "category"),
    _column(REQUISITION_TYPE, "sku", "string", "SKU bought for the material", "category"),
    _column(REQUISITION_TYPE, "quantity", "integer", "whole units requested", "quantity"),
    _column(REQUISITION_TYPE, "requested_at", "timestamp", "when the requester asked", "timestamp"),
    _column(REQUISITION_TYPE, "ordered_at", "timestamp", "when the requisition was placed", "timestamp"),
    *(_column(REQUISITION_TYPE, c.name, c.type, c.meaning, c.value_kind, nullable=True)
      for c in POPULATION_COLUMNS if c.entity_type == PURCHASE_TYPE and c.nullable),
)


definition = DomainDefinition(
    name="p2p",
    description="Procure-to-Pay reference domain.",
    config_model=P2PConfig,
    build_runtime=_build,
    seed=_seed,
    reconcile_tick=_reconcile_tick,
    runtime_mutable_fields=frozenset(["tick_step","random_seed","auto_consume_inventory","receipt_outcome"]),
    export_attributes=(*POPULATION_COLUMNS, *REQUISITION_COLUMNS),
)
