"""Telemetry observations of the Fleet dataset: record, delivery policy and inputs (#774).

A telemetry observation is one sample a vehicle's device reports for one channel at
one instant (specification, section 4.7). It is **observed evidence derived from the
trip history**: a vehicle reports only while one of its trips is in its interval
``[departed_at, arrived_at)``, and every value follows from that trip's event times
and its seeded quantities (#773). ``telemetry_generation`` produces the records as a
stream; this module holds what they are and the policy that decides how they are
delivered. See ``docs/examples/fleet-management/telemetry.md``.

Two times, two meanings:

- ``observed_at`` (event time): when the device sampled the value. Strictly
  increasing per vehicle and channel (FLEET-T5), always inside a trip interval.
- ``ingested_at`` (ingestion time): when Fleet received the record. At or after
  ``observed_at``; later than it by the policy's ``latency``, and by a drawn delay
  for a late delivery.

The delivery behaviours (gaps, late delivery and so disorder, duplicates, odometer
counter resets) are opt-in: ``TelemetryPolicy()`` has none. Each one is a counter
draw keyed by the vehicle and the sample ordinal, and each leaves a trace: a missing
ordinal, a flag, or the ``counter_epoch``. The values are synthetic: the position is
a distance along the trip, not a geographic coordinate, and nothing here is a
validated physical or geospatial model.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator, Mapping
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from types import MappingProxyType
from typing import Any

from sose.export import encode_row

from .distributions import Uniform, describe
from .entities import FleetVehicle, as_fleet_entity
from .factories import tenant_entities
from .trip import FleetTrip, trips

STREAM = "telemetry"
TELEMETRY_MODEL_VERSION = 1
CHANNELS = ("position", "odometer", "speed", "fuel_level", "ignition")
CHANNEL_UNITS: Mapping[str, str] = MappingProxyType({
    "position": "km travelled since the trip's departure",
    "odometer": "km on the device's counter (restarts at 0 after a counter reset)",
    "speed": "km/h",
    "fuel_level": "fraction of tank capacity",
    "ignition": "1 on (moving), 0 off (interrupted)",
})
# Flags of an observation; a gap leaves no record, only a missing ordinal.
FLAGS = ("late", "duplicate", "counter_reset")
ORDERS = ("vehicle", "ingested")
# Assumed and synthetic, like every #773 parameter: average consumption by vehicle
# class, and the tank level at a trip's departure (refuelling is not modelled).
CONSUMPTION_L_PER_100KM: Mapping[str, float] = MappingProxyType(
    {"car": 8.0, "light_van": 11.0, "light_truck": 18.0, "heavy_truck": 33.0}
)
FUEL_AT_DEPARTURE = Uniform(0.35, 1.0)


class TelemetryError(ValueError):
    """A telemetry policy, input history or generation window is invalid."""


def _rate(name: str, value: float) -> None:
    if isinstance(value, bool) or not isinstance(value, int | float) or not 0 <= value <= 1:
        raise TelemetryError(f"{name} must be a probability in [0, 1], got {value!r}")


def _delay(name: str, value: timedelta, rate: float, rate_name: str) -> None:
    if value < timedelta(0):
        raise TelemetryError(f"{name} must be >= 0")
    if rate > 0 and value <= timedelta(0):
        raise TelemetryError(f"{name} must be > 0 when {rate_name} is > 0")


@dataclass(frozen=True)
class TelemetryPolicy:
    """Which channels are reported and how records are delivered.

    Every rate defaults to 0 and ``latency`` to 0, so the default policy delivers each
    sample exactly once, at its ``observed_at``, in sampling order.

    - ``gap_rate``: probability that a sample (all its channels) is never delivered.
    - ``late_rate`` / ``max_late_delay``: probability that a sample arrives late, and
      the bound of its extra delay (``U(0, 1) * max_late_delay``, at least 1 µs).
    - ``duplicate_rate`` / ``max_duplicate_delay``: probability that one observation
      is delivered a second time, and the bound of the redelivery's extra delay.
    - ``counter_reset_rate``: probability that the odometer counter restarts at 0 at
      a sample (a device swap or reset); ``counter_epoch`` counts the restarts.
    - ``order``: ``"vehicle"`` streams vehicle by vehicle in sampling order;
      ``"ingested"`` streams all vehicles in ``ingested_at`` order (late records
      then arrive out of ``observed_at`` order).
    """

    channels: tuple[str, ...] = CHANNELS
    latency: timedelta = timedelta(0)
    gap_rate: float = 0.0
    late_rate: float = 0.0
    max_late_delay: timedelta = timedelta(0)
    duplicate_rate: float = 0.0
    max_duplicate_delay: timedelta = timedelta(0)
    counter_reset_rate: float = 0.0
    order: str = "vehicle"

    def __post_init__(self) -> None:
        channels = tuple(self.channels)
        object.__setattr__(self, "channels", channels)
        if not channels or len(set(channels)) != len(channels) or set(channels) - set(CHANNELS):
            raise TelemetryError(f"channels must be distinct names out of {CHANNELS}")
        for name in ("gap_rate", "late_rate", "duplicate_rate", "counter_reset_rate"):
            _rate(name, getattr(self, name))
        if self.latency < timedelta(0):
            raise TelemetryError("latency must be >= 0")
        _delay("max_late_delay", self.max_late_delay, self.late_rate, "late_rate")
        _delay("max_duplicate_delay", self.max_duplicate_delay, self.duplicate_rate,
               "duplicate_rate")
        if self.order not in ORDERS:
            raise TelemetryError(f"order must be one of {ORDERS}, got {self.order!r}")

    @property
    def horizon(self) -> timedelta:
        """The largest ``ingested_at - observed_at`` the policy can produce."""
        return self.latency + self.max_late_delay + self.max_duplicate_delay

    def describe(self) -> dict[str, object]:
        data = asdict(self)
        data["channels"] = list(self.channels)
        for name in ("latency", "max_late_delay", "max_duplicate_delay"):
            data[name] = data[name].total_seconds()
        return data


def telemetry_model() -> dict[str, object]:
    """The versioned synthetic parameters the values are derived from."""
    return {
        "version": TELEMETRY_MODEL_VERSION, "channels": dict(CHANNEL_UNITS),
        "consumption_l_per_100km": dict(CONSUMPTION_L_PER_100KM),
        "fuel_at_departure": describe(FUEL_AT_DEPARTURE),
    }


def fingerprint(policy: TelemetryPolicy) -> str:
    """SHA-256 of the canonical JSON of the telemetry model and ``policy``."""
    payload = {"model": telemetry_model(), "policy": policy.describe()}
    return hashlib.sha256(encode_row(payload).encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class TelemetryObservation:
    """One delivered telemetry record.

    ``observation_id`` recomputes from ``(vehicle_id, channel, ordinal)``; a
    redelivery (``delivery`` 1) keeps it. ``trip_id`` and ``assignment_id`` are
    *derived* columns (specification 6.4): the trip whose interval contains
    ``observed_at``, and its assignment. The device does not report them.
    """

    observation_id: str
    tenant_id: str
    vehicle_id: str
    channel: str
    ordinal: int
    observed_at: datetime
    ingested_at: datetime
    value: float
    trip_id: str
    assignment_id: str
    counter_epoch: int = 0
    delivery: int = 0
    flags: tuple[str, ...] = ()

    def as_row(self) -> dict[str, Any]:
        """A JSON-ready row: instants in ISO 8601, flags as a list."""
        row = {name: getattr(self, name) for name in self.__slots__}
        row["observed_at"] = self.observed_at.isoformat()
        row["ingested_at"] = self.ingested_at.isoformat()
        row["flags"] = list(self.flags)
        return row


@dataclass(frozen=True)
class VehicleHistory:
    """One vehicle and its trips by ordinal: the whole input of its telemetry.

    Built from persisted entities by ``vehicle_histories``, whichever process wrote
    them (a #769 scenario, a workload run), or directly for a synthetic history.
    """

    vehicle: FleetVehicle
    trips: tuple[FleetTrip, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        vehicle = as_fleet_entity(self.vehicle)
        if not isinstance(vehicle, FleetVehicle):
            raise TelemetryError(f"{vehicle.entity_type} {vehicle.id} is not a vehicle")
        object.__setattr__(self, "vehicle", vehicle)
        ordered = tuple(sorted(self.trips, key=lambda trip: trip.ordinal))
        object.__setattr__(self, "trips", ordered)
        foreign = [trip.id for trip in ordered if trip.vehicle_id != vehicle.id]
        if foreign:
            raise TelemetryError(f"trips {foreign} are not trips of vehicle {vehicle.id}")


def vehicle_histories(persistence: Any, tenant: str) -> Iterator[VehicleHistory]:
    """The persisted vehicles of ``tenant`` with their trips, by vehicle ordinal."""
    by_vehicle: dict[str, list[FleetTrip]] = {}
    for trip in trips(persistence, tenant):
        by_vehicle.setdefault(trip.vehicle_id, []).append(trip)
    for vehicle in tenant_entities(persistence, tenant, "fleet_vehicle"):
        yield VehicleHistory(vehicle, tuple(by_vehicle.get(vehicle.id, ())))  # type: ignore[arg-type]
