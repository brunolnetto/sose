"""Multi-tenant Fleet population (#771)."""

from __future__ import annotations

import dataclasses
import random
from datetime import UTC, datetime

import pytest

from sose.core.identity import deterministic_id
from sose.domain.entity import Entity
from sose.examples.fleet_management import identity
from sose.examples.fleet_management.config import (
    PROFILES,
    FleetConfigError,
    FleetDatasetConfig,
    load_fleet_config,
)
from sose.examples.fleet_management.factories import (
    build_entities,
    check_tenant_isolation,
    persist_population,
    tenant_entities,
)
from sose.examples.fleet_management.population import (
    FleetPopulationError,
    TenantPlan,
    apportion,
    generate_population,
    generate_tenant,
    plan_population,
    validate_plan,
)
from sose.examples.fleet_management.vocabulary import LICENCE_CLASSES, VEHICLE_CLASSES
from sose.persistence.memory import MemoryPersistence

AT = datetime(2026, 1, 5, tzinfo=UTC)
# The tenant of docs/examples/fleet-management/dataset-v1 (seed 7, profile test).
FIXTURE_TENANT = "3b0ca46d-6335-526b-997e-55f59dcc9a4e"


def _config(seed: int = 7, profile: str = "small", **population: object) -> FleetDatasetConfig:
    data: dict[str, object] = {"seed": seed, "profile": profile}
    if population:
        data["population"] = {**PROFILES[profile].population.model_dump(), **population}
    return load_fleet_config(data)


# --- determinism and identity --------------------------------------------------------


def test_the_same_configuration_gives_the_same_entities_and_relations() -> None:
    assert generate_population(_config()) == generate_population(_config())
    assert generate_population(_config(tenant_skew=1.5)) == generate_population(
        _config(tenant_skew=1.5)
    )


def test_a_different_seed_gives_a_different_population() -> None:
    first, second = generate_population(_config(seed=1)), generate_population(_config(seed=2))
    assert first.counts() == second.counts()
    assert {r.entity_id for r in first.records()}.isdisjoint(r.entity_id for r in second.records())


def test_tenants_do_not_depend_on_generation_order() -> None:
    config = _config(tenant_skew=1.0)
    plans = plan_population(config)
    full = generate_population(config).tenants
    backwards = tuple(generate_tenant(config, plan) for plan in reversed(plans))
    assert tuple(reversed(backwards)) == full
    assert generate_tenant(config, plans[3]) == full[3]


def test_identities_follow_the_documented_recipes() -> None:
    config = _config(profile="test")
    tenant = generate_population(config).tenants[0]
    assert tenant.tenant.entity_id == FIXTURE_TENANT
    assert tenant.fleets[0].entity_id == deterministic_id("sose.fleet.fleet", FIXTURE_TENANT, 0)
    assert tenant.vehicles[1].entity_id == deterministic_id(
        "sose.fleet.vehicle", FIXTURE_TENANT, 1
    )
    assert tenant.drivers[0].entity_id == deterministic_id("sose.fleet.driver", FIXTURE_TENANT, 0)


@pytest.mark.parametrize("recipe", [identity.fleet_id, identity.vehicle_id, identity.driver_id])
def test_entity_recipes_refuse_a_negative_ordinal(recipe) -> None:
    with pytest.raises(ValueError, match="ordinal"):
        recipe(FIXTURE_TENANT, -1)


def test_no_process_global_random_state_is_used(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("global random used")

    for name in ("random", "uniform", "randint", "choice", "choices", "shuffle", "seed"):
        monkeypatch.setattr(random, name, forbidden)
    monkeypatch.setattr(random, "Random", forbidden)
    state = random.getstate()
    generate_population(_config(tenant_skew=1.0))
    assert random.getstate() == state


# --- configuration -------------------------------------------------------------------


def test_unset_skew_changes_no_configuration_hash() -> None:
    base = FleetDatasetConfig(seed=7)
    explicit = _config(profile="test", tenant_skew=0.0)
    assert identity.config_sha256(base) == identity.config_sha256(explicit)
    assert "tenant_skew" not in identity.canonical_config_json(base)
    skewed = _config(profile="test", tenant_skew=0.5)
    assert '"tenant_skew":0.5' in identity.canonical_config_json(skewed)
    assert identity.fleet_dataset_id(skewed) != identity.fleet_dataset_id(base)
    assert load_fleet_config(skewed.model_dump(mode="json")) == skewed


@pytest.mark.parametrize("skew", [-0.1, 4.5, float("nan")])
def test_skew_is_bounded(skew: float) -> None:
    with pytest.raises(FleetConfigError, match="population.tenant_skew"):
        _config(tenant_skew=skew)


# --- distributions and limits --------------------------------------------------------


@pytest.mark.parametrize("profile", sorted(PROFILES))
def test_without_skew_every_tenant_gets_exactly_the_means(profile: str) -> None:
    config = _config(profile=profile)
    population = config.population
    plans = plan_population(config)
    assert len(plans) == population.tenants
    for plan in plans:
        assert plan.vehicles_per_fleet == (population.vehicles_per_fleet,) * (
            population.fleets_per_tenant
        )
        assert plan.drivers_per_fleet == (population.drivers_per_fleet,) * (
            population.fleets_per_tenant
        )


def test_the_300_customer_preset_plans_300_tenants() -> None:
    plans = plan_population(_config(profile="reference_300"))
    assert len(plans) == 300
    assert sum(sum(plan.vehicles_per_fleet) for plan in plans) == 15_000
    assert len({plan.tenant_id for plan in plans}) == 300


def test_skew_keeps_totals_and_moves_size_to_the_top_ranks() -> None:
    config = _config(profile="reference_300", tenant_skew=1.0)
    plans = plan_population(config)
    assert sum(plan.fleets for plan in plans) == 600
    assert sum(sum(plan.vehicles_per_fleet) for plan in plans) == 15_000
    assert sum(sum(plan.drivers_per_fleet) for plan in plans) == 18_000
    by_rank = sorted(plans, key=lambda plan: plan.size_rank)
    sizes = [sum(plan.vehicles_per_fleet) for plan in by_rank]
    assert sizes == sorted(sizes, reverse=True)
    assert sizes[0] > 50 * sizes[-1]
    assert min(min(p.vehicles_per_fleet + p.drivers_per_fleet) for p in plans) >= 1
    assert sorted(plan.size_rank for plan in plans) == list(range(300))


def test_a_stronger_skew_concentrates_more() -> None:
    def top_share(skew: float) -> float:
        plans = plan_population(_config(profile="reference_300", tenant_skew=skew))
        return max(sum(plan.vehicles_per_fleet) for plan in plans) / 15_000

    assert top_share(0.0) < top_share(0.5) < top_share(1.0) < top_share(2.0)


def test_fleets_split_a_tenant_evenly() -> None:
    plans = plan_population(_config(tenants=2, fleets_per_tenant=3, vehicles_per_fleet=5,
                                    tenant_skew=1.0))
    for plan in plans:
        assert max(plan.vehicles_per_fleet) - min(plan.vehicles_per_fleet) <= 1


def test_apportion_is_exact_and_breaks_ties_by_index() -> None:
    assert apportion(10, [1, 1, 1], [0, 0, 0]) == (4, 3, 3)
    assert apportion(7, [3, 1], [1, 1]) == (5, 2)
    assert apportion(2, [5, 5], [1, 1]) == (1, 1)


@pytest.mark.parametrize(
    ("total", "weights", "minimums", "message"),
    [
        (3, [1], [0, 0], "one weight and one minimum"),
        (3, [], [], "one weight and one minimum"),
        (3, [0], [0], "weights must be >= 1"),
        (3, [1], [-1], "weights must be >= 1"),
        (1, [1, 1], [1, 1], "below the sum of the minimums"),
    ],
)
def test_apportion_rejects_bad_input(total, weights, minimums, message) -> None:
    with pytest.raises(FleetPopulationError, match=message):
        apportion(total, weights, minimums)


def _broken(plans: tuple[TenantPlan, ...], at: int, /, **changes: object):
    return (*plans[:at], dataclasses.replace(plans[at], **changes), *plans[at + 1:])


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"vehicles_per_fleet": (20, 0)}, "empty fleet"),
        ({"vehicles_per_fleet": (10, 10, 0), "drivers_per_fleet": (12, 12)}, "differ"),
        ({"drivers_per_fleet": (25,)}, "differ"),
        ({"drivers_per_fleet": (24,)}, "unknown fleets"),
        ({"index": 9}, "indexed 0..N-1"),
    ],
)
def test_validate_plan_rejects_a_broken_plan(changes: dict, message: str) -> None:
    config = _config()
    with pytest.raises(FleetPopulationError, match=message):
        validate_plan(config, _broken(plan_population(config), 1, **changes))


def test_attributes_use_the_vocabulary() -> None:
    population = generate_population(_config(profile="small"))
    classes = {row[0]: row for row in VEHICLE_CLASSES}
    for tenant in population.tenants:
        assert tenant.tenant.attribute("currency") in {"BRL", "USD", "EUR"}
        for vehicle in tenant.vehicles:
            row = classes[vehicle.attribute("vehicle_class")]
            assert vehicle.attribute("fuel_type") in row[4]
            # Tank capacity follows the class (#763): derived, never stored.
            assert "tank_capacity_l" not in dict(vehicle.attributes)
            assert len(vehicle.attribute("vin")) == 17
            assert len(vehicle.attribute("plate")) == 7
            assert 0 <= vehicle.attribute("initial_odometer_km") < 300_000
        assert {d.attribute("licence_class") for d in tenant.drivers} <= set(LICENCE_CLASSES)
    assert len({v.attribute("vehicle_class") for t in population.tenants for v in t.vehicles}) == 4


# --- persistence and tenant isolation ------------------------------------------------


def test_population_persists_and_reads_back_per_tenant() -> None:
    config = _config(tenant_skew=1.0)
    population = generate_population(config)
    persistence = MemoryPersistence()
    saved = persist_population(persistence, population, config.start_at)
    assert saved == sum(population.counts().values())
    assert persist_population(persistence, population, config.start_at) == saved
    assert len(persistence.entities()) == saved
    for tenant in population.tenants:
        entities = tenant_entities(persistence, tenant.tenant.entity_id)
        assert [e.id for e in entities] == [r.entity_id for r in tenant.records()]
        assert all(e.attributes["tenant_id"] == tenant.tenant.entity_id for e in entities)
        assert all(e.created_at == config.start_at for e in entities)
        vehicles = tenant_entities(persistence, tenant.tenant.entity_id, "fleet_vehicle")
        assert len(vehicles) == len(tenant.vehicles)
    stored = persistence.entity("fleet_vehicle", population.tenants[0].vehicles[0].entity_id)
    assert stored is not None and stored.attributes["ordinal"] == 0


def test_identities_are_owner_qualified() -> None:
    population = generate_population(_config())
    ids = [record.entity_id for record in population.records()]
    assert len(ids) == len(set(ids))
    a, b = population.tenants[0], population.tenants[1]
    assert a.vehicles[0].ordinal == b.vehicles[0].ordinal == 0
    assert a.vehicles[0].entity_id != b.vehicles[0].entity_id


def _entities() -> list[Entity]:
    return list(build_entities(generate_population(_config()), AT))


def test_a_cross_tenant_reference_is_rejected() -> None:
    entities = _entities()
    other_fleet = next(e for e in reversed(entities) if e.entity_type == "fleet_fleet")
    vehicle = next(e for e in entities if e.entity_type == "fleet_vehicle")
    vehicle.attributes["fleet_id"] = other_fleet.id
    with pytest.raises(FleetPopulationError, match="belongs to tenant"):
        check_tenant_isolation(entities)


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda es: es.append(es[0]), "duplicate"),
        (lambda es: _first(es, "fleet_driver").attributes.update(home_fleet_id="x"), "unknown"),
        (lambda es: _first(es, "fleet_tenant").attributes.update(tenant_id="x"),
         "not its own tenant_id"),
        (lambda es: _first(es, "fleet_fleet").attributes.update(tenant_id="x"),
         "tenant is unknown"),
    ],
)
def test_isolation_violations_are_rejected(mutate, message: str) -> None:
    entities = _entities()
    mutate(entities)
    with pytest.raises(FleetPopulationError, match=message):
        check_tenant_isolation(entities)


def _first(entities: list[Entity], entity_type: str) -> Entity:
    return next(entity for entity in entities if entity.entity_type == entity_type)
