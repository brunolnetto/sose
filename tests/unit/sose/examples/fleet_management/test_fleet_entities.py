"""Typed Fleet entities: validation, identity, relations and isolation (#763, #765)."""

from __future__ import annotations

import dataclasses
import random
from collections.abc import Callable

import pytest

from sose.core.identity import deterministic_id
from sose.domain.entity import Entity
from sose.examples.fleet_management import identity, vocabulary
from sose.examples.fleet_management.entities import (
    ENTITY_CLASSES,
    ENTITY_TYPES,
    LIFECYCLE_TYPES,
    FleetDriver,
    FleetEntityError,
    FleetFleet,
    FleetTenant,
    FleetVehicle,
    as_fleet_entity,
    build_registry,
    validate_entity,
)
from sose.examples.fleet_management.factories import (
    build_entities,
    check_entities,
    fixture_population,
    persist_population,
    tenant_entities,
    tenant_entity,
)
from sose.examples.fleet_management.population import FleetPopulationError
from sose.examples.fleet_management.statecharts import VEHICLE_STATES, VehicleChart
from sose.persistence.memory import MemoryPersistence

# The tenant of docs/examples/fleet-management/dataset-v1 (seed 7, profile test).
FIXTURE_TENANT = "3b0ca46d-6335-526b-997e-55f59dcc9a4e"


def _entities(seed: int = 7, **population: int) -> list:
    config, generated = fixture_population(seed, **population)
    return list(build_entities(generated, config.start_at))


def _first(entities: list, cls: type) -> Entity:
    return next(entity for entity in entities if isinstance(entity, cls))


# --- types and registry --------------------------------------------------------------


def test_each_entity_type_has_one_typed_class() -> None:
    assert tuple(ENTITY_CLASSES) == ENTITY_TYPES
    for name, cls in ENTITY_CLASSES.items():
        instance = cls(id="x")
        assert isinstance(instance, Entity) and instance.entity_type == name
    entities = _entities()
    assert [type(e) for e in entities] == [FleetTenant, FleetFleet, FleetVehicle, FleetVehicle,
                                          FleetDriver, FleetDriver]


def test_only_the_vehicle_has_a_registered_statechart() -> None:
    registry = build_registry()
    assert LIFECYCLE_TYPES == ("fleet_vehicle",)
    assert [name for name in ENTITY_TYPES if registry.supports(name)] == ["fleet_vehicle"]
    assert registry.get("fleet_vehicle").chart_factory is VehicleChart
    assert {(e.entity_type, e.state) for e in _entities()} == {
        ("fleet_tenant", ""), ("fleet_fleet", ""), ("fleet_vehicle", "available"),
        ("fleet_driver", ""),
    }


# --- identity ------------------------------------------------------------------------


def test_identities_recompute_from_tenant_and_ordinal() -> None:
    config, population = fixture_population(7)
    dataset = population.fleet_dataset_id
    assert dataset == identity.fleet_dataset_id(config)
    for entity in build_entities(population, config.start_at):
        assert validate_entity(entity, dataset) is entity
    tenant = population.tenants[0]
    assert tenant.tenant.entity_id == FIXTURE_TENANT == identity.tenant_id(dataset, 0)
    assert tenant.vehicles[1].entity_id == deterministic_id(
        "sose.fleet.vehicle", FIXTURE_TENANT, 1
    )


def test_identities_are_stable_across_calls_and_seeds_isolate_datasets() -> None:
    assert [e.id for e in _entities()] == [e.id for e in _entities()]
    assert {e.id for e in _entities(seed=1)}.isdisjoint(e.id for e in _entities(seed=2))


@pytest.mark.parametrize("cls", [FleetFleet, FleetVehicle, FleetDriver])
def test_an_identity_that_does_not_recompute_is_rejected(cls: type) -> None:
    entity = _first(_entities(), cls)
    entity.attributes["ordinal"] += 1
    with pytest.raises(FleetEntityError, match="does not recompute"):
        validate_entity(entity)


def test_a_tenant_identity_is_checked_against_the_dataset() -> None:
    tenant = _first(_entities(), FleetTenant)
    validate_entity(tenant)
    with pytest.raises(FleetEntityError, match="does not recompute"):
        validate_entity(tenant, dataset="another-dataset")
    tenant.attributes["tenant_id"] = "x"
    with pytest.raises(FleetEntityError, match="does not recompute"):
        validate_entity(tenant)


# --- attributes ----------------------------------------------------------------------


def test_derived_values_are_properties_not_stored_attributes() -> None:
    entities = _entities(seed=3, tenants=2, vehicles_per_fleet=8, drivers_per_fleet=3)
    stored = {name for entity in entities for name in entity.attributes}
    assert stored.isdisjoint({"label", "tank_capacity_l", "required_licence_class"})
    tenant, fleet = _first(entities, FleetTenant), _first(entities, FleetFleet)
    assert (tenant.label, fleet.label) == ("Customer 00001", "Fleet 001")
    assert tenant.currency in vocabulary.CURRENCIES
    for vehicle in (e for e in entities if isinstance(e, FleetVehicle)):
        row = vocabulary.vehicle_class(vehicle.vehicle_class)
        assert (vehicle.tank_capacity_l, vehicle.required_licence_class) == (row[3], row[2])
        assert vehicle.fuel_type in row[4]
    drivers = [e for e in entities if isinstance(e, FleetDriver)]
    assert [d.label for d in drivers[:2]] == ["Driver 000001", "Driver 000002"]
    assert {d.licence_class for d in drivers} <= set(vocabulary.LICENCE_CLASSES)


def test_a_driver_without_home_fleet_is_valid() -> None:
    entities = _entities()
    driver = _first(entities, FleetDriver)
    del driver.attributes["home_fleet_id"]
    assert validate_entity(driver).home_fleet_id is None
    check_entities(entities)


def _set(name: str, value: object) -> Callable[[dict], None]:
    return lambda attributes: attributes.__setitem__(name, value)


@pytest.mark.parametrize(
    ("cls", "mutate", "message"),
    [
        (FleetTenant, _set("label", "Customer 00001"), "unknown attributes \\['label'\\]"),
        (FleetVehicle, _set("tank_capacity_l", 80.0), "unknown attributes"),
        (FleetVehicle, lambda a: a.pop("plate"), "missing attributes \\['plate'\\]"),
        (FleetTenant, _set("currency", "JPY"), "invalid attributes \\['currency'\\]"),
        (FleetTenant, _set("size_rank", -1), "invalid attributes"),
        (FleetFleet, _set("ordinal", True), "invalid attributes \\['ordinal'\\]"),
        (FleetFleet, _set("tenant_id", ""), "invalid attributes \\['tenant_id'\\]"),
        (FleetVehicle, _set("vehicle_class", "bus"), "invalid attributes"),
        (FleetVehicle, _set("plate", "ABC-1234"), "invalid attributes \\['plate'\\]"),
        (FleetVehicle, _set("vin", "9" * 16 + "O"), "invalid attributes \\['vin'\\]"),
        (FleetVehicle, _set("initial_odometer_km", 1.5), "invalid attributes"),
        (FleetDriver, _set("licence_class", "A"), "invalid attributes"),
        (FleetDriver, _set("home_fleet_id", None), "invalid attributes"),
    ],
)
def test_bad_attributes_are_rejected(cls: type, mutate, message: str) -> None:
    entity = _first(_entities(), cls)
    mutate(entity.attributes)
    with pytest.raises(FleetEntityError, match=message):
        validate_entity(entity)


def test_a_fuel_type_the_vehicle_class_does_not_use_is_rejected() -> None:
    vehicle = _first(_entities(), FleetVehicle)
    vehicle.attributes.update(vehicle_class="heavy_truck", fuel_type="ethanol")
    with pytest.raises(FleetEntityError, match="heavy_truck uses \\['diesel'\\], not ethanol"):
        validate_entity(vehicle)


@pytest.mark.parametrize("cls", [FleetTenant, FleetFleet, FleetDriver])
def test_a_lifecycle_state_is_rejected_on_a_type_without_a_lifecycle(cls: type) -> None:
    entity = _first(_entities(), cls)
    entity.state = "available"
    with pytest.raises(FleetEntityError, match="has no lifecycle state"):
        validate_entity(entity)


@pytest.mark.parametrize("state", ["", "in_service", "Available"])
def test_a_vehicle_state_outside_the_lifecycle_is_rejected(state: str) -> None:
    vehicle = _first(_entities(), FleetVehicle)
    vehicle.state = state
    with pytest.raises(FleetEntityError, match="is not a vehicle state"):
        validate_entity(vehicle)


@pytest.mark.parametrize("state", VEHICLE_STATES)
def test_every_vehicle_state_is_accepted(state: str) -> None:
    vehicle = _first(_entities(), FleetVehicle)
    vehicle.state = state
    assert validate_entity(vehicle) is vehicle


def test_an_unknown_entity_type_is_not_a_fleet_entity() -> None:
    with pytest.raises(FleetEntityError, match="'work_order' is not a Fleet entity type"):
        as_fleet_entity(Entity(id="w", entity_type="work_order"))


def test_a_plain_entity_converts_to_its_typed_class() -> None:
    vehicle = _first(_entities(), FleetVehicle)
    plain = Entity(**{f.name: getattr(vehicle, f.name) for f in dataclasses.fields(Entity)})
    typed = as_fleet_entity(plain)
    assert type(typed) is FleetVehicle and typed == vehicle
    assert as_fleet_entity(typed) is typed


# --- relations -----------------------------------------------------------------------


def test_vehicles_and_drivers_reference_fleets_of_their_tenant() -> None:
    entities = _entities(seed=5, tenants=3, fleets_per_tenant=2)
    check_entities(entities)
    fleets = {(e.tenant_id, e.id) for e in entities if isinstance(e, FleetFleet)}
    for entity in entities:
        if isinstance(entity, FleetVehicle):
            assert (entity.tenant_id, entity.fleet_id) in fleets
        if isinstance(entity, FleetDriver):
            assert (entity.tenant_id, entity.home_fleet_id) in fleets


@pytest.mark.parametrize(("cls", "name"), [(FleetVehicle, "fleet_id"),
                                          (FleetDriver, "home_fleet_id")])
def test_a_reference_to_another_tenants_fleet_is_rejected(cls: type, name: str) -> None:
    entities = _entities(tenants=2)
    other = next(e for e in reversed(entities) if isinstance(e, FleetFleet))
    entity = _first(entities, cls)
    entity.attributes[name] = other.id
    with pytest.raises(FleetPopulationError, match=f"{name} belongs to tenant"):
        check_entities(entities)


def test_a_reference_to_a_vehicle_instead_of_a_fleet_is_rejected() -> None:
    entities = _entities()
    vehicles = [e for e in entities if isinstance(e, FleetVehicle)]
    vehicles[0].attributes["fleet_id"] = vehicles[1].id
    with pytest.raises(FleetPopulationError, match="fleet_id is unknown"):
        check_entities(entities)


def test_validation_runs_before_the_isolation_check() -> None:
    entities = _entities()
    _first(entities, FleetVehicle).attributes["vin"] = "short"
    with pytest.raises(FleetEntityError, match="vin"):
        check_entities(entities)


# --- persistence and isolation -------------------------------------------------------


def test_typed_entities_persist_and_read_back_per_tenant() -> None:
    config, population = fixture_population(11, tenants=3, vehicles_per_fleet=4)
    persistence = MemoryPersistence()
    persist_population(persistence, population, config.start_at)
    for tenant in population.tenants:
        read = tenant_entities(persistence, tenant.tenant.entity_id)
        assert [e.id for e in read] == [r.entity_id for r in tenant.records()]
        assert all(type(e) is ENTITY_CLASSES[e.entity_type] for e in read)
        vehicle = tenant.vehicles[0].entity_id
        assert tenant_entity(persistence, tenant.tenant.entity_id, "fleet_vehicle", vehicle)


def test_a_tenant_cannot_read_another_tenants_entity() -> None:
    config, population = fixture_population(11, tenants=2)
    persistence = MemoryPersistence()
    persist_population(persistence, population, config.start_at)
    first, second = population.tenants
    vehicle = first.vehicles[0].entity_id
    assert tenant_entity(persistence, second.tenant.entity_id, "fleet_vehicle", vehicle) is None
    assert tenant_entity(persistence, first.tenant.entity_id, "fleet_vehicle", "nope") is None
    assert vehicle not in {e.id for e in tenant_entities(persistence, second.tenant.entity_id)}


def test_two_datasets_share_a_store_without_collisions() -> None:
    persistence = MemoryPersistence()
    first_config, first = fixture_population(1)
    second_config, second = fixture_population(2)
    total = persist_population(persistence, first, first_config.start_at)
    total += persist_population(persistence, second, second_config.start_at)
    assert len(persistence.entities()) == total
    for population in (first, second):
        tenant = population.tenants[0].tenant.entity_id
        assert len(tenant_entities(persistence, tenant)) == sum(population.counts().values())


def test_an_invalid_entity_is_not_saved() -> None:
    config, population = fixture_population(7)
    broken = dataclasses.replace(
        population.tenants[0],
        vehicles=(dataclasses.replace(population.tenants[0].vehicles[0],
                                      attributes=(("fleet_id", "x"),)),),
    )
    persistence = MemoryPersistence()
    with pytest.raises(FleetEntityError, match="missing attributes"):
        persist_population(persistence, dataclasses.replace(population, tenants=(broken,)),
                           config.start_at)
    assert persistence.entities() == ()


# --- fixtures ------------------------------------------------------------------------


def test_fixture_population_is_small_and_needs_no_global_random(monkeypatch) -> None:
    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("global random used")

    for name in ("random", "uniform", "randint", "choice", "choices", "shuffle", "seed"):
        monkeypatch.setattr(random, name, forbidden)
    config, population = fixture_population(4, tenants=2, vehicles_per_fleet=3)
    assert config.profile == "test"
    assert population.counts() == {"tenants": 2, "fleets": 2, "vehicles": 6, "drivers": 4}
    assert fixture_population(4, tenants=2, vehicles_per_fleet=3) == (config, population)
    assert fixture_population()[1].counts() == {"tenants": 1, "fleets": 1, "vehicles": 2,
                                               "drivers": 2}
