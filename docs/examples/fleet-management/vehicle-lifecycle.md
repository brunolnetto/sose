# Fleet vehicle lifecycle (v1)

- **Status:** Implemented. Run by the workload mode ([workload.md](workload.md), #772)
  and exported with a workload run ([export.md](export.md), #777).
- **Issue:** #765 (child of #759, under the #758 umbrella)
- **Code:** `src/sose/examples/fleet_management/statecharts.py` (chart, weights,
  decision point), `lifecycle.py` (dispatch through the `Engine`)
- **Builds on:** the [specification](specification.md) (#762), the
  [entities](entities.md) (#763), the
  [probabilistic transition contract](../../probabilistic-transition-graph.md) (#761)
  and the workload decision points (#698)
- **Tests:** `tests/unit/sose/examples/fleet_management/test_fleet_vehicle_lifecycle.py`,
  `tests/integration/sose/examples/fleet_management/test_fleet_vehicle_lifecycle_dispatch.py`

The vehicle's operational status (specification, section 4.3) is a `StateChart`,
`VehicleChart`, registered for `fleet_vehicle` by `build_registry()`. A vehicle is
created in `available` (commissioning) and changes state only through `Engine`
transitions, each recorded as an `entity.state_transition` event. Tenants, fleets and
drivers keep no lifecycle.

## 1. States

| State | Service | Meaning |
|---|---|---|
| `available` | in service | Commissioned, no active assignment, no trip. Initial state. |
| `assigned` | in service | An assignment of the vehicle is active (#764); no trip in progress. |
| `in_operation` | in service | A trip of the vehicle is in progress (#766), under the active assignment. |
| `unavailable` | out of service | A fault was reported; it waits for triage. |
| `under_maintenance` | out of service | Fleet requested maintenance; an MRO work order (#768) is open for it. |
| `retired` | final | Decommissioned or written off. Nothing leaves it. |

The horizon end is not an event: a vehicle still active at the horizon end stays in
its state (specification, section 7).

## 2. Events and legal transitions

Guards read only two event keywords, which the reconciler that dispatches the event
passes from what it observed (`lifecycle.lifecycle_kwargs`):

- `assignment_open`: the vehicle has an active assignment (#764);
- `trip_in_progress`: the vehicle has a trip in progress (#766).

The `Engine` passes the same keywords to the guard check and to the executed event.
Both default to `false`.

| Event | From | To | Guard | Kind | Source of the fact |
|---|---|---|---|---|---|
| `assign` | `available` | `assigned` | `assignment_open` | deterministic | an assignment became active (#764) |
| `release` | `assigned` | `available` | not `assignment_open` | deterministic | the assignment ended or was cancelled (#764) |
| `depart` | `assigned` | `in_operation` | `trip_in_progress` | deterministic | a trip started (#766) |
| `arrive` | `in_operation` | `assigned` | not `trip_in_progress` | deterministic | the trip ended (#766) |
| `report_fault` | `available` | `unavailable` | none | deterministic | an incident arrived |
| `report_fault` | `assigned` | `unavailable` | none | deterministic | an incident arrived |
| `schedule_maintenance` | `available` | `under_maintenance` | none | deterministic | planned maintenance fell due |
| `schedule_maintenance` | `assigned` | `under_maintenance` | none | deterministic | planned maintenance fell due |
| `maintenance_completed` | `under_maintenance` | `assigned` | `assignment_open` | deterministic | the MRO work order completed (#768) |
| `maintenance_completed` | `under_maintenance` | `available` | not `assignment_open` | deterministic | the MRO work order completed (#768) |
| `decommission` | `available` | `retired` | not `assignment_open` | deterministic | the planned end of service arrived |
| `clear_fault` | `unavailable` | `assigned` | `assignment_open` | sampled | fault triage |
| `clear_fault` | `unavailable` | `available` | not `assignment_open` | sampled | fault triage |
| `request_maintenance` | `unavailable` | `under_maintenance` | none | sampled | fault triage |
| `write_off` | `unavailable` | `retired` | not `assignment_open` | sampled | fault triage |

Any other event in any state is illegal. `VehicleChart` sets
`allow_event_without_transition = False`, so an illegal or guard-refused event raises
`TransitionNotAllowed` and the `Engine` writes nothing. A reconciler that observes
something the vehicle cannot do gets an error, not a silent no-op.

## 3. Invariants

The chart enforces each of these by its topology or a guard; the unit tests check
every one against the extracted topology and the real `enabled_events()`.

- **VEH-1:** The chart is flat. A vehicle has exactly one state, stored as a string.
- **VEH-2:** `retired` is final. Retirement is reached only from `available`
  (`decommission`) or `unavailable` (`write_off`), never with an open assignment
  (FLEET-T3).
- **VEH-3:** `in_operation` is entered only from `assigned` by `depart` and left only
  to `assigned` by `arrive`. A trip always runs under an assignment (FLEET-R4) and is
  never in progress out of service (FLEET-X4).
- **VEH-4:** `assign` is legal only from `available`. A vehicle that is assigned, on
  a trip, out of service or retired cannot start an assignment (FLEET-X1 at the
  vehicle).
- **VEH-5:** A vehicle returns to service (`clear_fault`, `maintenance_completed`) in
  `assigned` when an assignment is still open, otherwise in `available`.
- **VEH-6:** Only fault triage is sampled. Every other event is excluded from
  sampling, so `Engine.choose_transition()` outside `unavailable` raises
  `NoProbabilisticTransition`.

## 4. The sampled decision: fault triage

What happens to a vehicle after a fault is a modelled choice, not the outcome of a
resource or of another lifecycle, so it is the one decision the chart samples
(`FAULT_TRIAGE`, a `DecisionPoint` with the candidates below). Readiness, the end of
an assignment or trip, a work order's result and the arrival of an incident are
facts other processes establish; they are excluded from sampling (#698, #761
guardrails) and the chart's policy is `strict`, so a future event that is neither
weighted nor excluded fails loudly instead of taking a default weight.

| Event | Weight | Note |
|---|---|---|
| `clear_fault` | 0.55 | fixed on site |
| `request_maintenance` | 0.40 | sent to the workshop; an MRO work order follows (#768) |
| `write_off` | `0.02 + 0.08 * min(initial_odometer_km, 300 000) / 300 000` | contextual: older vehicles are written off more often |

Weights are assumed, synthetic model parameters, not empirical frequencies. They are
normalized after the guards: with an open assignment `write_off` is disabled and the
triage is between `clear_fault` (0.55 / 0.95) and `request_maintenance` (0.40 / 0.95).

`lifecycle.dispatch_triage(engine, vehicle, assignment_open=..., visit=n)` runs
`Engine.dispatch_probabilistic()` with the scope `("fleet.vehicle", "fault_triage",
n)`, where `n` is the 0-based index of the vehicle's triage. With the engine's
`CounterRandomSource` seeded by the dataset seed, the draw is keyed by the vehicle,
its state, that scope and the tick: the same seed replays the same triage, and a
replay of a committed triage does nothing (`engine.command_consumed`, #811).
`choose_triage` returns the same decision without executing it.

`FAULT_TRIAGE` is checked against the chart with `require_declared_weights` when the
module loads, so a workload reconciler (#772) can declare it in its `WorkloadSupport`
as is. It is not `always_enabled`, because `write_off` is guarded.

## 5. Deterministic events

`lifecycle.dispatch_event(engine, vehicle, event, assignment_open=..., trip_in_progress=...)`
runs one deterministic event through `Engine.dispatch(command, once=True)`. The command
id is keyed by the vehicle, the version it was read at and the event, so the same
observation delivered twice commits once. A sampled event is refused there: it goes
through the triage.

## 6. Seams for the other lifecycles

- **Assignments (#764).** The vehicle chart never reads assignments. #764 dispatches
  `assign` with `assignment_open=true` when an assignment becomes active, `release`
  when it ends, and passes `assignment_open` to every other vehicle event. An
  assignment of a vehicle that is not `available` is refused by the chart (VEH-4).
  Whether an assignment ends when its vehicle goes out of service is #764's rule; the
  vehicle supports both. #764 keeps the assignment open
  ([assignment-history.md](assignment-history.md), section 6).
- **Trips (#766).** #766 dispatches `depart` / `arrive` with `trip_in_progress`
  ([trip-lifecycle.md](trip-lifecycle.md), section 3). A fault during a trip is
  reported after the trip ends: `report_fault` is not legal in `in_operation` (VEH-3).
- **MRO (#768).** `request_maintenance` and `schedule_maintenance` are the points
  where Fleet raises a work order; `maintenance_completed` is dispatched when it
  completes. A cancelled work order has no vehicle event in v1; #768 adds one if the
  composition needs it.

## 7. StateChart shape and the #761 contract

The chart is flat, the shape every backend and the transition attestation support.
The #761 contract also supports compound and parallel charts, but with two limits
that matter for a dataset: their `entity.state` is a set, not a string, and
attested dispatch refuses them. The vehicle status has no orthogonal region (an
assignment, a trip and a work order are separate aggregates with their own
lifecycles), so the chart uses neither compound nor parallel states, and the tests
cover the flat shape on memory, SQLite and PostgreSQL.

## 8. Not in v1

- No work-order records: #768. Assignments are recorded by #764
  ([assignment-history.md](assignment-history.md)) and trips by #766
  ([trip-lifecycle.md](trip-lifecycle.md)).
- The workload reconciler (#772, [workload.md](workload.md)) takes the triage through
  the #761 runtime; it does not declare `FAULT_TRIAGE` as a #698 decision point.
- State-entry times are not stored: the export's `state_entry.fleet_vehicle` dataset
  derives them from the transition events ([export.md](export.md), #777).
