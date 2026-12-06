"""Fleet telemetry (#774): sampling, values, delivery policy, identity and streaming.

The histories are synthetic ``FleetTrip`` records checked by ``validate_trip``, so
each test states the exact trip intervals it relies on. Intervals are chosen so that
a plausible bug gives another result: a trip of a whole number of sample intervals
(an inclusive end adds a sample), an interruption shorter than a sample interval (an
odometer that ignores it is off), two vehicles with identical trips (a stream keyed
without the vehicle repeats).
"""

from __future__ import annotations

import itertools
import math
import tracemalloc
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from sose.core.randomness import CounterRandomSource
from sose.domain.entity import Entity
from sose.examples.fleet_management import identity
from sose.examples.fleet_management import telemetry as t
from sose.examples.fleet_management import telemetry_generation as g
from sose.examples.fleet_management.distributions import Fixed
from sose.examples.fleet_management.entities import FleetVehicle
from sose.examples.fleet_management.factories import build_entities, fixture_population
from sose.examples.fleet_management.quantities import ANY, DEFAULT_MODEL, trip_quantities
from sose.examples.fleet_management.trip import FleetTrip, validate_trip
from sose.export import encode_row

ROOT = Path(__file__).parents[5]
DOC = ROOT / "docs/examples/fleet-management/telemetry.md"
T0 = datetime(2026, 1, 5, tzinfo=UTC)
MIN = timedelta(minutes=1)
INTERVAL = 15 * MIN
# Every gap exactly ``sample_interval``: sample counts become arithmetic.
EXACT = DEFAULT_MODEL.with_distribution("telemetry_interval_factor", ANY, Fixed(1.0), "exact")
SOURCE = CounterRandomSource(11)
_CONFIG, _POPULATION = fixture_population(5, tenants=1, vehicles_per_fleet=6)
VEHICLES = tuple(entity for entity in build_entities(_POPULATION, _CONFIG.start_at)
                 if isinstance(entity, FleetVehicle))


def at(minutes: float) -> datetime:
    return T0 + timedelta(minutes=minutes)


def make_trip(vehicle: FleetVehicle, ordinal: int, depart: float | None,
              arrive: float | None = None, pauses: tuple[tuple[float, float | None], ...] = (),
              state: str | None = None) -> FleetTrip:
    """A valid trip; times in minutes after ``T0``."""
    if state is None:
        open_pause = any(end is None for _, end in pauses)
        state = ({(True, False): "completed", (True, True): "aborted",
                  (False, False): "in_progress", (False, True): "interrupted"}
                 [(arrive is not None, open_pause)])
    iso = lambda value: None if value is None else at(value).isoformat()
    trip = FleetTrip(
        id=identity.trip_id(vehicle.id, ordinal), state=state,
        attributes={"tenant_id": vehicle.tenant_id, "ordinal": ordinal,
                    "vehicle_id": vehicle.id, "assignment_id": f"assignment-{ordinal}",
                    "origin_label": "depot", "destination_label": "site",
                    "departed_at": iso(depart), "arrived_at": iso(arrive),
                    "interruptions": [[iso(a), iso(b)] for a, b in pauses]})
    return validate_trip(trip)


def history(vehicle: FleetVehicle, *trips: tuple) -> t.VehicleHistory:
    return t.VehicleHistory(vehicle, tuple(make_trip(vehicle, i, *spec)
                                           for i, spec in enumerate(trips)))


def generate(histories, *, start: float = 0, end: float = 24 * 60, interval=INTERVAL,
             policy: t.TelemetryPolicy = g.DEFAULT_POLICY, model=EXACT, source=SOURCE):
    return list(g.generate_telemetry(source, histories, sample_interval=interval,
                                     start=at(start), end=at(end), policy=policy, model=model))


def channel(records, name: str) -> list[t.TelemetryObservation]:
    return [record for record in records if record.channel == name]


def km(speed: float, minutes: float) -> float:
    """Distance in ``minutes`` at ``speed``, computed as the generator does."""
    return speed * (minutes * 60 / 3600)


def speed_of(trip_id: str, vehicle: FleetVehicle, model=EXACT) -> float:
    return trip_quantities(SOURCE, trip_id, vehicle.vehicle_class, model).average_speed_kmh


# --- identity --------------------------------------------------------------------------


def test_observation_identity_recipe_and_fast_path_agree() -> None:
    vehicle = VEHICLES[0].id
    for name in t.CHANNELS:
        make = identity.telemetry_observation_ids(vehicle, name)
        for ordinal in (0, 1, 9, 10, 12_345):
            assert make(ordinal) == identity.telemetry_observation_id(vehicle, name, ordinal)
    ids = {identity.telemetry_observation_id(v.id, name, k)
           for v in VEHICLES[:2] for name in t.CHANNELS for k in range(3)}
    assert len(ids) == 2 * len(t.CHANNELS) * 3


@pytest.mark.parametrize("call", [
    lambda: identity.telemetry_observation_id("v", "", 0),
    lambda: identity.telemetry_observation_id("v", "speed", -1),
    lambda: identity.telemetry_observation_ids("v", ""),
    lambda: identity.telemetry_observation_ids("v", "speed")(-1),
])
def test_observation_identity_rejects_bad_parts(call) -> None:
    with pytest.raises(ValueError):
        call()


def test_records_carry_their_recomputable_identity() -> None:
    records = generate([history(VEHICLES[0], (0, 40))])
    for record in records:
        assert record.observation_id == identity.telemetry_observation_id(
            record.vehicle_id, record.channel, record.ordinal)
        assert record.tenant_id == VEHICLES[0].tenant_id


# --- sampling: count, window, causality ------------------------------------------------


@pytest.mark.parametrize(("minutes", "samples"), [(15, 1), (59, 4), (60, 4), (61, 5)])
def test_samples_per_trip_are_the_instants_before_arrival(minutes: int, samples: int) -> None:
    # A trip of exactly 60 minutes has samples at 0, 15, 30 and 45: the arrival
    # instant is outside the half-open interval.
    records = generate([history(VEHICLES[0], (100, 100 + minutes))])
    assert len(records) == samples * len(t.CHANNELS)
    assert [r.observed_at for r in channel(records, "speed")] == [
        at(100 + 15 * k) for k in range(samples)]


def test_volume_is_the_sum_over_trips_vehicles_and_channels() -> None:
    durations = ((0, 61), (90, 120), (300, 301))
    histories = [history(vehicle, *durations) for vehicle in VEHICLES[:4]]
    per_vehicle = sum(math.ceil((end - start) / 15) for start, end in durations)
    assert per_vehicle == 5 + 2 + 1
    assert len(generate(histories)) == 4 * per_vehicle * len(t.CHANNELS)
    # Halving the interval doubles the samples of these trips (30 and 300 min windows).
    halved = generate([history(VEHICLES[0], (0, 30), (60, 360))], interval=INTERVAL / 2)
    assert len(channel(halved, "speed")) == 4 + 40


def test_samples_lie_inside_a_trip_interval_and_never_between_trips() -> None:
    vehicle = VEHICLES[0]
    hist = history(vehicle, (10, 70), (200, 260, ((220, 240),)), (400, 430))
    records = generate([hist], model=DEFAULT_MODEL)
    windows = {trip.id: trip.interval for trip in hist.trips}
    assignments = {trip.id: trip.assignment_id for trip in hist.trips}
    assert records
    for record in records:
        window = windows[record.trip_id]
        assert window.contains(record.observed_at)
        assert record.assignment_id == assignments[record.trip_id]
    assert not [r for r in records if at(70) <= r.observed_at < at(200)]


def test_trips_that_never_departed_report_nothing() -> None:
    vehicle = VEHICLES[0]
    trips = (make_trip(vehicle, 0, None, state="planned"),
             make_trip(vehicle, 1, None, state="cancelled"), make_trip(vehicle, 2, 30, 60))
    records = generate([t.VehicleHistory(vehicle, trips)])
    assert {r.trip_id for r in records} == {trips[2].id}
    assert [r.ordinal for r in channel(records, "speed")] == [0, 1]
    assert generate([t.VehicleHistory(VEHICLES[1])]) == []


def test_ordinals_continue_across_trips_and_event_time_strictly_increases() -> None:
    records = generate([history(VEHICLES[0], (0, 50), (60, 100), (500, 560))],
                       model=DEFAULT_MODEL)
    per_channel = defaultdict(list)
    for record in records:
        per_channel[record.channel].append(record)
    for name, items in per_channel.items():
        assert [r.ordinal for r in items] == list(range(len(items))), name
        times = [r.observed_at for r in items]
        assert all(a < b for a, b in itertools.pairwise(times)), name  # FLEET-T5
    first_of_trips = {r.trip_id: r.observed_at for r in reversed(per_channel["speed"])}
    assert sorted(first_of_trips.values()) == [at(0), at(60), at(500)]


def test_trips_are_sampled_by_departure_even_when_listed_out_of_order() -> None:
    vehicle = VEHICLES[0]
    late, early = make_trip(vehicle, 0, 300, 330), make_trip(vehicle, 1, 0, 30)
    records = channel(generate([t.VehicleHistory(vehicle, (late, early))]), "speed")
    assert [(r.trip_id, r.ordinal) for r in records] == [
        (early.id, 0), (early.id, 1), (late.id, 2), (late.id, 3)]


def test_overlapping_trips_are_refused() -> None:
    vehicle = VEHICLES[0]
    for second in ((30, 90), (0, 10)):
        trips = (make_trip(vehicle, 0, 0, 60), make_trip(vehicle, 1, *second))
        with pytest.raises(t.TelemetryError, match="overlap"):
            generate([t.VehicleHistory(vehicle, trips)])
    trips = (make_trip(vehicle, 0, 0), make_trip(vehicle, 1, 100, 130))
    with pytest.raises(t.TelemetryError, match="overlap"):
        generate([t.VehicleHistory(vehicle, trips)])


def test_an_open_trip_reports_until_the_cut_only() -> None:
    hist = history(VEHICLES[0], (0, None))
    assert len(channel(generate([hist], end=60), "speed")) == 4
    assert len(channel(generate([hist], end=61), "speed")) == 5
    assert generate([hist], start=0, end=0) == []


def test_windows_partition_the_records_exactly() -> None:
    hists = [history(v, (5, 200, ((50, 52),)), (230, 400)) for v in VEHICLES[:3]]
    policy = t.TelemetryPolicy(gap_rate=0.2, late_rate=0.3, max_late_delay=30 * MIN,
                               duplicate_rate=0.1, max_duplicate_delay=MIN,
                               counter_reset_rate=0.05)
    whole = generate(hists, policy=policy, model=DEFAULT_MODEL)
    parts = [r for a, b in ((0, 100), (100, 237), (237, 24 * 60))
             for r in generate(hists, start=a, end=b, policy=policy, model=DEFAULT_MODEL)]
    assert sorted(parts, key=g.ingestion_key) == sorted(whole, key=g.ingestion_key)
    assert len(whole) > 100


# --- values ----------------------------------------------------------------------------


def test_odometer_counts_earlier_trips_and_only_moving_time() -> None:
    # Trip 0 moves 0-10 and 12-30 (a 2-minute stop shorter than one interval); trip 1
    # departs at 100. Its first odometer reading is the initial odometer plus 28
    # minutes of trip 0 at trip 0's speed, not 30.
    vehicle = VEHICLES[0]
    hist = history(vehicle, (0, 30, ((10, 12),)), (100, 130))
    speed = speed_of(hist.trips[0].id, vehicle)
    odometer = {(r.trip_id, r.ordinal): r.value for r in channel(generate([hist]), "odometer")}
    initial = vehicle.attributes["initial_odometer_km"]
    assert odometer[(hist.trips[0].id, 0)] == initial
    assert odometer[(hist.trips[0].id, 1)] == round(initial + km(speed, 13), 1)
    assert odometer[(hist.trips[1].id, 2)] == round(initial + km(speed, 28), 1)
    values = list(odometer.values())
    assert values == sorted(values)  # FLEET-P2


def test_interruption_turns_ignition_off_and_freezes_position() -> None:
    vehicle = VEHICLES[1]
    hist = history(vehicle, (0, 120, ((30, 75),)))
    speed = speed_of(hist.trips[0].id, vehicle)
    by = defaultdict(dict)
    for record in generate([hist]):
        by[record.channel][record.observed_at] = record.value
    for minute in (0, 15, 75, 90, 105):
        assert by["ignition"][at(minute)] == 1.0
        assert by["speed"][at(minute)] == speed
    for minute in (30, 45, 60):
        assert by["ignition"][at(minute)] == 0.0
        assert by["speed"][at(minute)] == 0.0
        assert by["position"][at(minute)] == round(km(speed, 30), 2)
    assert by["position"][at(90)] == round(km(speed, 45), 2)
    assert by["position"][at(0)] == 0.0


def test_aborted_trip_reports_its_open_interruption_with_ignition_off() -> None:
    hist = history(VEHICLES[0], (0, 60, ((20, None),)))
    ignition = {r.observed_at: r.value for r in channel(generate([hist]), "ignition")}
    assert ignition == {at(0): 1.0, at(15): 1.0, at(30): 0.0, at(45): 0.0}


def test_fuel_level_falls_with_distance_and_restarts_with_each_trip() -> None:
    vehicle = VEHICLES[2]
    hist = history(vehicle, (0, 300), (400, 460))
    fuel = channel(generate([hist]), "fuel_level")
    first = [r.value for r in fuel if r.trip_id == hist.trips[0].id]
    assert first == sorted(first, reverse=True) and first[0] > first[-1]
    assert all(0.0 <= r.value <= 1.0 for r in fuel)
    level = t.FUEL_AT_DEPARTURE.quantile(SOURCE.uniform(
        stream=t.STREAM, entity_id=hist.trips[1].id, mechanism="fuel_at_departure"))
    assert next(r.value for r in fuel if r.trip_id == hist.trips[1].id) == round(level, 3)
    speed = speed_of(hist.trips[0].id, vehicle)
    used = t.CONSUMPTION_L_PER_100KM[vehicle.vehicle_class] * speed * 1 / 100
    start = round(t.FUEL_AT_DEPARTURE.quantile(SOURCE.uniform(
        stream=t.STREAM, entity_id=hist.trips[0].id, mechanism="fuel_at_departure")), 3)
    assert first[4] == round(max(0.0, start - used / vehicle.tank_capacity_l), 3)


def test_channel_subset_reports_only_those_channels() -> None:
    policy = t.TelemetryPolicy(channels=("odometer", "speed"))
    records = generate([history(VEHICLES[0], (0, 60))], policy=policy)
    assert Counter(r.channel for r in records) == {"odometer": 4, "speed": 4}


# --- determinism -----------------------------------------------------------------------


def test_same_seed_same_records_other_seed_other_records() -> None:
    hists = [history(v, (0, 240)) for v in VEHICLES[:2]]
    first = generate(hists, model=DEFAULT_MODEL)
    assert generate(hists, model=DEFAULT_MODEL) == first
    other = generate(hists, model=DEFAULT_MODEL, source=CounterRandomSource(12))
    assert [r.observed_at for r in other] != [r.observed_at for r in first]


def test_vehicles_with_identical_trips_draw_independent_streams() -> None:
    a, b = VEHICLES[0], VEHICLES[3]
    plain = t.TelemetryPolicy(channels=("speed",))
    records = generate([history(a, (0, 600)), history(b, (0, 600))], model=DEFAULT_MODEL,
                       policy=plain)
    times = defaultdict(list)
    for record in records:
        times[record.vehicle_id].append(record.observed_at)
    assert times[a.id][0] == times[b.id][0] == at(0)
    assert times[a.id][1:] != times[b.id][1:]
    gaps = t.TelemetryPolicy(channels=("speed",), gap_rate=0.5)
    kept = defaultdict(set)
    for record in generate([history(a, (0, 600)), history(b, (0, 600))], policy=gaps):
        kept[record.vehicle_id].add(record.ordinal)
    assert kept[a.id] != kept[b.id]


def test_the_vehicle_order_of_histories_does_not_change_any_record() -> None:
    hists = [history(v, (0, 200)) for v in VEHICLES[:3]]
    policy = t.TelemetryPolicy(gap_rate=0.2, counter_reset_rate=0.1)
    forward = generate(hists, policy=policy, model=DEFAULT_MODEL)
    backward = generate(hists[::-1], policy=policy, model=DEFAULT_MODEL)
    assert sorted(backward, key=g.ingestion_key) == sorted(forward, key=g.ingestion_key)


# --- delivery policy -------------------------------------------------------------------


def test_default_policy_delivers_every_sample_once_on_time_in_order() -> None:
    records = generate([history(VEHICLES[0], (0, 100))], model=DEFAULT_MODEL)
    assert all(r.ingested_at == r.observed_at and not r.flags and r.delivery == 0
               and r.counter_epoch == 0 for r in records)
    assert len({r.observation_id for r in records}) == len(records)


def test_gaps_drop_whole_samples_exactly_where_the_gap_draw_says() -> None:
    vehicle = VEHICLES[0]
    policy = t.TelemetryPolicy(gap_rate=0.3)
    records = generate([history(vehicle, (0, 600))], policy=policy)
    kept = Counter(r.ordinal for r in records)
    assert set(kept.values()) == {len(t.CHANNELS)}  # a gap drops every channel
    dropped = {k for k in range(40) if SOURCE.bernoulli(
        0.3, stream=t.STREAM, entity_id=vehicle.id, mechanism="gap", draw_index=k)}
    assert 0 < len(dropped) < 40
    assert set(range(40)) - set(kept) == dropped


def test_latency_shifts_ingestion_and_late_samples_are_flagged_and_bounded() -> None:
    latency, bound = timedelta(seconds=5), 20 * MIN
    policy = t.TelemetryPolicy(latency=latency, late_rate=0.4, max_late_delay=bound)
    records = generate([history(VEHICLES[0], (0, 600))], policy=policy)
    late = [r for r in records if "late" in r.flags]
    assert 0 < len(late) < len(records)
    for record in records:
        lag = record.ingested_at - record.observed_at
        if "late" in record.flags:
            assert latency < lag <= latency + bound
        else:
            assert lag == latency
    late_ordinals = {r.ordinal for r in late}
    assert all({r.channel for r in late if r.ordinal == k} == set(t.CHANNELS)
               for k in late_ordinals)


def test_duplicates_repeat_the_record_later_under_the_same_identity() -> None:
    policy = t.TelemetryPolicy(duplicate_rate=0.25, max_duplicate_delay=2 * MIN)
    base = generate([history(VEHICLES[0], (0, 600))])
    records = generate([history(VEHICLES[0], (0, 600))], policy=policy)
    originals = [r for r in records if r.delivery == 0]
    copies = [r for r in records if r.delivery == 1]
    assert originals == base
    assert 0 < len(copies) < len(base)
    by_id = {r.observation_id: r for r in originals}
    for copy in copies:
        original = by_id[copy.observation_id]
        assert copy.flags == ("duplicate",) and copy.value == original.value
        assert original.ingested_at < copy.ingested_at <= original.ingested_at + 2 * MIN
    # Each channel draws its own duplicate: not always all channels of a sample.
    assert {len({c.channel for c in copies if c.ordinal == k})
            for k in {c.ordinal for c in copies}} != {len(t.CHANNELS)}


def test_counter_resets_restart_the_odometer_at_zero_and_are_traceable() -> None:
    policy = t.TelemetryPolicy(counter_reset_rate=0.15)
    hist = history(VEHICLES[0], (0, 600), (700, 900))
    odometer = channel(generate([hist], policy=policy), "odometer")
    resets = [r for r in odometer if "counter_reset" in r.flags]
    assert len(resets) >= 2
    for record in resets:
        assert record.value == 0.0
    for before, after in itertools.pairwise(odometer):
        if "counter_reset" in after.flags:
            assert after.counter_epoch == before.counter_epoch + 1
        else:
            assert after.counter_epoch == before.counter_epoch
            assert after.value >= before.value
    others = [r for r in generate([hist], policy=policy) if r.channel != "odometer"]
    assert not any("counter_reset" in r.flags for r in others)


def test_a_reset_during_a_gap_still_shows_in_the_epoch() -> None:
    vehicle = VEHICLES[0]
    policy = t.TelemetryPolicy(gap_rate=0.5, counter_reset_rate=0.5, channels=("odometer",))
    records = generate([history(vehicle, (0, 900))], policy=policy)

    def hit(mechanism: str, k: int) -> bool:
        return SOURCE.bernoulli(0.5, stream=t.STREAM, entity_id=vehicle.id,
                                mechanism=mechanism, draw_index=k)

    epochs = {r.ordinal: r.counter_epoch for r in records}
    for k, epoch in epochs.items():
        assert epoch == sum(hit("counter_reset", j) for j in range(k + 1))
    assert any(hit("gap", k) and hit("counter_reset", k) for k in range(60))


def test_ingestion_order_merges_vehicles_and_exposes_disorder() -> None:
    hists = [history(v, (0, 300), (320, 500)) for v in VEHICLES[:3]]
    policy = t.TelemetryPolicy(late_rate=0.3, max_late_delay=45 * MIN,
                               duplicate_rate=0.1, max_duplicate_delay=5 * MIN,
                               latency=timedelta(seconds=2))
    by_vehicle = generate(hists, policy=policy, model=DEFAULT_MODEL)
    ordered = t.TelemetryPolicy(**{**policy.__dict__, "order": "ingested"})
    by_ingestion = generate(hists, policy=ordered, model=DEFAULT_MODEL)
    assert by_ingestion == sorted(by_vehicle, key=g.ingestion_key)
    observed = [r.observed_at for r in by_ingestion if r.vehicle_id == VEHICLES[0].id]
    assert observed != sorted(observed)  # late records arrive out of event order


def test_ingestion_reordering_is_streaming() -> None:
    vehicle = VEHICLES[0]

    def endless():
        for k in itertools.count():
            yield t.TelemetryObservation("id", "tenant", vehicle.id, "speed", k, at(k),
                                         at(k + (3 if k % 2 else 0)), 1.0, "trip", "a")

    first = list(itertools.islice(g._by_ingestion(endless(), timedelta(0)), 6))
    assert [r.ordinal for r in first] == [0, 2, 1, 4, 3, 6]


def test_generation_consumes_histories_lazily() -> None:
    def histories():
        yield history(VEHICLES[0], (0, 60))
        raise AssertionError("the second vehicle was read before it was needed")

    stream = g.generate_telemetry(SOURCE, histories(), sample_interval=INTERVAL, start=T0,
                                  end=at(600), model=EXACT)
    assert len(list(itertools.islice(stream, 20))) == 20


@pytest.mark.parametrize("order", t.ORDERS)
def test_memory_does_not_grow_with_the_number_of_samples(order: str) -> None:
    policy = t.TelemetryPolicy(channels=("odometer",), late_rate=0.2,
                               max_late_delay=10 * MIN, order=order)

    def peak(hours: int) -> int:
        hists = [history(VEHICLES[0], (0, hours * 60))]
        tracemalloc.start()
        try:
            count = sum(1 for _ in g.generate_telemetry(
                SOURCE, hists, sample_interval=MIN, start=T0, end=at(hours * 60),
                policy=policy, model=EXACT))
            return count, tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()

    small_count, small = peak(2)
    large_count, large = peak(48)
    assert (small_count, large_count) == (120, 2880)
    # Materialising the stream would grow about 24 times; a stream stays flat.
    assert large < 2 * small


# --- contract, validation, config ------------------------------------------------------


@pytest.mark.parametrize(("kwargs", "message"), [
    ({"channels": ()}, "channels"),
    ({"channels": ("speed", "speed")}, "channels"),
    ({"channels": ("altitude",)}, "channels"),
    ({"gap_rate": 1.5}, "gap_rate"),
    ({"late_rate": -0.1}, "late_rate"),
    ({"duplicate_rate": True}, "duplicate_rate"),
    ({"latency": -MIN}, "latency"),
    ({"late_rate": 0.1}, "max_late_delay"),
    ({"max_late_delay": -MIN}, "max_late_delay"),
    ({"duplicate_rate": 0.1}, "max_duplicate_delay"),
    ({"order": "random"}, "order"),
])
def test_policy_validation_names_the_bad_field(kwargs: dict, message: str) -> None:
    with pytest.raises(t.TelemetryError, match=message):
        t.TelemetryPolicy(**kwargs)


def test_policy_fingerprint_pins_every_parameter() -> None:
    base = t.TelemetryPolicy()
    assert t.fingerprint(base) == t.fingerprint(t.TelemetryPolicy(channels=list(t.CHANNELS)))
    changed = [t.TelemetryPolicy(gap_rate=0.1), t.TelemetryPolicy(latency=MIN),
               t.TelemetryPolicy(order="ingested"), t.TelemetryPolicy(channels=("speed",))]
    assert len({t.fingerprint(p) for p in [base, *changed]}) == 5
    assert base.horizon == timedelta(0)
    assert t.TelemetryPolicy(latency=MIN, late_rate=0.1, max_late_delay=MIN,
                             duplicate_rate=0.1, max_duplicate_delay=MIN).horizon == 3 * MIN
    assert t.telemetry_model()["version"] == t.TELEMETRY_MODEL_VERSION


def test_generation_rejects_a_bad_window_or_interval() -> None:
    hists = [history(VEHICLES[0], (0, 60))]
    with pytest.raises(t.TelemetryError, match="sample_interval"):
        generate(hists, interval=timedelta(0))
    with pytest.raises(t.TelemetryError, match="end"):
        generate(hists, start=10, end=5)


def test_history_input_is_checked() -> None:
    other = make_trip(VEHICLES[1], 0, 0, 10)
    with pytest.raises(t.TelemetryError, match="not trips of vehicle"):
        t.VehicleHistory(VEHICLES[0], (other,))
    tenant = Entity(id="x", entity_type="fleet_tenant", attributes={})
    with pytest.raises(t.TelemetryError, match="not a vehicle"):
        t.VehicleHistory(tenant)  # type: ignore[arg-type]
    plain = Entity(id=VEHICLES[0].id, entity_type="fleet_vehicle", state="available",
                   attributes=dict(VEHICLES[0].attributes))
    assert isinstance(t.VehicleHistory(plain).vehicle, FleetVehicle)  # type: ignore[arg-type]


def test_rows_are_json_ready() -> None:
    record = generate([history(VEHICLES[0], (0, 15))],
                      policy=t.TelemetryPolicy(late_rate=1.0, max_late_delay=MIN))[0]
    row = record.as_row()
    assert row["observed_at"] == at(0).isoformat() and row["flags"] == ["late"]
    assert set(row) == set(t.TelemetryObservation.__slots__)
    assert encode_row(row)


def test_config_telemetry_uses_the_dataset_seed_interval_and_horizon() -> None:
    config = _CONFIG
    start = config.start_at
    vehicle = VEHICLES[0]
    trip = make_trip(vehicle, 0, 0, None)
    hists = [t.VehicleHistory(vehicle, (trip,))]
    # The fixture's start is T0; an open trip reports until the cut.
    assert start == T0 and config.telemetry.sample_interval == INTERVAL
    cut = list(g.config_telemetry(config, hists, until=at(61), model=EXACT))
    assert len(channel(cut, "speed")) == 5
    full = list(g.config_telemetry(config, hists, model=EXACT))
    assert len(channel(full, "speed")) == 24 * 4
    assert list(g.config_telemetry(config, hists, until=at(-60))) == []
    assert full[:len(cut)] == list(g.generate_telemetry(
        CounterRandomSource(config.seed), hists, sample_interval=INTERVAL, start=T0,
        end=at(61), model=EXACT))


def test_document_states_the_contract() -> None:
    text = " ".join(DOC.read_text(encoding="utf-8").split())
    for needle in ("observed_at", "ingested_at", "sose.fleet.telemetry_observation",
                   *t.CHANNELS, *t.FLAGS, "gap_rate", "late_rate", "duplicate_rate",
                   "counter_reset_rate", "not a validated physical or geospatial model", "slow"):
        assert needle in text, needle
