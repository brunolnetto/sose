from datetime import datetime

from sose.core.entity_reads import entity_reads_of
from sose.domain.config import DomainDefinition
from sose.persistence.base import Persistence

from .config import WarehouseFulfillmentConfig
from .intake_chart import register_intake_types
from .simulation import (
    REGISTERED_ENTITY_TYPES,
    allocate_order,
    build_runtime,
    reconcile_fulfillment_services,
    seed_reference,
)
from .storefront_intake import reconcile_intake
from .workload import workload_support


def _build(
    persistence: Persistence,
    config: WarehouseFulfillmentConfig,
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
    if config.storefront_intake is not None:
        register_intake_types(engine.registry)
    return context, engine


def _seed(persistence: Persistence, config: WarehouseFulfillmentConfig, owner_id: str):
    if config.storefront_intake is not None:
        # Orders come from the storefront (#1025): no configured order, no lots.
        return None
    return seed_reference(
        persistence, owner_id=owner_id,
        now=config.start_at,
        requested_quantity=config.requested_quantity,
        primary_on_hand=config.primary_on_hand,
        substitute_on_hand=config.substitute_on_hand,
        allow_substitute=config.allow_substitute,
        picker_capacity=config.picker_capacity,
        packing_station_capacity=config.packing_station_capacity,
        shipping_dock_capacity=config.shipping_dock_capacity,
    )


def _order_or_error(persistence, entities):
    persistence = entity_reads_of(persistence)
    order = persistence.entity(
        "warehouse_fulfillment_order",
        entities.order_id,
    )
    if order is None:
        raise RuntimeError("configured fulfillment order was not persisted")
    return order


def _reload_order(persistence, entities):
    persistence = entity_reads_of(persistence)
    return persistence.entity(
        "warehouse_fulfillment_order",
        entities.order_id,
    )


def _reconcile_requested(persistence, engine, *, entities, order):
    if order.state != "requested":
        return order
    if not allocate_order(persistence, engine, entities=entities):
        return None
    return _reload_order(persistence, entities)


def _reconcile_tick(persistence, engine, backend, config, entities):
    if not config.auto_progress_fulfillment:
        return
    if config.storefront_intake is not None:
        reconcile_intake(persistence, engine, config)
        return
    order = _order_or_error(persistence, entities)
    if order.state == "shipped":
        return

    order = _reconcile_requested(
        persistence,
        engine,
        entities=entities,
        order=order,
    )
    if order is None:
        return

    reconcile_fulfillment_services(
        persistence,
        engine,
        backend,
        entities=entities,
        pick_duration=config.pick_duration,
        pack_duration=config.pack_duration,
        ship_duration=config.ship_duration,
    )


definition = DomainDefinition(
    name="warehouse_fulfillment",
    description="Warehouse and fulfillment reference domain.",
    config_model=WarehouseFulfillmentConfig,
    build_runtime=_build,
    registered_entity_types=REGISTERED_ENTITY_TYPES,
    seed=_seed,
    reconcile_tick=_reconcile_tick,
    runtime_mutable_fields=frozenset(
        [
            "tick_step",
            "random_seed",
            "auto_progress_fulfillment",
        ]
    ),
    workload=workload_support,
)
