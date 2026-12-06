"""Multi-tenant Fleet population (#771): tenants, fleets, vehicles and drivers.

The population is a pure function of a validated ``FleetDatasetConfig``. Two steps:

1. ``plan_population`` sizes every tenant. The ``*_per_*`` values of
   ``config.population`` are means; their totals are kept exactly. With
   ``tenant_skew = 0`` every tenant gets exactly the means. With a positive skew,
   tenant ``i`` has a size rank drawn from its identity, and its share of the
   fleets, vehicles and drivers above the minimum of one per tenant (or per fleet)
   is proportional to ``(rank + 1) ** -tenant_skew`` (Zipf). Apportionment is exact
   integer arithmetic (largest remainder, ties by index), so it is equal on every
   machine.
2. ``generate_tenant`` builds the records of one tenant from its plan alone. Every
   identity is a ``deterministic_id`` over the dataset, the tenant and an ordinal,
   and every attribute draw is a ``CounterRandomSource`` draw keyed by the entity
   identity, so generating tenants in any order, or only some of them, gives the
   same records.

No process-global random state is used.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass

from sose.core.randomness import CounterRandomSource

from . import identity
from .config import FleetDatasetConfig
from .vocabulary import STREAM, driver_attributes, tenant_attributes, vehicle_attributes

WEIGHT_SCALE = 10**9


class FleetPopulationError(ValueError):
    """A population plan or a generated population breaks a population rule."""


@dataclass(frozen=True)
class TenantPlan:
    """The size of one tenant: its fleets and the vehicles and drivers of each fleet."""

    index: int
    tenant_id: str
    size_rank: int
    vehicles_per_fleet: tuple[int, ...]
    drivers_per_fleet: tuple[int, ...]

    @property
    def fleets(self) -> int:
        return len(self.vehicles_per_fleet)


@dataclass(frozen=True)
class FleetRecord:
    """One configured Fleet entity of the population (tenant, fleet, vehicle or driver)."""

    entity_type: str
    entity_id: str
    tenant_id: str
    ordinal: int
    attributes: tuple[tuple[str, object], ...]

    def attribute(self, name: str) -> object:
        return dict(self.attributes)[name]


@dataclass(frozen=True)
class TenantPopulation:
    plan: TenantPlan
    tenant: FleetRecord
    fleets: tuple[FleetRecord, ...]
    vehicles: tuple[FleetRecord, ...]
    drivers: tuple[FleetRecord, ...]

    def records(self) -> Iterator[FleetRecord]:
        yield self.tenant
        yield from self.fleets
        yield from self.vehicles
        yield from self.drivers


@dataclass(frozen=True)
class FleetPopulation:
    fleet_dataset_id: str
    tenants: tuple[TenantPopulation, ...]

    def records(self) -> Iterator[FleetRecord]:
        for tenant in self.tenants:
            yield from tenant.records()

    def counts(self) -> dict[str, int]:
        return {
            "tenants": len(self.tenants),
            "fleets": sum(len(t.fleets) for t in self.tenants),
            "vehicles": sum(len(t.vehicles) for t in self.tenants),
            "drivers": sum(len(t.drivers) for t in self.tenants),
        }


def apportion(total: int, weights: Sequence[int], minimums: Sequence[int]) -> tuple[int, ...]:
    """Split ``total`` over the items: each gets its minimum, the rest by ``weights``.

    Largest remainder method on integers; ties go to the lower index.
    """
    if len(weights) != len(minimums) or not weights:
        raise FleetPopulationError("apportion needs one weight and one minimum per item")
    if any(weight < 1 for weight in weights) or any(low < 0 for low in minimums):
        raise FleetPopulationError("weights must be >= 1 and minimums >= 0")
    rest = total - sum(minimums)
    if rest < 0:
        raise FleetPopulationError(f"total {total} is below the sum of the minimums")
    weight_sum = sum(weights)
    shares = [low + rest * weight // weight_sum for low, weight in zip(minimums, weights, strict=True)]
    order = sorted(range(len(weights)), key=lambda i: (-(rest * weights[i] % weight_sum), i))
    for i in order[: total - sum(shares)]:
        shares[i] += 1
    return tuple(shares)


def _size_ranks(config: FleetDatasetConfig, tenant_ids: Sequence[str]) -> list[int]:
    source = CounterRandomSource(config.seed)
    keys = [
        (source.uniform(stream=STREAM, entity_id=tenant, mechanism="tenant_size_rank"), index)
        for index, tenant in enumerate(tenant_ids)
    ]
    ranks = [0] * len(tenant_ids)
    for rank, (_, index) in enumerate(sorted(keys)):
        ranks[index] = rank
    return ranks


def _weight(rank: int, skew: float) -> int:
    return max(1, round(WEIGHT_SCALE * (rank + 1) ** -skew))


def plan_population(config: FleetDatasetConfig) -> tuple[TenantPlan, ...]:
    """Size every tenant of ``config``. Totals equal the means times the tenant count."""
    population = config.population
    dataset = identity.fleet_dataset_id(config)
    tenant_ids = [identity.tenant_id(dataset, index) for index in range(population.tenants)]
    ranks = _size_ranks(config, tenant_ids)
    weights = [_weight(rank, population.tenant_skew) for rank in ranks]
    ones = [1] * population.tenants
    fleets = apportion(population.tenants * population.fleets_per_tenant, weights, ones)
    total_fleets = sum(fleets)
    vehicles = apportion(total_fleets * population.vehicles_per_fleet, weights, fleets)
    drivers = apportion(total_fleets * population.drivers_per_fleet, weights, fleets)
    plans = tuple(
        TenantPlan(
            index=index, tenant_id=tenant_ids[index], size_rank=ranks[index],
            vehicles_per_fleet=apportion(vehicles[index], [1] * fleets[index], [1] * fleets[index]),
            drivers_per_fleet=apportion(drivers[index], [1] * fleets[index], [1] * fleets[index]),
        )
        for index in range(population.tenants)
    )
    validate_plan(config, plans)
    return plans


def validate_plan(config: FleetDatasetConfig, plans: Sequence[TenantPlan]) -> None:
    """Check the limits and totals of a plan against its configuration."""
    population = config.population
    fleets = sum(plan.fleets for plan in plans)
    expected = (
        population.tenants,
        population.tenants * population.fleets_per_tenant,
        fleets * population.vehicles_per_fleet,
        fleets * population.drivers_per_fleet,
    )
    actual = (
        len(plans),
        fleets,
        sum(sum(plan.vehicles_per_fleet) for plan in plans),
        sum(sum(plan.drivers_per_fleet) for plan in plans),
    )
    if actual != expected:
        raise FleetPopulationError(f"plan totals {actual} differ from the configuration {expected}")
    if [plan.index for plan in plans] != list(range(len(plans))):
        raise FleetPopulationError("tenant plans must be indexed 0..N-1, in order")
    for plan in plans:
        _check_tenant_plan(plan)


def _check_tenant_plan(plan: TenantPlan) -> None:
    sizes = (*plan.vehicles_per_fleet, *plan.drivers_per_fleet)
    if plan.fleets < 1 or min(sizes) < 1:
        raise FleetPopulationError(f"tenant {plan.index} has an empty fleet or no fleet")
    if len(plan.drivers_per_fleet) != plan.fleets:
        raise FleetPopulationError(f"tenant {plan.index} has drivers for unknown fleets")


def _record(kind: str, entity_id: str, tenant: str, ordinal: int, **attributes: object):
    return FleetRecord(kind, entity_id, tenant, ordinal, tuple(sorted(attributes.items())))


def generate_tenant(config: FleetDatasetConfig, plan: TenantPlan) -> TenantPopulation:
    """Build the records of one tenant from its plan only."""
    source = CounterRandomSource(config.seed)
    tenant = plan.tenant_id
    fleet_ids = [identity.fleet_id(tenant, ordinal) for ordinal in range(plan.fleets)]
    return TenantPopulation(
        plan=plan,
        tenant=_record("fleet_tenant", tenant, tenant, plan.index, size_rank=plan.size_rank,
                       **tenant_attributes(source, tenant, plan.index)),
        fleets=tuple(
            _record("fleet_fleet", fleet, tenant, ordinal, label=f"Fleet {ordinal + 1:03d}")
            for ordinal, fleet in enumerate(fleet_ids)
        ),
        vehicles=tuple(
            _record("fleet_vehicle", vehicle, tenant, ordinal, fleet_id=fleet,
                    **vehicle_attributes(source, vehicle))
            for ordinal, vehicle, fleet in _members(identity.vehicle_id, tenant, fleet_ids,
                                                    plan.vehicles_per_fleet)
        ),
        drivers=tuple(
            _record("fleet_driver", driver, tenant, ordinal, home_fleet_id=fleet,
                    **driver_attributes(source, driver, ordinal))
            for ordinal, driver, fleet in _members(identity.driver_id, tenant, fleet_ids,
                                                   plan.drivers_per_fleet)
        ),
    )


def _members(recipe, tenant: str, fleet_ids: Sequence[str], sizes: Sequence[int]):
    ordinal = 0
    for fleet, size in zip(fleet_ids, sizes, strict=True):
        for _ in range(size):
            yield ordinal, recipe(tenant, ordinal), fleet
            ordinal += 1


def generate_population(config: FleetDatasetConfig) -> FleetPopulation:
    """The whole population of ``config``: every tenant, in tenant-index order."""
    return FleetPopulation(
        fleet_dataset_id=identity.fleet_dataset_id(config),
        tenants=tuple(generate_tenant(config, plan) for plan in plan_population(config)),
    )
