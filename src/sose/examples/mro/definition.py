from __future__ import annotations

from datetime import datetime

from sose.domain.config import DomainDefinition
from sose.export.attributes import AttributeColumn
from sose.persistence.base import Persistence
from sose.workload.support import case_export_columns

from .config import MROConfig
from .maintenance_intake import ORDER_TYPE, reconcile_maintenance, register_maintenance_type
from .simulation import (
    MROEntities,
    build_runtime,
    reconcile_scenario_emergency,
    reconcile_start,
    seed_reference,
    seed_spare_parts,
)
from .workload import workload_support


def _build(
    persistence: Persistence,
    config: MROConfig,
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
    if config.maintenance_intake is not None:
        register_maintenance_type(engine.registry)
    return context, engine


def _seed(persistence: Persistence, config: MROConfig, owner_id: str):
    if config.maintenance_intake is not None:
        # The maintenance intake replaces the reference work order (#1077).
        return None
    return seed_reference(
        persistence, owner_id=owner_id,
        quantity=config.quantity,
        now=config.start_at,
        technician_capacity=config.technician_capacity,
        maintenance_bay_capacity=config.maintenance_bay_capacity,
        spare_part_store_capacity=config.spare_part_store_capacity,
        release_delay=config.release_delay,
    )


def _reconcile_tick(
    persistence: Persistence,
    engine,
    backend,
    config: MROConfig,
    entities: MROEntities,
) -> None:
    if config.maintenance_intake is not None:
        reconcile_maintenance(persistence, engine, config)
        return
    if config.auto_seed_spare_parts:
        seed_spare_parts(engine, backend, quantity=config.quantity)
    reconcile_start(
        persistence,
        engine,
        backend,
        entities=entities,
        quantity=config.quantity,
    )
    reconcile_scenario_emergency(
        persistence,
        engine,
        backend,
        entities=entities,
    )


def _column(name, kind, meaning, value_kind, *, nullable=False):
    return AttributeColumn(ORDER_TYPE, name, kind, nullable=nullable, meaning=meaning, value_kind=value_kind)


# The opt-in maintenance intake's facts (#1077); present only in runs that set
# ``maintenance_intake``.
MAINTENANCE_COLUMNS = (
    _column("requester_domain", "string", "asset owner's domain that requested the maintenance", "category"),
    _column("requester_owner", "string", "asset owner's job that requested the maintenance", "identifier"),
    _column("request_id", "string", "asset owner's entity id of the request", "identifier"),
    _column("request_type", "string", "asset owner's entity type of the request", "category"),
    _column("message_id", "string", "boundary message of the request", "identifier"),
    _column("asset_id", "string", "asset owner's entity id of the asset", "identifier"),
    _column("asset_type", "string", "asset owner's entity type of the asset", "category"),
    _column("kind", "string", "failure or scheduled", "category"),
    _column("reason", "string", "asset owner's reason code", "category"),
    _column("requested_at", "timestamp", "when the asset owner requested the maintenance", "timestamp"),
    _column("opened_at", "timestamp", "when the work order was opened", "timestamp"),
    _column("due_at", "timestamp", "when the work order completes", "timestamp"),
)


definition = DomainDefinition(
    name="mro",
    description="Maintenance, repair and operations reference domain.",
    config_model=MROConfig,
    build_runtime=_build,
    seed=_seed,
    reconcile_tick=_reconcile_tick,
    runtime_mutable_fields=frozenset(
        {"tick_step", "random_seed", "auto_seed_spare_parts"}
    ),
    workload=workload_support,
    export_attributes=(*case_export_columns(workload_support.case_entity_type.name), *MAINTENANCE_COLUMNS),
)
