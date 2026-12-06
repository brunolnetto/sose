"""Seeded, versioned operational quantities of the Fleet dataset (#773).

A ``QuantityModel`` declares one ``Variable`` per operational quantity: its unit,
its ``CounterRandomSource`` stream, what it is keyed by (vehicle class, currency, or
nothing) and one bounded distribution per key. ``QuantityModel.draw`` is the only
way a value is drawn: one ``uniform`` keyed by stream, case identity, mechanism (the
variable name) and draw index, mapped through the distribution's inverse CDF. A value
therefore depends only on the seed and on its key, never on draw order.

Every parameter of ``DEFAULT_MODEL`` is **assumed and synthetic**: chosen to be
plausible, not fitted to any observation. ``QUANTITY_MODEL_VERSION`` and the
model's ``fingerprint`` pin the parameters; changing one changes generated data.
See ``docs/examples/fleet-management/quantities.md``.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import timedelta
from types import MappingProxyType

from sose.core.randomness import CounterRandomSource
from sose.export import encode_row

from .distributions import (
    Distribution,
    Fixed,
    Triangular,
    TruncatedLogNormal,
    TruncatedNormal,
    Uniform,
    describe,
)
from .vocabulary import CURRENCIES, VEHICLE_CLASSES

QUANTITY_MODEL_VERSION = 1
ASSUMED = "assumed-synthetic"
ANY = "*"
STREAMS = frozenset({"trip", "fuel", "toll", "maintenance", "telemetry"})
CLASS_NAMES = tuple(row[0] for row in VEHICLE_CLASSES)
FUEL_TYPES = tuple(dict.fromkeys(fuel for row in VEHICLE_CLASSES for fuel in row[4]))
KEYS: Mapping[str | None, tuple[str, ...]] = MappingProxyType({
    None: (ANY,),
    "vehicle_class": CLASS_NAMES,
    "currency": CURRENCIES,
    "currency/fuel_type": tuple(f"{c}/{f}" for c in CURRENCIES for f in FUEL_TYPES),
})


class QuantityError(ValueError):
    """A quantity model, variable or draw request breaks a rule of this module."""


@dataclass(frozen=True)
class Variable:
    """One operational quantity: unit, stream, key and one distribution per key."""

    name: str
    stream: str
    unit: str
    keyed_by: str | None
    distributions: Mapping[str, Distribution]
    description: str
    provenance: str = ASSUMED

    def __post_init__(self) -> None:
        object.__setattr__(self, "distributions", MappingProxyType(dict(self.distributions)))
        if self.stream not in STREAMS:
            raise QuantityError(f"{self.name}: unknown stream {self.stream!r}")
        if not self.unit or not self.provenance:
            raise QuantityError(f"{self.name}: unit and provenance are required")
        expected = KEYS.get(self.keyed_by)
        if expected is None or set(self.distributions) != set(expected):
            raise QuantityError(f"{self.name}: keys must be exactly {expected} "
                                f"for keyed_by={self.keyed_by!r}")
        for key, distribution in self.distributions.items():
            if distribution.support()[0] <= 0:
                raise QuantityError(f"{self.name}[{key}]: every quantity must be > 0")

    def distribution(self, key: str = ANY) -> Distribution:
        try:
            return self.distributions[key]
        except KeyError:
            raise QuantityError(
                f"{self.name}: unknown key {key!r}; known: {', '.join(self.distributions)}"
            ) from None

    def describe(self) -> dict[str, object]:
        return {
            "stream": self.stream, "unit": self.unit, "keyed_by": self.keyed_by,
            "provenance": self.provenance,
            "distributions": {key: describe(d) for key, d in sorted(self.distributions.items())},
        }


@dataclass(frozen=True)
class QuantityModel:
    """The declared distributions of every Fleet operational quantity, by name."""

    variables: Mapping[str, Variable]
    version: int = QUANTITY_MODEL_VERSION
    scenario: str = "synthetic"

    def __post_init__(self) -> None:
        object.__setattr__(self, "variables", MappingProxyType(dict(self.variables)))
        for name, variable in self.variables.items():
            if name != variable.name:
                raise QuantityError(f"variable {variable.name!r} is registered as {name!r}")

    def variable(self, name: str) -> Variable:
        try:
            return self.variables[name]
        except KeyError:
            raise QuantityError(f"unknown quantity {name!r}") from None

    def draw(self, source: CounterRandomSource, name: str, entity_id: str, key: str = ANY,
             index: int = 0) -> float:
        """One value of quantity ``name`` for case ``entity_id``, in its declared unit."""
        variable = self.variable(name)
        distribution = variable.distribution(key)
        u = source.uniform(stream=variable.stream, entity_id=entity_id, mechanism=name,
                           draw_index=index)
        return distribution.quantile(u)

    def describe(self) -> dict[str, object]:
        return {
            "version": self.version, "scenario": self.scenario,
            "variables": {name: v.describe() for name, v in sorted(self.variables.items())},
        }

    def fingerprint(self) -> str:
        """SHA-256 of the canonical JSON of ``describe()``: pins every parameter."""
        return hashlib.sha256(encode_row(self.describe()).encode("utf-8")).hexdigest()

    def with_distribution(self, name: str, key: str, distribution: Distribution,
                          scenario: str) -> QuantityModel:
        """A copy with one distribution replaced, under a new ``scenario`` name."""
        variable = self.variable(name)
        variable.distribution(key)
        changed = replace(variable, distributions={**variable.distributions, key: distribution})
        return QuantityModel({**self.variables, name: changed}, self.version, scenario)

    def deterministic(self) -> QuantityModel:
        """Every distribution replaced by ``Fixed`` at its median: for explicit test cases."""
        return QuantityModel(
            {
                name: replace(v, distributions={k: Fixed(d.quantile(0.5))
                                                for k, d in v.distributions.items()})
                for name, v in self.variables.items()
            },
            self.version, "deterministic",
        )


# Fuel price per litre (low, high) by currency and the vehicle's fuel type. "flex"
# spans ethanol to gasoline: which product a flex vehicle buys is #767's decision.
_FUEL_PRICES = {
    "BRL": {"gasoline": (5.5, 6.8), "ethanol": (3.6, 4.8), "diesel": (5.6, 6.6),
            "flex": (3.6, 6.8)},
    "USD": {"gasoline": (0.85, 1.2), "ethanol": (0.7, 1.0), "diesel": (0.95, 1.3),
            "flex": (0.7, 1.2)},
    "EUR": {"gasoline": (1.6, 2.0), "ethanol": (0.9, 1.3), "diesel": (1.5, 1.9),
            "flex": (0.9, 2.0)},
}
# Toll tariff of a car by currency (low, mode, high); other classes pay a multiple.
_TOLL_BASE = {"BRL": (3.0, 8.0, 25.0), "USD": (1.0, 3.0, 12.0), "EUR": (1.5, 4.0, 15.0)}
TOLL_CLASS_MULTIPLIER: Mapping[str, float] = MappingProxyType(
    {"car": 1.0, "light_van": 2.0, "light_truck": 2.0, "heavy_truck": 4.0}
)

_VARIABLES = (
    Variable("trip_distance", "trip", "km", "vehicle_class", {
        "car": TruncatedLogNormal(25.0, 0.8, 1.0, 600.0),
        "light_van": TruncatedLogNormal(40.0, 0.7, 1.0, 800.0),
        "light_truck": TruncatedLogNormal(80.0, 0.7, 2.0, 1000.0),
        "heavy_truck": TruncatedLogNormal(250.0, 0.6, 5.0, 1500.0),
    }, "Distance driven in one trip."),
    Variable("trip_speed", "trip", "km/h", "vehicle_class", {
        "car": TruncatedNormal(45.0, 12.0, 10.0, 110.0),
        "light_van": TruncatedNormal(42.0, 10.0, 10.0, 100.0),
        "light_truck": TruncatedNormal(50.0, 10.0, 10.0, 90.0),
        "heavy_truck": TruncatedNormal(60.0, 10.0, 15.0, 90.0),
    }, "Average speed of one trip, stops included."),
    Variable("refuel_fill_fraction", "fuel", "fraction of tank capacity", None, {
        ANY: Triangular(0.15, 0.75, 1.0)}, "Share of the tank filled by one purchase."),
    Variable("fuel_unit_price", "fuel", "currency unit per litre", "currency/fuel_type", {
        f"{currency}/{fuel}": Uniform(*bounds)
        for currency, prices in _FUEL_PRICES.items() for fuel, bounds in prices.items()
    }, "Pump price per litre of one purchase."),
    Variable("fuel_recording_delay", "fuel", "min", None, {
        ANY: TruncatedLogNormal(2.0, 1.2, 0.05, 2880.0)},
        "recorded_at - occurred_at of a fuel transaction."),
    Variable("toll_base_tariff", "toll", "currency unit", "currency", {
        currency: Triangular(*bounds) for currency, bounds in _TOLL_BASE.items()},
        "Toll tariff of a car at one toll point; other classes pay a multiple."),
    Variable("toll_posting_delay", "toll", "h", None, {
        ANY: TruncatedLogNormal(6.0, 1.0, 0.1, 720.0)},
        "posted_at - occurred_at of a toll transaction."),
    Variable("maintenance_duration", "maintenance", "h", "vehicle_class", {
        "car": TruncatedLogNormal(4.0, 0.9, 0.5, 240.0),
        "light_van": TruncatedLogNormal(5.0, 0.9, 0.5, 240.0),
        "light_truck": TruncatedLogNormal(8.0, 1.0, 1.0, 336.0),
        "heavy_truck": TruncatedLogNormal(12.0, 1.0, 1.0, 504.0),
    }, "Time a vehicle is out of service for one maintenance work order."),
    Variable("telemetry_interval_factor", "telemetry", "fraction of sample_interval", None, {
        ANY: TruncatedNormal(1.0, 0.02, 0.9, 1.1)},
        "Gap between two samples of one vehicle over the configured sample_interval."),
)

DEFAULT_MODEL = QuantityModel({variable.name: variable for variable in _VARIABLES})


# --- operational values ---------------------------------------------------------------
# Rounding: distances and speeds to 0.1, litres and amounts to 0.01, unit prices to
# 0.001, durations to whole seconds, telemetry intervals to whole microseconds.

TANK_CAPACITY_L: Mapping[str, float] = MappingProxyType({row[0]: row[3] for row in VEHICLE_CLASSES})


@dataclass(frozen=True)
class TripQuantities:
    """Distance, average speed and duration of one trip; ``duration = distance / speed``."""

    distance_km: float
    average_speed_kmh: float
    duration: timedelta


def trip_quantities(source: CounterRandomSource, trip_id: str, vehicle_class: str,
                    model: QuantityModel = DEFAULT_MODEL) -> TripQuantities:
    """Draw distance and speed; derive the duration so the three always agree."""
    distance = round(model.draw(source, "trip_distance", trip_id, vehicle_class), 1)
    speed = round(model.draw(source, "trip_speed", trip_id, vehicle_class), 1)
    return TripQuantities(distance, speed, _seconds(distance / speed * 3600))


@dataclass(frozen=True)
class FuelPurchase:
    """Quantity sold, unit price and amount of one fuel transaction, and its recording delay."""

    volume_l: float
    unit_price: float
    amount: float
    recording_delay: timedelta


def fuel_purchase(source: CounterRandomSource, transaction_id: str, vehicle_class: str,
                  fuel_type: str, currency: str,
                  model: QuantityModel = DEFAULT_MODEL) -> FuelPurchase:
    """Volume is a fraction of the class's tank capacity, so it never exceeds it (FLEET-P1)."""
    capacity = TANK_CAPACITY_L.get(vehicle_class)
    if capacity is None:
        raise QuantityError(f"unknown vehicle class {vehicle_class!r}")
    fraction = model.draw(source, "refuel_fill_fraction", transaction_id)
    # The declared fraction is at most 1; ``min`` keeps FLEET-P1 under any model.
    volume = round(min(fraction, 1.0) * capacity, 2)
    price = round(model.draw(source, "fuel_unit_price", transaction_id,
                             f"{currency}/{fuel_type}"), 3)
    delay = model.draw(source, "fuel_recording_delay", transaction_id)
    return FuelPurchase(volume, price, round(volume * price, 2), _seconds(delay * 60))


@dataclass(frozen=True)
class TollCharge:
    """Amount of one toll transaction and its posting delay."""

    amount: float
    posting_delay: timedelta


def toll_charge(source: CounterRandomSource, transaction_id: str, vehicle_class: str,
                currency: str, model: QuantityModel = DEFAULT_MODEL) -> TollCharge:
    multiplier = TOLL_CLASS_MULTIPLIER.get(vehicle_class)
    if multiplier is None:
        raise QuantityError(f"unknown vehicle class {vehicle_class!r}")
    base = model.draw(source, "toll_base_tariff", transaction_id, currency)
    delay = model.draw(source, "toll_posting_delay", transaction_id)
    return TollCharge(round(base * multiplier, 2), _seconds(delay * 3600))


def maintenance_duration(source: CounterRandomSource, work_order_id: str, vehicle_class: str,
                         model: QuantityModel = DEFAULT_MODEL) -> timedelta:
    hours = model.draw(source, "maintenance_duration", work_order_id, vehicle_class)
    return _seconds(hours * 3600)


def telemetry_interval(source: CounterRandomSource, vehicle_id: str, sample_ordinal: int,
                       sample_interval: timedelta,
                       model: QuantityModel = DEFAULT_MODEL) -> timedelta:
    """Gap between sample ``sample_ordinal`` and the next one of a vehicle (always > 0).

    Keyed by the vehicle and the sample ordinal, so every channel of a vehicle samples
    at the same instants.
    """
    if sample_interval <= timedelta(0):
        raise QuantityError("sample_interval must be > 0")
    factor = model.draw(source, "telemetry_interval_factor", vehicle_id, index=sample_ordinal)
    return max(timedelta(microseconds=1), sample_interval * factor)


def _seconds(value: float) -> timedelta:
    return timedelta(seconds=max(1, round(value)))
