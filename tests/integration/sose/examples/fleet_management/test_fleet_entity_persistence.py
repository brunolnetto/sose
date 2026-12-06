"""Fleet entities persist and read back per tenant on every OLTP adapter (#763).

Runs on memory, SQLite incremental and (with ``SOSE_TEST_POSTGRES_DSN``) PostgreSQL.
Adapters other than memory return plain ``Entity`` objects; the Fleet reads convert
them to the typed classes.
"""

from __future__ import annotations

import os
from uuid import uuid4

import pytest

from sose.examples.fleet_management.entities import ENTITY_CLASSES, validate_entity
from sose.examples.fleet_management.factories import (
    build_entities,
    fixture_population,
    persist_population,
    tenant_entities,
    tenant_entity,
)

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")


def _memory(tmp_path):
    from sose.persistence.memory import MemoryPersistence

    return MemoryPersistence()


def _sqlite(tmp_path):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    return SQLiteIncrementalPersistence(tmp_path / "fleet.sqlite")


def _postgres(tmp_path):
    from sose.persistence.postgres import PostgresPersistence

    return PostgresPersistence(DSN, namespace=f"fleet_{uuid4().hex[:12]}")


@pytest.fixture(params=[
    pytest.param(_memory, id="memory"),
    pytest.param(_sqlite, id="sqlite"),
    pytest.param(_postgres, id="postgres",
                 marks=pytest.mark.skipif(not DSN, reason="SOSE_TEST_POSTGRES_DSN required")),
])
def store(request, tmp_path):
    persistence = request.param(tmp_path)
    try:
        yield persistence
    finally:
        close = getattr(persistence, "close", None)
        if close is not None:
            close()


def test_population_round_trips_typed_and_tenant_isolated(store) -> None:
    config, population = fixture_population(13, tenants=2, vehicles_per_fleet=3)
    expected = {e.id: e for e in build_entities(population, config.start_at)}
    assert persist_population(store, population, config.start_at) == len(expected)
    assert persist_population(store, population, config.start_at) == len(expected)
    assert len(store.entities()) == len(expected)
    first, second = (tenant.tenant.entity_id for tenant in population.tenants)
    for tenant in population.tenants:
        read = tenant_entities(store, tenant.tenant.entity_id)
        assert [e.id for e in read] == [r.entity_id for r in tenant.records()]
        for entity in read:
            assert type(entity) is ENTITY_CLASSES[entity.entity_type]
            assert validate_entity(entity, population.fleet_dataset_id) is entity
            original = expected[entity.id]
            assert (entity.attributes, entity.state, entity.created_at) == (
                original.attributes, original.state, original.created_at
            )
    vehicle = population.tenants[0].vehicles[0].entity_id
    assert tenant_entity(store, first, "fleet_vehicle", vehicle).id == vehicle
    assert tenant_entity(store, second, "fleet_vehicle", vehicle) is None
