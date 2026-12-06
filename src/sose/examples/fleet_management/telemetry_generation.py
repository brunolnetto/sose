"""Streaming generation of Fleet telemetry from trip histories (#774).

``generate_telemetry`` is a generator: it holds one vehicle's state at a time (one
per vehicle with ``order="ingested"``, plus the records a delivery delay holds back)
and never the whole dataset, so a caller writes millions of records in batches
(``itertools.batched``) without materialising them.

Sampling (``telemetry.md``, section 3). For each trip of a vehicle that departed,
by ordinal, the device samples at ``departed_at`` and then after each gap
``quantities.telemetry_interval(source, vehicle, ordinal, sample_interval)`` while
the instant is before the trip's end: ``arrived_at``, or the window ``end`` for an
open trip. The sample ordinal counts over the vehicle, across its trips. A sample
inside an interruption reports ignition off and speed 0. Samples before the window
``start`` are drawn and advance the device (its counter resets) but are not emitted,
so generating ``[a, b)`` and ``[b, c)`` gives exactly the records of ``[a, c)``.

Values. The trip moves at its #773 average speed (``trip_quantities``) during its
activity intervals; position is the distance since departure, the odometer the
vehicle's ``initial_odometer_km`` plus every earlier trip's distance plus the
position, the fuel level a drawn level at departure less the class's consumption.

Every draw goes through the ``CounterRandomSource`` on the ``telemetry`` stream (and
the ``trip`` stream for the trip's speed), keyed by the vehicle or the trip and the
sample ordinal: a value never depends on generation order or on another vehicle.
"""

from __future__ import annotations

import heapq
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import pairwise
from typing import Any

from sose.core.randomness import CounterRandomSource

from . import identity
from .config import FleetDatasetConfig
from .quantities import DEFAULT_MODEL, QuantityModel, telemetry_interval, trip_quantities
from .telemetry import (
    CHANNELS,
    CONSUMPTION_L_PER_100KM,
    FUEL_AT_DEPARTURE,
    STREAM,
    TelemetryError,
    TelemetryObservation,
    TelemetryPolicy,
    VehicleHistory,
    vehicle_histories,
)
from .trip import FleetTrip

DEFAULT_POLICY = TelemetryPolicy()
_MICROSECOND = timedelta(microseconds=1)
_CHANNEL_INDEX = {channel: index for index, channel in enumerate(CHANNELS)}


@dataclass(frozen=True, slots=True)
class _TripPlan:
    """The parts of one departed trip that its samples need, parsed once."""

    trip_id: str
    assignment_id: str
    departed_at: datetime
    arrived_at: datetime | None
    moving: tuple[tuple[datetime, datetime | None], ...]
    speed_kmh: float
    fuel_at_departure: float

    def moving_hours(self, at: datetime) -> float:
        """Hours of movement in ``[departed_at, at)``."""
        seconds = 0.0
        for start, end in self.moving:
            stop = at if end is None else min(end, at)
            if stop > start:
                seconds += (stop - start).total_seconds()
        return seconds / 3600

    def is_moving(self, at: datetime) -> bool:
        return any(start <= at and (end is None or at < end) for start, end in self.moving)


@dataclass(frozen=True, slots=True)
class Sample:
    """One sampling instant of a vehicle, before the delivery policy."""

    ordinal: int
    observed_at: datetime
    trip: _TripPlan
    moving: bool
    position_km: float
    odometer_km: float


def _plan(source: CounterRandomSource, trip: FleetTrip, vehicle_class: str,
          model: QuantityModel) -> _TripPlan | None:
    interval = trip.interval
    if interval is None:
        return None
    speed = trip_quantities(source, trip.id, vehicle_class, model).average_speed_kmh
    fuel = FUEL_AT_DEPARTURE.quantile(source.uniform(
        stream=STREAM, entity_id=trip.id, mechanism="fuel_at_departure"))
    moving = tuple((item.start, item.end) for item in trip.activity_intervals)
    return _TripPlan(trip.id, trip.assignment_id, interval.start, interval.end, moving,
                     speed, fuel)


def _plans(source: CounterRandomSource, history: VehicleHistory, model: QuantityModel
           ) -> list[_TripPlan]:
    """The departed trips of a vehicle by departure; refuse overlapping trips (FLEET-X3)."""
    vehicle_class = history.vehicle.vehicle_class
    plans = sorted((plan for trip in history.trips
                    if (plan := _plan(source, trip, vehicle_class, model)) is not None),
                   key=lambda plan: plan.departed_at)
    for before, after in pairwise(plans):
        if before.arrived_at is None or after.departed_at < before.arrived_at:
            raise TelemetryError(f"trips {before.trip_id} and {after.trip_id} of vehicle "
                                 f"{history.vehicle.id} overlap (FLEET-X3)")
    return plans


def vehicle_samples(source: CounterRandomSource, history: VehicleHistory, *,
                    sample_interval: timedelta, end: datetime,
                    model: QuantityModel = DEFAULT_MODEL) -> Iterator[Sample]:
    """The sampling instants of one vehicle before ``end``, in order."""
    vehicle = history.vehicle
    odometer, ordinal = float(vehicle.attributes["initial_odometer_km"]), 0
    for plan in _plans(source, history, model):
        if plan.departed_at >= end:
            return
        stop = end if plan.arrived_at is None else min(plan.arrived_at, end)
        at = plan.departed_at
        while at < stop:
            position = plan.speed_kmh * plan.moving_hours(at)
            yield Sample(ordinal, at, plan, plan.is_moving(at), position, odometer + position)
            at += telemetry_interval(source, vehicle.id, ordinal, sample_interval, model)
            ordinal += 1
        odometer += plan.speed_kmh * plan.moving_hours(stop)


class _Device:
    """The delivery policy applied to one vehicle's samples, in sampling order."""

    def __init__(self, source: CounterRandomSource, history: VehicleHistory,
                 policy: TelemetryPolicy) -> None:
        vehicle = history.vehicle
        self.source, self.policy = source, policy
        self.vehicle, self.tenant = vehicle.id, vehicle.tenant_id
        self.capacity = vehicle.tank_capacity_l
        self.consumption = CONSUMPTION_L_PER_100KM[vehicle.vehicle_class]
        self.counter_base, self.epoch = 0.0, 0
        self.ids = {channel: identity.telemetry_observation_ids(vehicle.id, channel)
                    for channel in policy.channels}

    def _hit(self, rate: float, mechanism: str, ordinal: int) -> bool:
        return rate > 0 and self.source.bernoulli(
            rate, stream=STREAM, entity_id=self.vehicle, mechanism=mechanism,
            draw_index=ordinal)

    def _extra(self, bound: timedelta, mechanism: str, ordinal: int) -> timedelta:
        u = self.source.uniform(stream=STREAM, entity_id=self.vehicle, mechanism=mechanism,
                                draw_index=ordinal)
        return max(_MICROSECOND, bound * u)

    def value(self, channel: str, sample: Sample) -> float:
        if channel == "position":
            return round(sample.position_km, 2)
        if channel == "odometer":
            return round(sample.odometer_km - self.counter_base, 1)
        if channel == "speed":
            return sample.trip.speed_kmh if sample.moving else 0.0
        if channel == "fuel_level":
            used = self.consumption * sample.position_km / 100 / self.capacity
            return round(max(0.0, sample.trip.fuel_at_departure - used), 3)
        return 1.0 if sample.moving else 0.0

    def advance(self, sample: Sample) -> bool:
        """Apply the device's own state change at ``sample``: a counter reset.

        Called for every sample, also one before the window or in a gap, so the
        counter of a sample never depends on the window it is generated in."""
        reset = self._hit(self.policy.counter_reset_rate, "counter_reset", sample.ordinal)
        if reset:
            self.counter_base, self.epoch = sample.odometer_km, self.epoch + 1
        return reset

    def deliver(self, sample: Sample, reset: bool) -> Iterator[TelemetryObservation]:
        """The records of one sample: none for a gap, two for a duplicated channel."""
        policy, ordinal = self.policy, sample.ordinal
        if self._hit(policy.gap_rate, "gap", ordinal):
            return
        ingested, flags = sample.observed_at + policy.latency, ()
        if self._hit(policy.late_rate, "late", ordinal):
            ingested += self._extra(policy.max_late_delay, "late_delay", ordinal)
            flags = ("late",)
        for channel in policy.channels:
            own = (*flags, "counter_reset") if reset and channel == "odometer" else flags
            record = TelemetryObservation(
                self.ids[channel](ordinal), self.tenant,
                self.vehicle, channel, ordinal, sample.observed_at, ingested,
                self.value(channel, sample), sample.trip.trip_id, sample.trip.assignment_id,
                self.epoch, 0, own)
            yield record
            if self._hit(policy.duplicate_rate, f"duplicate:{channel}", ordinal):
                delay = self._extra(policy.max_duplicate_delay, f"duplicate_delay:{channel}",
                                    ordinal)
                yield TelemetryObservation(
                    record.observation_id, self.tenant, self.vehicle, channel, ordinal,
                    sample.observed_at, ingested + delay, record.value, record.trip_id,
                    record.assignment_id, self.epoch, 1, (*own, "duplicate"))


def ingestion_key(record: TelemetryObservation) -> tuple[Any, ...]:
    """The total delivery order of ``order="ingested"``."""
    return (record.ingested_at, record.vehicle_id, record.ordinal,
            _CHANNEL_INDEX[record.channel], record.delivery)


def _by_ingestion(records: Iterable[TelemetryObservation], latency: timedelta
                  ) -> Iterator[TelemetryObservation]:
    """Reorder one vehicle's records, produced by ``observed_at``, by ``ingested_at``.

    A record is ingested at least ``latency`` after it was observed, so once a record
    observed at ``t`` is produced, every held record ingested before ``t + latency``
    is final: memory is bounded by the policy's delays, not by the stream.
    """
    held: list[tuple[tuple[Any, ...], TelemetryObservation]] = []
    for record in records:
        horizon = record.observed_at + latency
        while held and held[0][0][0] < horizon:
            yield heapq.heappop(held)[1]
        heapq.heappush(held, (ingestion_key(record), record))
    while held:
        yield heapq.heappop(held)[1]


def _vehicle_stream(source: CounterRandomSource, history: VehicleHistory,
                    policy: TelemetryPolicy, window: dict[str, Any]
                    ) -> Iterator[TelemetryObservation]:
    device, start = _Device(source, history, policy), window["start"]
    for sample in vehicle_samples(source, history, sample_interval=window["sample_interval"],
                                  end=window["end"], model=window["model"]):
        reset = device.advance(sample)
        if sample.observed_at >= start:
            yield from device.deliver(sample, reset)


def generate_telemetry(source: CounterRandomSource, histories: Iterable[VehicleHistory], *,
                       sample_interval: timedelta, start: datetime, end: datetime,
                       policy: TelemetryPolicy = DEFAULT_POLICY,
                       model: QuantityModel = DEFAULT_MODEL) -> Iterator[TelemetryObservation]:
    """Stream the telemetry of ``histories`` observed in ``[start, end)``.

    ``end`` is the cut: an open trip reports until it. With ``order="vehicle"`` the
    records come vehicle by vehicle, by ordinal, channel and delivery; with
    ``order="ingested"`` all vehicles are merged by ``ingestion_key``.
    """
    if sample_interval <= timedelta(0):
        raise TelemetryError("sample_interval must be > 0")
    if end < start:
        raise TelemetryError("the window end must not be before its start")
    window = {"sample_interval": sample_interval, "start": start, "end": end, "model": model}
    streams = (_vehicle_stream(source, history, policy, window) for history in histories)
    if policy.order == "vehicle":
        for stream in streams:
            yield from stream
        return
    yield from heapq.merge(*(_by_ingestion(stream, policy.latency) for stream in streams),
                           key=ingestion_key)


def _cut(config: FleetDatasetConfig, until: datetime | None) -> datetime:
    """The window end of a dataset's telemetry: ``min(end_at, until)``, not before start."""
    return config.end_at if until is None else max(config.start_at, min(config.end_at, until))


def config_telemetry(config: FleetDatasetConfig, histories: Iterable[VehicleHistory], *,
                     policy: TelemetryPolicy = DEFAULT_POLICY, until: datetime | None = None,
                     model: QuantityModel = DEFAULT_MODEL) -> Iterator[TelemetryObservation]:
    """The telemetry of a dataset: its seed, ``sample_interval`` and horizon.

    ``until`` is the cut of the history (the clock of the run that wrote it); the
    window is ``[start_at, min(end_at, until))``.
    """
    return generate_telemetry(CounterRandomSource(config.seed), histories,
                              sample_interval=config.telemetry.sample_interval,
                              start=config.start_at, end=_cut(config, until), policy=policy,
                              model=model)


def persisted_telemetry(persistence: Any, tenant: str, config: FleetDatasetConfig, *,
                        until: datetime, policy: TelemetryPolicy = DEFAULT_POLICY,
                        model: QuantityModel = DEFAULT_MODEL) -> Iterator[TelemetryObservation]:
    """The telemetry of the trips ``persistence`` holds for ``tenant``, cut at ``until``."""
    return config_telemetry(config, vehicle_histories(persistence, tenant), policy=policy,
                            until=until, model=model)


def engine_telemetry(engine: Any, tenant: str, config: FleetDatasetConfig, *,
                     until: datetime, policy: TelemetryPolicy = DEFAULT_POLICY,
                     model: QuantityModel = DEFAULT_MODEL) -> Iterator[TelemetryObservation]:
    """The telemetry of the trips an engine's store holds for ``tenant``, drawn from the
    engine's own ``CounterRandomSource`` (``engine.context.random``).

    The run that wrote the trips drew their speed and duration from that source, so
    the telemetry's speed is the speed that set each trip's duration (``telemetry.md``,
    section 9). The window is the dataset's, cut at ``until``.
    """
    return generate_telemetry(engine.context.random, vehicle_histories(engine.persistence, tenant),
                              sample_interval=config.telemetry.sample_interval,
                              start=config.start_at, end=_cut(config, until), policy=policy,
                              model=model)
