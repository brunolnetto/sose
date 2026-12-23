# Fleet telemetry (v1)

- **Status:** Implemented as a streaming generator over stored trip histories, of the
  integrated scenarios (#769) and of workload runs (#772, section 9). Validated against
  the stored trips by the batch validator ([validation.md](validation.md), #775). Exported
  with a workload run ([export.md](export.md), #777).
- **Issue:** #774 (child of #760, under the #758 umbrella)
- **Code:** `src/sose/examples/fleet_management/telemetry.py` (record, delivery
  policy, inputs), `telemetry_generation.py` (sampling and delivery, the stream),
  `identity.telemetry_observation_id`
- **Builds on:** the [specification](specification.md) (sections 4.7, 6 and 9), the
  [trip lifecycle](trip-lifecycle.md) (#766, section 5), the
  [integrated scenarios](scenarios.md) (#769), the [dataset contract](dataset.md)
  (#770) and the [operational quantities](quantities.md) (#773)
- **Tests:** `tests/unit/sose/examples/fleet_management/test_fleet_telemetry.py`,
  `tests/integration/sose/examples/fleet_management/test_fleet_telemetry_scenarios.py`,
  and the stress test
  `tests/e2e/sose/examples/fleet_management/test_fleet_telemetry_scale.py`, marked
  `slow` so the fast suite (`-m "not slow"`) leaves it out

A telemetry observation is one sample a vehicle's device reports for one channel at
one instant (specification 4.7). Fleet derives it from the trip history: a vehicle
reports only while one of its trips is in its interval, and every value follows from
that trip's event times and its seeded quantities. Synthetic telemetry is not a
validated physical or geospatial model: the values are only causally consistent with
the simulated trips.

## 1. Record

| Field | Meaning |
|---|---|
| `observation_id` | `deterministic_id("sose.fleet.telemetry_observation", vehicle_id, channel, ordinal)` |
| `tenant_id`, `vehicle_id` | the reporting vehicle and its tenant |
| `channel` | `position`, `odometer`, `speed`, `fuel_level` or `ignition` |
| `ordinal` | 0-based sample ordinal over the vehicle, across its trips |
| `observed_at` | event time: when the device sampled the value |
| `ingested_at` | ingestion time: when Fleet received the record |
| `value` | the reading, in the channel's unit (section 4) |
| `trip_id`, `assignment_id` | **derived** (specification 6.4): the trip whose interval contains `observed_at`, and its assignment. The device does not report them. |
| `counter_epoch` | how many odometer counter resets the device had at this sample |
| `delivery` | `0` for the first delivery, `1` for a duplicate |
| `flags` | `late`, `duplicate`, `counter_reset` (section 5) |

Identity is deterministic: equal configuration, seed and trip history give equal
records on any machine and any store. A duplicate keeps the `observation_id` of the
record it repeats. `TelemetryObservation.as_row()` is a JSON-ready row.

## 2. Temporal semantics

- `observed_at` lies in `[departed_at, arrived_at)` of one trip of the vehicle, or
  before the cut for an open trip, and in the generation window `[start, end)`. It
  is strictly increasing per vehicle and channel (FLEET-T5). No vehicle reports
  outside a trip interval, so no record precedes the vehicle's existence (FLEET-T3).
- `ingested_at >= observed_at`. It is `observed_at + latency`, plus a drawn delay
  for a late delivery and another for a duplicate. It may fall after the horizon end.
- Records are ordered by logical time and a deterministic key, never by insertion:
  `order="vehicle"` streams vehicle by vehicle, by ordinal, channel and delivery;
  `order="ingested"` streams every vehicle merged by `ingestion_key`
  (`ingested_at`, `vehicle_id`, `ordinal`, channel, `delivery`).

## 3. Sampling

For each trip that departed, in order of departure, the device samples at
`departed_at` and then after each gap
`quantities.telemetry_interval(source, vehicle_id, ordinal, sample_interval)` (#773:
`sample_interval` times a factor in `[0.9, 1.1]`), while the instant is before the
trip's arrival, or the cut for an open trip. The arrival instant itself is not
sampled (half-open interval). A trip that never departed (planned, cancelled)
reports nothing. Trips of one vehicle that overlap are refused (FLEET-X3).

Samples before the window `start` are drawn and change the device state (counter
resets) but are not emitted, so generating `[a, b)` and then `[b, c)` gives exactly
the records of `[a, c)`: a dataset can be generated in time partitions.

## 4. Values

| Channel | Unit | Rule |
|---|---|---|
| `position` | km travelled since the trip's departure | trip speed × moving time since departure; constant during an interruption. Not a coordinate. |
| `odometer` | km on the device's counter | `initial_odometer_km` + distance of every earlier trip + `position`, minus the counter base of the current epoch |
| `speed` | km/h | the trip's #773 average speed (`trip_quantities`) while moving, 0 during an interruption |
| `fuel_level` | fraction of tank capacity | a level at departure drawn from `U(0.35, 1.0)` minus the class's consumption over `position` (car 8, light van 11, light truck 18, heavy truck 33 L/100 km), at least 0 |
| `ignition` | 1 on, 0 off | 1 inside an activity interval, 0 inside an interruption |

The moving time is the overlap with the trip's activity intervals
(`FleetTrip.activity_intervals`): an interruption adds no distance. The consumption
and departure level are assumed and synthetic, as every #773 parameter, and are
pinned by `TELEMETRY_MODEL_VERSION` and `telemetry.fingerprint(policy)`. The fuel
level is not linked to fuel transactions: a purchase is evidence, not consumption
([transactions.md](transactions.md), section 6), and refuelling between trips is not
modelled. Values are rounded: position 0.01 km, odometer 0.1 km, fuel level 0.001.

## 5. Delivery policy

`TelemetryPolicy()` delivers every sample once, at `observed_at`, without flags.
Every other behaviour is opt-in and traceable:

| Field | Behaviour | Trace |
|---|---|---|
| `channels` | which channels are reported | — |
| `latency` | every record is ingested this long after it was observed | `ingested_at - observed_at` |
| `gap_rate` | a sample (all its channels) is never delivered | a missing `ordinal` |
| `late_rate`, `max_late_delay` | a sample arrives late by `U(0, 1) × max_late_delay` (at least 1 µs); with `order="ingested"` it arrives out of `observed_at` order | flag `late` |
| `duplicate_rate`, `max_duplicate_delay` | one channel's record is delivered again, later | `delivery = 1`, flag `duplicate`, same `observation_id` |
| `counter_reset_rate` | the odometer counter restarts at 0 (a device swap or reset) | flag `counter_reset`, `counter_epoch` + 1 |
| `order` | `vehicle` or `ingested` (section 2) | — |

A counter reset is a device state change: it is applied even when its sample falls
in a gap, and then shows only in the next `counter_epoch`. Odometer readings do not
decrease within an epoch (FLEET-P2 is soft for this reason, specification ambiguity
6). These delivery behaviours belong to the telemetry feed; the dataset's declared
anomalies ([anomalies.md](anomalies.md), #776) are separate corruptions of a
generated reference set, drawn from the `anomaly` stream.

## 6. Randomness

Every draw is a `CounterRandomSource` draw; there is no other generator.

| Stream | entity_id | mechanism | draw_index |
|---|---|---|---|
| `telemetry` | vehicle | `telemetry_interval_factor` (#773) | sample ordinal |
| `telemetry` | trip | `fuel_at_departure` | 0 |
| `trip` | trip | `trip_speed`, `trip_distance` (#773) | 0 |
| `telemetry` | vehicle | `gap`, `late`, `late_delay`, `counter_reset` | sample ordinal |
| `telemetry` | vehicle | `duplicate:<channel>`, `duplicate_delay:<channel>` | sample ordinal |

A draw depends only on the seed and its key, never on generation order, on the
window or on another vehicle: two vehicles with identical trips sample at different
instants and drop different samples.

## 7. Volume and streaming

Volume is set by the dataset's `telemetry.sample_interval`, the number of trips and
their length, and `policy.channels`. Without gaps or duplicates a trip reports about
`duration / sample_interval` samples per channel (exactly `ceil(duration /
sample_interval)` when every gap equals `sample_interval`). The `reference_300`
profile has a 1-minute interval: a vehicle driving all day reports about 1 440 samples per
channel.

`generate_telemetry` is a generator. In `vehicle` order it holds one vehicle's trips
and state; in `ingested` order one pending stream per vehicle plus the records a
delay holds back (bounded by `TelemetryPolicy.horizon`, not by the stream). It
reads the histories lazily. Callers write in batches with `itertools.batched`. The
slow stress test generates more than a million records and checks the exact count.
In one uncontrolled run on a development container, one process streamed on the
order of 10^5 records per second. That figure is an indication only. No benchmark
tracks it, and it is not a performance target
([runtime performance](../../benchmarks/runtime-performance.md#no-performance-targets)).

## 8. Entry points

- `generate_telemetry(source, histories, *, sample_interval, start, end, policy,
  model)`: the stream of any histories in a window; `end` is the cut.
- `config_telemetry(config, histories, *, policy, until)`: the dataset's seed
  (`CounterRandomSource(config.seed)`, the source a #769 scenario run uses), sample
  interval and horizon, cut at `until`.
- `persisted_telemetry(persistence, tenant, config, *, until, policy)`: the stored
  vehicles and trips of a tenant (`telemetry.vehicle_histories`), on any adapter.
- `telemetry.VehicleHistory(vehicle, trips)`: the input; whichever process wrote the
  trips.

Telemetry is not persisted as entities: at millions of records per day it is
regenerated, deterministically, from the stored trip history and the seed, and
generating it writes nothing to the store. The canonical modes and their bytes are
unchanged. The export (#777) writes it as the record table `telemetry_observation`,
partitioned by tenant, with `as_row()` as its row ([export.md](export.md), section 4.2).

## 9. Integration with the workload mode (#772)

The workload mode writes `fleet_vehicle` and `fleet_trip` entities like the
scenarios, so `vehicle_histories` reads its trips unchanged. The workload draws trip
quantities from its engine's `CounterRandomSource`, whose seed TRD-0007 resolves
from the job, so telemetry of a workload run uses that same source:

- `engine_telemetry(engine, tenant, config, *, until, policy)` generates the
  telemetry of the trips the engine's store holds with `engine.context.random`
  (`generate_telemetry(engine.context.random, ...)`), over the dataset window cut at
  `until`;
- `workload_telemetry.job_telemetry(job, tenant, *, policy)` rebuilds the job's
  engine at its last completed tick (`definition.build_runtime`, which writes
  nothing) and calls it, cut at the job's logical time.

The trip speed in the telemetry is then the speed that set the trip's duration.
`tests/integration/sose/workload/test_fleet_workload_telemetry.py` checks it on a
workload store: every moving `speed` sample equals the trip's drawn
`average_speed_kmh`, a completed trip lasted its drawn duration up to one tick, a
source with another seed gives other speeds, the batch validator
([validation.md](validation.md)) holds for every tenant with its telemetry, and the
telemetry and reports are equal on memory, SQLite and PostgreSQL and after a restart
at every trigger.

## 10. Not in v1

- No geographic position, route, elevation or physical vehicle dynamics.
- No refuelling, idling or ignition outside a trip; no device clock skew.
- No `caused_by` event on a record: the trip is its derived cause (specification
  6.3, 6.4).
- The export dataset is [export.md](export.md) (#777). Declared anomaly profiles are
  applied to generated observations by [anomalies.md](anomalies.md) (#776), not here; the validator
  classifies flagged anomalies through its allowances ([validation.md](validation.md),
  section 5).
