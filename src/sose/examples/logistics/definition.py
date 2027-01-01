from datetime import datetime

from sose.core.entity_reads import entity_reads_of
from sose.domain.config import DomainDefinition
from sose.persistence.base import Persistence

from .config import LogisticsConfig
from .fulfillment_intake import reconcile_intake
from .intake_chart import INTAKE_EXPORT_ATTRIBUTES, configured_columns, register_intake_types
from .simulation import (
    build_runtime,
    reconcile_delivery_dispatch,
    reconcile_delivery_success,
    reconcile_origin_hub,
    reconcile_pickup,
    reconcile_transfer,
    seed_reference,
)


def _build(persistence: Persistence, config: LogisticsConfig, now: datetime, tick: int, owner_id: str):
    context, engine = build_runtime(persistence, owner_id=owner_id, now=now, tick=tick,
                                    step=config.tick_step, random_seed=config.random_seed)
    if config.fulfillment_intake is not None:
        register_intake_types(engine.registry)
    return context, engine

def _seed(persistence: Persistence, config: LogisticsConfig, owner_id: str):
    if config.fulfillment_intake is not None:
        # Deliveries come from Warehouse Fulfillment (#1026): no reference shipment.
        return None
    return seed_reference(
        persistence, owner_id=owner_id,
        now=config.start_at,
        service_level=config.service_level,
        route=config.route,
        resource_capacity=config.resource_capacity,
        hub_queue_capacity=config.hub_queue_capacity,
        pickup_delay=config.pickup_delay,
    )

def _shipment_or_error(persistence, entities):
    persistence = entity_reads_of(persistence)
    shipment = persistence.entity("shipment", entities.shipment_id)
    if shipment is None:
        raise RuntimeError("configured shipment was not persisted")
    return shipment


def _reconcile_pickup_stage(persistence, engine, backend, *, entities, shipment):
    persistence = entity_reads_of(persistence)
    if shipment.state not in {"pickup_scheduled", "delayed_pickup"}:
        return shipment
    reconcile_pickup(
        persistence,
        engine,
        backend,
        entities=entities,
    )
    return persistence.entity("shipment", entities.shipment_id)


def _reconcile_origin_stage(persistence, engine, backend, *, entities, shipment):
    persistence = entity_reads_of(persistence)
    if shipment is None or shipment.state != "picked_up":
        return shipment
    reconcile_origin_hub(
        persistence,
        engine,
        backend,
        entities=entities,
    )
    return persistence.entity("shipment", entities.shipment_id)


def _reconcile_transfer_stage(persistence, engine, backend, *, entities, shipment):
    persistence = entity_reads_of(persistence)
    if shipment is None or shipment.state not in {"at_origin_hub", "in_transfer"}:
        return shipment
    reconcile_transfer(
        persistence,
        engine,
        backend,
        entities=entities,
    )
    return persistence.entity("shipment", entities.shipment_id)


def _reconcile_dispatch_stage(persistence, engine, backend, *, entities, shipment):
    persistence = entity_reads_of(persistence)
    if shipment is None or shipment.state != "at_destination_hub":
        return shipment
    reconcile_delivery_dispatch(
        persistence,
        engine,
        backend,
        entities=entities,
        ordinal=1,
    )
    return persistence.entity("shipment", entities.shipment_id)


def _reconcile_delivery_stage(persistence, engine, backend, *, entities, shipment):
    if shipment is None or shipment.state != "out_for_delivery":
        return
    reconcile_delivery_success(
        persistence,
        engine,
        backend,
        entities=entities,
        ordinal=1,
    )


def _reconcile_tick(persistence, engine, backend, config, entities):
    if not config.auto_progress_shipment:
        return
    if config.fulfillment_intake is not None:
        reconcile_intake(persistence, engine, config)
        return
    shipment = _shipment_or_error(persistence, entities)
    shipment = _reconcile_pickup_stage(
        persistence,
        engine,
        backend,
        entities=entities,
        shipment=shipment,
    )
    shipment = _reconcile_origin_stage(
        persistence,
        engine,
        backend,
        entities=entities,
        shipment=shipment,
    )
    shipment = _reconcile_transfer_stage(
        persistence,
        engine,
        backend,
        entities=entities,
        shipment=shipment,
    )
    shipment = _reconcile_dispatch_stage(
        persistence,
        engine,
        backend,
        entities=entities,
        shipment=shipment,
    )
    _reconcile_delivery_stage(
        persistence,
        engine,
        backend,
        entities=entities,
        shipment=shipment,
    )


definition = DomainDefinition(
    name="logistics",
    description="Logistics and transport reference domain.",
    config_model=LogisticsConfig,
    build_runtime=_build,
    seed=_seed,
    reconcile_tick=_reconcile_tick,
    runtime_mutable_fields=frozenset(["tick_step","random_seed","auto_progress_shipment"]),
    # Types of the population mode's records only (#1026): canonical runs have none.
    export_attributes=INTAKE_EXPORT_ATTRIBUTES,
    configured_columns=configured_columns,
)
