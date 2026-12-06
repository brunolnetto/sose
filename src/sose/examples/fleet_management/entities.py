"""Typed Fleet entities (#763): tenant, fleet, vehicle and driver.

Each class is a ``sose.domain.entity.Entity`` with a fixed ``entity_type``, as in the
other example domains. Attributes hold only configured values that cannot be
recomputed: the owner (``tenant_id``), the natural key inside the tenant
(``ordinal``), references and drawn values. Labels, tank capacity and the licence
class a vehicle requires are pure functions of stored attributes, so they are
properties over ``vocabulary``, never stored.

Identity: ``entity.id`` is the ``deterministic_id`` recipe of ``identity.py`` over
``(tenant_id, ordinal)``; ``(entity_type, tenant_id, ordinal)`` is the alternate key.
Plate and VIN are attributes, not keys (specification, section 8.1).

Lifecycle: only the vehicle has one, the operational status of #765
(``statecharts.VehicleChart``). Tenants, fleets and drivers have none (specification,
section 7) and keep an empty ``state``; a vehicle starts in ``INITIAL_STATE``.
Assignments (#764) and trips (#766) are not population entities: ``assignment.py``
and ``trip.py`` type them and ``build_registry`` registers their charts.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, fields
from typing import ClassVar

from sose.domain.entity import Entity
from sose.domain.registry import DomainRegistry, EntityType

from . import identity, vocabulary
from .population import FleetPopulationError
from .statecharts import INITIAL_STATE, VEHICLE_STATES, AssignmentChart, TripChart, VehicleChart

ENTITY_TYPES = ("fleet_tenant", "fleet_fleet", "fleet_vehicle", "fleet_driver")
# Entity types with a StateChart: the vehicle lifecycle (#765).
LIFECYCLE_TYPES: tuple[str, ...] = ("fleet_vehicle",)
PLATE = re.compile(r"[A-Z]{3}[0-9][A-Z][0-9]{2}")
VIN = re.compile(r"[0-9A-HJ-NPR-Z]{17}")

Check = Callable[[object], bool]


class FleetEntityError(FleetPopulationError):
    """A Fleet entity has an unknown type, a bad attribute or an identity that does not recompute."""


def _identifier(value: object) -> bool:
    return isinstance(value, str) and bool(value)


def _count(value: object) -> bool:
    return type(value) is int and value >= 0


def _one_of(values: Collection[str]) -> Check:
    return lambda value: isinstance(value, str) and value in values


def _matches(pattern: re.Pattern[str]) -> Check:
    return lambda value: isinstance(value, str) and pattern.fullmatch(value) is not None


_OWNED: Mapping[str, Check] = {"tenant_id": _identifier, "ordinal": _count}


@dataclass(slots=True)
class FleetEntity(Entity):
    """Common accessors of the four Fleet entity types."""

    SCHEMA: ClassVar[Mapping[str, Check]] = _OWNED
    OPTIONAL: ClassVar[frozenset[str]] = frozenset()

    @property
    def tenant_id(self) -> str:
        return self.attributes["tenant_id"]

    @property
    def ordinal(self) -> int:
        return self.attributes["ordinal"]


@dataclass(slots=True)
class FleetTenant(FleetEntity):
    """A customer organization; root of the tenant aggregate (specification 4.1)."""

    entity_type: str = "fleet_tenant"
    SCHEMA: ClassVar[Mapping[str, Check]] = {
        **_OWNED, "currency": _one_of(vocabulary.CURRENCIES), "size_rank": _count,
    }

    @property
    def label(self) -> str:
        return vocabulary.label(self.entity_type, self.ordinal)

    @property
    def currency(self) -> str:
        return self.attributes["currency"]


@dataclass(slots=True)
class FleetFleet(FleetEntity):
    """A tenant-defined group of vehicles (specification 4.2)."""

    entity_type: str = "fleet_fleet"

    @property
    def label(self) -> str:
        return vocabulary.label(self.entity_type, self.ordinal)


@dataclass(slots=True)
class FleetVehicle(FleetEntity):
    """A road vehicle; its fleet membership is fixed in v1 (FLEET-R2)."""

    entity_type: str = "fleet_vehicle"
    SCHEMA: ClassVar[Mapping[str, Check]] = {
        **_OWNED,
        "fleet_id": _identifier,
        "vehicle_class": _one_of({row[0] for row in vocabulary.VEHICLE_CLASSES}),
        "fuel_type": _one_of({fuel for row in vocabulary.VEHICLE_CLASSES for fuel in row[4]}),
        "plate": _matches(PLATE),
        "vin": _matches(VIN),
        "initial_odometer_km": _count,
    }

    @property
    def fleet_id(self) -> str:
        return self.attributes["fleet_id"]

    @property
    def vehicle_class(self) -> str:
        return self.attributes["vehicle_class"]

    @property
    def fuel_type(self) -> str:
        return self.attributes["fuel_type"]

    @property
    def tank_capacity_l(self) -> float:
        return vocabulary.tank_capacity_l(self.vehicle_class)

    @property
    def required_licence_class(self) -> str:
        return vocabulary.required_licence_class(self.vehicle_class)


@dataclass(slots=True)
class FleetDriver(FleetEntity):
    """A person a tenant authorizes to drive; the home fleet is optional (4.4)."""

    entity_type: str = "fleet_driver"
    SCHEMA: ClassVar[Mapping[str, Check]] = {
        **_OWNED, "home_fleet_id": _identifier,
        "licence_class": _one_of(vocabulary.LICENCE_CLASSES),
    }
    OPTIONAL: ClassVar[frozenset[str]] = frozenset({"home_fleet_id"})

    @property
    def label(self) -> str:
        return vocabulary.label(self.entity_type, self.ordinal)

    @property
    def home_fleet_id(self) -> str | None:
        return self.attributes.get("home_fleet_id")

    @property
    def licence_class(self) -> str:
        return self.attributes["licence_class"]


# A slotted dataclass keeps field defaults off the class, so the types are spelled out.
ENTITY_CLASSES: Mapping[str, type[FleetEntity]] = dict(
    zip(ENTITY_TYPES, (FleetTenant, FleetFleet, FleetVehicle, FleetDriver), strict=True)
)
_RECIPES: Mapping[str, Callable[[str, int], str]] = {
    "fleet_fleet": identity.fleet_id,
    "fleet_vehicle": identity.vehicle_id,
    "fleet_driver": identity.driver_id,
}


def build_registry() -> DomainRegistry:
    """The Fleet ``DomainRegistry``: one StateChart factory per lifecycle.

    Of the population types only ``fleet_vehicle`` has one (``LIFECYCLE_TYPES``, #765);
    registry-only entities get no chart (#763). ``fleet_assignment`` (#764) is not a
    population type: assignments are created by ``assignment_lifecycle``. Nor is
    ``fleet_trip`` (#766): trips are planned by ``trip_lifecycle``.
    """
    registry = DomainRegistry()
    registry.register(EntityType("fleet_vehicle", VehicleChart))
    registry.register(EntityType("fleet_assignment", AssignmentChart))
    registry.register(EntityType("fleet_trip", TripChart))
    return registry


def initial_state(entity_type: str) -> str:
    """The state an entity of ``entity_type`` is created in: empty without a lifecycle."""
    return INITIAL_STATE if entity_type in LIFECYCLE_TYPES else ""


def as_fleet_entity(entity: Entity) -> FleetEntity:
    """The typed Fleet entity of ``entity``, as stored by any persistence adapter."""
    cls = ENTITY_CLASSES.get(entity.entity_type)
    if cls is None:
        raise FleetEntityError(f"{entity.entity_type!r} is not a Fleet entity type")
    if type(entity) is cls:
        return entity  # type: ignore[return-value]
    return cls(**{field.name: getattr(entity, field.name) for field in fields(Entity)})


def validate_entity(entity: Entity, dataset: str | None = None) -> FleetEntity:
    """Check the attributes, state and identity of ``entity``; return it typed.

    With ``dataset``, a tenant's identity is also recomputed from the dataset.
    """
    typed = as_fleet_entity(entity)
    _check_attributes(typed)
    _check_state(typed)
    if typed.id != _expected_id(typed, dataset):
        raise FleetEntityError(f"{_name(typed)}: id does not recompute from its tenant and ordinal")
    return typed


def _name(entity: Entity) -> str:
    return f"{entity.entity_type} {entity.id}"


def _check_state(entity: FleetEntity) -> None:
    if entity.entity_type not in LIFECYCLE_TYPES:
        if entity.state:
            raise FleetEntityError(f"{_name(entity)}: {entity.entity_type} has no lifecycle state")
    elif entity.state not in VEHICLE_STATES:
        raise FleetEntityError(f"{_name(entity)}: {entity.state!r} is not a vehicle state")


def _check_attributes(entity: FleetEntity) -> None:
    attributes, schema = entity.attributes, entity.SCHEMA
    missing = sorted(set(schema) - entity.OPTIONAL - set(attributes))
    unknown = sorted(set(attributes) - set(schema))
    invalid = sorted(name for name in set(schema) & set(attributes)
                     if not schema[name](attributes[name]))
    for problem, names in (("missing", missing), ("unknown", unknown), ("invalid", invalid)):
        if names:
            raise FleetEntityError(f"{_name(entity)}: {problem} attributes {names}")
    if isinstance(entity, FleetVehicle):
        fuels = vocabulary.vehicle_class(entity.vehicle_class)[4]
        if entity.fuel_type not in fuels:
            raise FleetEntityError(
                f"{_name(entity)}: a {entity.vehicle_class} uses {list(fuels)}, "
                f"not {entity.fuel_type}"
            )


def _expected_id(entity: FleetEntity, dataset: str | None) -> str:
    recipe = _RECIPES.get(entity.entity_type)
    if recipe is not None:
        return recipe(entity.tenant_id, entity.ordinal)
    if dataset is None:
        return entity.tenant_id
    return identity.tenant_id(dataset, entity.ordinal)
