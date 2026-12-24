"""Persist a Fleet population as SOSE entities and read it back per tenant (#771, #763).

Each ``FleetRecord`` becomes one typed Fleet entity (``entities.py``) whose ``id`` is
the record's Fleet identity, created at the dataset's ``start_at`` (logical time) and
saved through the persistence unit of work, as every domain saves its entities.
Every entity carries its ``tenant_id``; every reference it holds is checked to
point to an entity of the same tenant (FLEET-R1).

The entity types are ``fleet_tenant``, ``fleet_fleet``, ``fleet_vehicle`` and
``fleet_driver``. Tenants, fleets and drivers have no lifecycle in v1 and are saved
with an empty state; a vehicle is saved in the initial state of its lifecycle (#765),
``available``. Later states are reached only through ``Engine`` transitions.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import Any

from sose.core.entity_reads import entity_reads_of
from sose.domain.entity import Entity

from .config import PROFILES, FleetDatasetConfig, load_fleet_config
from .entities import (
    ENTITY_CLASSES,
    ENTITY_TYPES,
    FleetEntity,
    as_fleet_entity,
    initial_state,
    validate_entity,
)
from .population import FleetPopulation, FleetPopulationError, FleetRecord, generate_population

__all__ = [
    "ENTITY_TYPES", "REFERENCES", "build_entities", "build_entity", "check_entities",
    "check_tenant_isolation", "fixture_population", "persist_population", "tenant_entities",
    "tenant_entity",
]

# Attributes that reference another Fleet entity, by the type they must point to.
REFERENCES = {"fleet_id": "fleet_fleet", "home_fleet_id": "fleet_fleet"}


def build_entity(record: FleetRecord, at: datetime) -> FleetEntity:
    """The typed entity of one population record, created at logical time ``at``."""
    return ENTITY_CLASSES[record.entity_type](
        id=record.entity_id,
        state=initial_state(record.entity_type),
        attributes={"tenant_id": record.tenant_id, "ordinal": record.ordinal,
                    **dict(record.attributes)},
        created_at=at,
        updated_at=at,
    )


def build_entities(population: FleetPopulation, at: datetime) -> tuple[FleetEntity, ...]:
    return tuple(build_entity(record, at) for record in population.records())


def fixture_population(seed: int = 0, profile: str = "test", **population: float
                       ) -> tuple[FleetDatasetConfig, FleetPopulation]:
    """A small, fully seeded population for tests and examples.

    ``population`` overrides fields of the profile's population (for example
    ``tenants=2``). Nothing depends on process-global random state.
    """
    data: dict[str, object] = {"seed": seed, "profile": profile}
    if population and profile in PROFILES:
        data["population"] = {**PROFILES[profile].population.model_dump(), **population}
    config = load_fleet_config(data)
    return config, generate_population(config)


def persist_population(persistence: Any, population: FleetPopulation, at: datetime) -> int:
    """Save every entity of ``population`` in one transaction; return how many.

    Every entity is validated first (``check_entities``). Saving is idempotent: the
    same population saves the same entities again.
    """
    entities = build_entities(population, at)
    check_entities(entities, population.fleet_dataset_id)
    with persistence.transaction() as uow:
        for entity in entities:
            uow.save_entity(entity)
    return len(entities)


def tenant_entities(persistence: Any, tenant: str, entity_type: str | None = None) -> tuple[
    FleetEntity, ...
]:
    """The Fleet entities of one tenant: the owner-qualified read of the population."""
    persistence = entity_reads_of(persistence)
    types = ENTITY_TYPES if entity_type is None else (entity_type,)
    return tuple(
        sorted(
            (as_fleet_entity(entity) for entity in persistence.entities()
             if entity.entity_type in types and entity.attributes.get("tenant_id") == tenant),
            key=lambda entity: (ENTITY_TYPES.index(entity.entity_type), entity.ordinal),
        )
    )


def tenant_entity(persistence: Any, tenant: str, entity_type: str, entity_id: str
                  ) -> FleetEntity | None:
    """One entity of ``tenant``; ``None`` when it does not exist or another tenant owns it."""
    persistence = entity_reads_of(persistence)
    entity = persistence.entity(entity_type, entity_id)
    if entity is None or entity.attributes.get("tenant_id") != tenant:
        return None
    return as_fleet_entity(entity)


def check_entities(entities: Sequence[Entity], dataset: str | None = None) -> None:
    """Validate each entity (``validate_entity``), then the tenant isolation rules."""
    for entity in entities:
        validate_entity(entity, dataset)
    check_tenant_isolation(entities)


def check_tenant_isolation(entities: Sequence[Entity]) -> None:
    """FLEET-R1: unique identities, and no reference crosses a tenant."""
    owners: dict[tuple[str, str], str] = {}
    for entity in entities:
        key = (entity.entity_type, entity.id)
        if key in owners:
            raise FleetPopulationError(f"duplicate {entity.entity_type} {entity.id}")
        owners[key] = entity.attributes["tenant_id"]
    for entity in entities:
        _check_references(entity, owners)


def _check_references(entity: Entity, owners: dict[tuple[str, str], str]) -> None:
    tenant = entity.attributes["tenant_id"]
    if entity.entity_type == "fleet_tenant" and entity.id != tenant:
        raise FleetPopulationError(f"tenant {entity.id} is not its own tenant_id")
    for name, target_type in _references(entity.attributes):
        owner = owners.get((target_type, entity.attributes[name]))
        if owner is None:
            raise FleetPopulationError(f"{entity.entity_type} {entity.id}: {name} is unknown")
        if owner != tenant:
            raise FleetPopulationError(
                f"{entity.entity_type} {entity.id}: {name} belongs to tenant {owner}, "
                f"not {tenant}"
            )
    if ("fleet_tenant", tenant) not in owners:
        raise FleetPopulationError(f"{entity.entity_type} {entity.id}: tenant is unknown")


def _references(attributes: dict[str, object]) -> Iterable[tuple[str, str]]:
    return ((name, target) for name, target in REFERENCES.items() if name in attributes)
