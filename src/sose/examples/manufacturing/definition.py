from datetime import datetime

from sose.core.entity_reads import entity_reads_of
from sose.domain.config import DomainDefinition
from sose.export.attributes import AttributeColumn
from sose.persistence.base import Persistence

from .config import ManufacturingConfig
from .material_intake import material_received, reconcile_material_outcomes
from .simulation import (
    build_runtime,
    reconcile_material_availability,
    reconcile_material_issue,
    reconcile_quality_hold,
    reconcile_quality_pass,
    reconcile_setup_resources,
    reconcile_wip_output,
    release_setup_resources,
    seed_happy_path,
    seed_material,
)
from .workload import workload_support


def _build(
    persistence: Persistence,
    config: ManufacturingConfig,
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


def _seed(persistence: Persistence, config: ManufacturingConfig, owner_id: str):
    return seed_happy_path(
        persistence, owner_id=owner_id,
        now=config.start_at,
        quantity=config.quantity,
    )

def _order_or_error(persistence, entities):
    persistence = entity_reads_of(persistence)
    order = persistence.entity(
        "production_order",
        entities.production_order_id,
    )
    if order is None:
        raise RuntimeError("production order was not persisted")
    return order


def _refresh_order(persistence, entities):
    persistence = entity_reads_of(persistence)
    return persistence.entity(
        "production_order",
        entities.production_order_id,
    )


def _reconcile_released_order(
    persistence,
    engine,
    backend,
    *,
    entities,
    order,
):
    if order.state != "released":
        return False
    reconcile_material_availability(
        persistence,
        engine,
        entities=entities,
    )
    order = _refresh_order(persistence, entities)
    if order is not None and order.state == "released":
        reconcile_setup_resources(
            persistence,
            engine,
            backend,
            entities=entities,
        )
    return True


def _reconcile_inspection_state(
    persistence,
    engine,
    backend,
    config,
    *,
    entities,
) -> None:
    if config.quality_outcome == "pass":
        reconcile_quality_pass(
            persistence,
            engine,
            backend,
            entities=entities,
            quantity=config.quantity,
        )
        return
    reconcile_quality_hold(
        persistence,
        engine,
        entities=entities,
    )


def _stocks_material(persistence, engine, config, entities, order) -> bool:
    """Whether the plant has raw material to stock now: its own, or a purchase it received (#1077)."""
    if config.purchasing is None:
        return config.auto_seed_material
    reconcile_material_outcomes(persistence, engine, config)
    return material_received(_order_or_error(persistence, entities))


def _reconcile_tick(persistence, engine, backend, config, entities) -> None:
    order = _order_or_error(persistence, entities)

    if _stocks_material(persistence, engine, config, entities, order) and order.state in {
        "planned",
        "released",
        "waiting_material",
    }:
        seed_material(engine, backend, quantity=config.quantity)
    order = _order_or_error(persistence, entities)

    if order.state == "waiting_material":
        reconcile_material_availability(
            persistence,
            engine,
            entities=entities,
        )
        return

    if _reconcile_released_order(
        persistence,
        engine,
        backend,
        entities=entities,
        order=order,
    ):
        return

    if order.state == "setup":
        reconcile_material_issue(
            persistence,
            engine,
            backend,
            entities=entities,
            quantity=config.quantity,
        )
        return

    if order.state == "producing":
        reconcile_wip_output(
            persistence,
            engine,
            backend,
            entities=entities,
            quantity=config.quantity,
        )
        return

    if order.state == "inspection":
        _reconcile_inspection_state(
            persistence,
            engine,
            backend,
            config,
            entities=entities,
        )
        return

    if order.state == "completed":
        release_setup_resources(
            persistence,
            engine,
            backend,
            entities=entities,
        )
        return



def _purchase_column(name, kind, meaning, value_kind):
    return AttributeColumn("production_order", name, kind, nullable=True, meaning=meaning, value_kind=value_kind,
                           emit="when_observed")


# The opt-in purchasing facts (#1077); emitted only when an order carries them, so
# the canonical production_order dataset keeps its columns.
PURCHASING_COLUMNS = (
    _purchase_column("material_requisition_id", "string", "P2P requisition whose outcome the order consumed",
                     "identifier"),
    _purchase_column("material_outcome", "string", "received or declined", "category"),
    _purchase_column("material_settled_at", "timestamp", "when the order consumed the outcome", "timestamp"),
    _purchase_column("material_retry_at", "timestamp", "when declined, the next contract start; null otherwise",
                     "timestamp"),
)


definition = DomainDefinition(
    name="manufacturing",
    description="Manufacturing production-flow reference domain.",
    config_model=ManufacturingConfig,
    build_runtime=_build,
    seed=_seed,
    reconcile_tick=_reconcile_tick,
    runtime_mutable_fields=frozenset(["tick_step","random_seed","auto_seed_material","quality_outcome"]),
    workload=workload_support,
    export_attributes=PURCHASING_COLUMNS,
)
