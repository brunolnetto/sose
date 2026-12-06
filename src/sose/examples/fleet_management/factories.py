"""Persist a Fleet population as SOSE entities and read it back per tenant (#771).

Each ``FleetRecord`` becomes one ``sose.domain.entity.Entity`` whose ``id`` is the
record's Fleet identity, created at the dataset's ``start_at`` (logical time) and
saved through the persistence unit of work, as every domain saves its entities.
Every entity carries its ``tenant_id``; every reference it holds is checked to
point to an entity of the same tenant (FLEET-R1).

The entity types are ``fleet_tenant``, ``fleet_fleet``, ``fleet_vehicle`` and
``fleet_driver``. Tenants, fleets and drivers have no lifecycle in v1, and the
vehicle lifecycle belongs to #765, so every entity is saved with an empty state.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import Any

from sose.domain.entity import Entity

from .population import FleetPopulation, FleetPopulationError, FleetRecord

ENTITY_TYPES = ("fleet_tenant", "fleet_fleet", "fleet_vehicle", "fleet_driver")
# Attributes that reference another Fleet entity, by the type they must point to.
REFERENCES = {"fleet_id": "fleet_fleet", "home_fleet_id": "fleet_fleet"}


def build_entity(record: FleetRecord, at: datetime) -> Entity:
    """The entity of one population record, created at logical time ``at``."""
    return Entity(
        id=record.entity_id,
        entity_type=record.entity_type,
        attributes={"tenant_id": record.tenant_id, "ordinal": record.ordinal,
                    **dict(record.attributes)},
        created_at=at,
        updated_at=at,
    )


def build_entities(population: FleetPopulation, at: datetime) -> tuple[Entity, ...]:
    return tuple(build_entity(record, at) for record in population.records())


def persist_population(persistence: Any, population: FleetPopulation, at: datetime) -> int:
    """Save every entity of ``population`` in one transaction; return how many.

    Saving is idempotent: the same population saves the same entities again.
    """
    entities = build_entities(population, at)
    check_tenant_isolation(entities)
    with persistence.transaction() as uow:
        for entity in entities:
            uow.save_entity(entity)
    return len(entities)


def tenant_entities(persistence: Any, tenant: str, entity_type: str | None = None) -> tuple[
    Entity, ...
]:
    """The Fleet entities of one tenant: the owner-qualified read of the population."""
    types = ENTITY_TYPES if entity_type is None else (entity_type,)
    return tuple(
        sorted(
            (entity for entity in persistence.entities()
             if entity.entity_type in types and entity.attributes.get("tenant_id") == tenant),
            key=lambda entity: (ENTITY_TYPES.index(entity.entity_type),
                                entity.attributes["ordinal"]),
        )
    )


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
