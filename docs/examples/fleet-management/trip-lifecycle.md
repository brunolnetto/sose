# Fleet trip lifecycle (v1)

- **Status:** Implemented. Driven by the workload mode ([workload.md](workload.md),
  #772); its intervals correlate telemetry ([telemetry.md](telemetry.md), #774) and are
  checked by the batch validator ([validation.md](validation.md), #775). Exported with a
  workload run ([export.md](export.md), #777).
- **Issue:** #766 (child of #759, under the #758 umbrella)
- **Code:** `src/sose/examples/fleet_management/statecharts.py` (`TripChart`, weights,
  decision points), `trip.py` (record, validation, intervals, reads),
  `trip_lifecycle.py` (plan, start, advance, cancel through the `Engine`),
  `identity.py` (`trip_id`)
- **Builds on:** the [specification](specification.md) (#762), the
  [entities](entities.md) (#763), the [assignment history](assignment-history.md)
  (#764), the [vehicle lifecycle](vehicle-lifecycle.md) (#765) and the
  [probabilistic transition contract](../../probabilistic-transition-graph.md) (#761)
- **Tests:** `tests/unit/sose/examples/fleet_management/test_fleet_trip_lifecycle.py`,
  `tests/integration/sose/examples/fleet_management/test_fleet_trip_lifecycle_dispatch.py`

A trip is one movement of one vehicle from a departure to an arrival, under one
assignment (specification, sections 3 and 4.6). It is a `fleet_trip` entity of its
own aggregate with a flat StateChart, `TripChart`, registered by `build_registry()`.
It is not a population type: trips are planned by the trip lifecycle, never
generated as rows.

## 1. Record

| Attribute | Class | Meaning |
|---|---|---|
| `tenant_id` | configured | The owner: the assignment's (FLEET-R1). |
| `ordinal` | configured | 0-based ordinal of the trip over its vehicle: the natural key. |
| `vehicle_id` | configured | The assignment's vehicle (FLEET-R4). |
| `assignment_id` | configured | The assignment the trip runs under; the driver is the assignment's and is not stored. |
| `origin_label`, `destination_label` | configured | Synthetic planned origin and destination labels. |
| `departed_at` | lifecycle | Set once by `start`. `null` until then. |
| `arrived_at` | lifecycle | Set once by `complete` or `abort`. `null` until then. |
| `interruptions` | lifecycle | One `[interrupted_at, resumed_at]` pair per interruption, appended by `interrupt`; `resumed_at` is set once by `resume`. |

Identity: `trip_id = deterministic_id("sose.fleet.trip", vehicle_id, ordinal)`
(specification 4.6: scoped by the vehicle and the trip ordinal). `validate_trip`
recomputes the identity, checks the attributes, requires `departed_at` exactly in the
departed states, `arrived_at` exactly in `completed` and `aborted`, only the last
interruption of an `interrupted` or `aborted` trip without `resumed_at`, and every
recorded instant in non-decreasing order (FLEET-T2).

## 2. States and transitions

| State | Meaning |
|---|---|
| `planned` | Recorded under an assignment, not departed. Initial state. |
| `in_progress` | Departed and moving. The vehicle is `in_operation`. |
| `interrupted` | Departed and stopped before the destination. The vehicle stays `in_operation`. |
| `completed` | Arrived at the destination. Final. |
| `aborted` | Ended at the point of an interruption, without reaching the destination. Final. |
| `cancelled` | Withdrawn before it departed. Final. |

Every event takes `at`, the logical instant it happens (`trip_lifecycle` passes the
engine's `now`). Every guard requires `at` not to precede the trip's last recorded
instant, so the event times of a trip never go backwards.

| Event | From | To | Guard | Kind | Effect |
|---|---|---|---|---|---|
| `start` | `planned` | `in_progress` | `assignment_active`, `at` in order | deterministic | sets `departed_at` |
| `cancel` | `planned` | `cancelled` | none | deterministic | none |
| `complete` | `in_progress` | `completed` | `at` in order | sampled | sets `arrived_at` |
| `interrupt` | `in_progress` | `interrupted` | `at` in order | sampled | appends `[at, null]` to `interruptions` |
| `resume` | `interrupted` | `in_progress` | `at` in order | sampled | sets the open interruption's `resumed_at` |
| `abort` | `interrupted` | `aborted` | `at` in order | sampled | sets `arrived_at` |

`TripChart` sets `allow_event_without_transition = False`: any other event, or an
event whose guard fails, raises `TransitionNotAllowed` and the `Engine` writes
nothing.

The states the issue listed are kept only where the process supports them:

- **`dispatched`** is not a state. The specification has no dispatcher and no
  acknowledgement between planning and departure; the only conditions a departure
  needs (an active assignment, a vehicle in service and free) are checked by `start`.
- **started** and **resumed** are events (`start`, `resume`), not states: a resumed
  trip is in progress again, with the same rules as before its interruption.
- **`aborted`** is added. A trip that departed cannot be cancelled (it has a
  departure and moved the vehicle), and a trip that stops for good short of its
  destination has not completed it.

## 3. Rules

- **TRIP-1 (preconditions):** a trip is planned under a `scheduled` or `active`
  assignment, takes the assignment's vehicle and tenant (FLEET-R1, FLEET-R4) and
  starts only while that assignment is `active` and its vehicle is `assigned`, so not
  on another trip (FLEET-X3), not out of service (FLEET-X4) and not retired
  (FLEET-T3). Each is checked before anything is written.
- **TRIP-2 (inside the assignment, FLEET-T2):** `departed_at` is at or after the
  assignment's activation, and the assignment cannot end while the vehicle is
  `in_operation` (ASG-5, which covers an interrupted trip too), so
  `[departed_at, arrived_at)` lies within `[valid_from, valid_to)`.
- **TRIP-3 (event time and causal order):** the event times of a trip are the
  `occurred_at` of its transitions and never decrease (the `at` guard). The trip step
  is the cause and goes first: the vehicle `depart` follows the trip `start`, the
  vehicle `arrive` follows `complete` or `abort`. Every command of a trip, including
  the vehicle's, has the trip id as correlation id.
- **TRIP-4 (interruption):** only a trip in progress is interrupted. An interrupted
  trip keeps the vehicle `in_operation`, keeps its assignment open and either
  resumes or is aborted. A vehicle fault during a trip is reported after it ends:
  `report_fault` is illegal in `in_operation` (VEH-3).
- **TRIP-5 (cancellation):** only a `planned` trip is cancelled; it never moved the
  vehicle. A planned trip whose assignment ended or was cancelled cannot start, and is
  cancelled.
- **TRIP-6 (no rewrite):** the configured attributes never change, `departed_at` and
  `arrived_at` are written once, an interruption is appended and closed once, and the
  final states are never left.

## 4. Sampled branches

Two branches of a trip in motion are modelled choices, so the chart samples them and
excludes `start` and `cancel`, which are facts. The policy is `strict`.

| Decision point | State | Event | Weight |
|---|---|---|---|
| `trip_progress` | `in_progress` | `complete` | 0.9 |
| `trip_progress` | `in_progress` | `interrupt` | 0.1 |
| `trip_interruption` | `interrupted` | `resume` | 0.8 |
| `trip_interruption` | `interrupted` | `abort` | 0.2 |

Weights are assumed, synthetic model parameters, not empirical frequencies. Both
points are checked with `require_declared_weights` when the module loads, so a
workload reconciler (#772) can declare them as is. The distance, speed and duration of
a trip are quantities (#773, `trip_quantities`), not branches; the lifecycle decides
only whether and how a trip ends.

`advance_trip(engine, trip)` asks `Engine.choose_transition()` for the branch of the
trip as read, with the scope `("fleet.trip", point, version)`, and executes it as an
at-most-once command keyed by `("fleet.trip", trip_id, ("decision", version))`.
With the engine's `CounterRandomSource`, the draw is keyed by the seed, the trip, its
state, that scope and the tick. `choose_trip_outcome` returns the same decision
without executing it.

## 5. Activity intervals and telemetry

Derived from the trip's event times, never stored (specification 6.1 and 6.4):

- the **trip interval** `[departed_at, arrived_at)` (`FleetTrip.interval`), open while
  the trip is in progress or interrupted;
- the **interruptions** `[interrupted_at, resumed_at)`; one never resumed ends at the
  arrival of an aborted trip and is open for an interrupted one;
- the **activity intervals** (`FleetTrip.activity_intervals`): the trip interval
  minus its interruptions, without empty intervals.

A telemetry observation (#774) carries no `trip_id`. It falls into the trip of the
same vehicle whose interval contains its `observed_at` (`trip.trip_at`); the
exclusivity of trips (FLEET-X3) makes that trip unique. `FleetTrip.moving_at` tells
whether the vehicle was moving or interrupted then. The same rule correlates a toll
(#767) on its `occurred_at`; it may find no trip (ambiguity 5).

## 6. Replay, retry and restart

Each trip command is consumed once (#811): `start` and `cancel` are keyed by the trip
and the step, a sampled branch by the trip and the version it was decided at, a
vehicle step by the trip and the vehicle event. So:

- replaying a step, or a whole history, adds no trip and no event; planning the same
  trip again returns the stored one, and the same ordinal with other configured
  attributes is refused;
- a step interrupted between its trip and vehicle transactions is completed by
  calling it again; `advance_trip` also completes an interrupted `start`;
- a new `Engine` on the same store (a restart) continues the history, and with the
  same seed and the same steps the history equals the one of an uninterrupted run.

The integration tests check all three on memory, SQLite and PostgreSQL.

## 7. Not in v1

- The export writes `entity.fleet_trip` and `state_entry.fleet_trip`
  ([export.md](export.md), #777). The workload reconciler that plans and advances trips is
  [workload.md](workload.md) (#772).
- Telemetry records are not trip attributes: [telemetry.md](telemetry.md) (#774)
  derives them from the trip intervals by the rule of section 5, and the validator
  checks each record against it (`TEL-CORRELATION`, [validation.md](validation.md)).
- No planned departure time and no route: the origin and destination are labels.
