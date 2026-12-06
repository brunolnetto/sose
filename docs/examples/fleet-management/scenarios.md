# Fleet integrated scenarios and causality (v1)

- **Status:** Implemented. Reused by the workload mode ([workload.md](workload.md),
  #772); feeds the telemetry generator ([telemetry.md](telemetry.md), #774);
  `check_history` is composed into the batch validator ([validation.md](validation.md),
  #775). Not exported: the export writes workload runs ([export.md](export.md), #777).
- **Issue:** #769 (child of #759, under the #758 umbrella)
- **Code:** `src/sose/examples/fleet_management/causality.py` (reactions between
  lifecycles, provenance), `scenarios.py` (steps, the runner), `scenario_catalog.py`
  (the five scenarios), `history_checks.py` (invariants and causal rules over a stored
  history)
- **Builds on:** the [specification](specification.md) (#762), the
  [assignment history](assignment-history.md) (#764), the
  [vehicle lifecycle](vehicle-lifecycle.md) (#765), the
  [trip lifecycle](trip-lifecycle.md) (#766), the
  [fuel and toll transactions](transactions.md) (#767), the
  [maintenance composition](maintenance.md) (#768) and the
  [probabilistic transition contract](../../probabilistic-transition-graph.md) (#761)
- **Tests:** `tests/unit/sose/examples/fleet_management/test_fleet_scenarios.py`,
  `tests/integration/sose/examples/fleet_management/test_fleet_scenarios_dispatch.py`

The lifecycles of #764 to #768 each own one aggregate. This document fixes how they
act on each other, and runs them together in five small scenarios: one normal, four
alternative. Every record a scenario leaves comes from a lifecycle command, a third
party's report or a reaction to a recorded event. No state is assigned to fabricate a
result.

## 1. Scenarios

A scenario (`FleetScenario`) is data: a name, a kind (`normal` or `alternative`), a
seed, a script of steps at logical ticks (one tick is one hour after the dataset's
`start_at`) and, per vehicle, the transitions the script yields with that seed. The
population is one tenant, one fleet, two vehicles and two drivers (#771,
`fixture_population(seed, tenants=1, vehicles_per_fleet=2)`). Steps name vehicles and
drivers by index and assignments, trips and maintenance associations by ordinal, so
every identity follows from the seed.

| Scenario | Kind | Seed | Story | Vehicle 0 | Vehicle 1 |
|---|---|---|---|---|---|
| `regular_operation` | normal | 3 | Two drivers on two vehicles. Every trip completes. A fuel purchase and a toll occur during trips and are reported later. Both assignments end. | assign, depart, arrive, depart, arrive, release | assign, depart, arrive, release |
| `scheduled_maintenance` | alternative | 3 | Maintenance falls due between two trips. Fleet raises an MRO work order; the vehicle is out of service until MRO completes it, then drives again. | assign, depart, arrive, schedule_maintenance, maintenance_completed, depart, arrive, release | none |
| `breakdown` | alternative | 203 | A trip is interrupted and aborted. The reaction passes report the fault, triage it to the workshop and raise an MRO work order; MRO completes it and the vehicle returns to its open assignment. | assign, depart, arrive, report_fault, request_maintenance, maintenance_completed, depart, arrive, release | none |
| `vehicle_transfer` | alternative | 3 | The driver's vehicle goes to the workshop. The assignment is transferred to the other vehicle, which takes the next trip; the first vehicle returns to service unassigned. | assign, depart, arrive, schedule_maintenance, maintenance_completed | assign, depart, arrive, release |
| `late_transactions` | alternative | 3 | A fuel purchase is ingested after the assignment ended, a toll is posted a day late, the purchase is corrected later still, and a toll outside any trip has no trip. | assign, depart, arrive, release | none |

The steps are:

| Action | Parameters | Runs |
|---|---|---|
| `assign` | `ordinal`, `vehicle`, `driver` | `create_assignment` from now, then `activate_assignment` (#764) |
| `end_assignment` | `ordinal` | `end_assignment` at now (#764) |
| `transfer` | `ordinal`, `successor`, `vehicle` | the `transfer` reaction (section 3) |
| `trip` | `vehicle`, `trip`, `assignment` | `plan_trip`, then `start_trip` (#766) |
| `advance` | `vehicle`, `trip`, `decision` | the trip's `decision`-th sampled branch, `advance_trip` (#766) |
| `maintenance` | `vehicle`, `ordinal` | `raise_work_order` with `reason = scheduled` (#768) |
| `mro` | `vehicle`, `ordinal`, `events` | MRO's own `WorkOrderChart` events on the association's work order |
| `reconcile` | none | one pass of the automatic reactions, `reconcile_fleet` (section 3) |
| `fuel`, `toll` | the report's values | `record_fuel_transaction`, `record_toll_transaction` (#767) |

`ScenarioRun(persistence, scenario).run()` runs the steps in order, each at its tick,
on one `Engine` built on `build_composed_registry()` (Fleet plus MRO's charts). The
`mro` steps act for MRO's process, which drives only its own reference work order
([maintenance.md](maintenance.md), gap 1); MRO's chart decides whether each event is
legal, and no Fleet lifecycle module sends one.

### Only #761 capabilities

The scenarios are not `sose.scenarios` interventions: no weight is changed and no
branch is forced. They use what the #761 contract proves, on flat charts only:

- `Engine.choose_transition()` for every sampled branch (the trip's `trip_progress`
  and `trip_interruption`, the vehicle's `fault_triage`): guards before weights,
  normalization over the enabled events, a draw keyed by the seed, the entity, its
  state, the decision scope and the tick of `CounterRandomSource`;
- `Engine.dispatch(command, once=True)` to execute each decision at most once (#811);
- excluded events (readiness, lifecycle facts) dispatched explicitly, never sampled.

Compound and parallel charts, attestation, `Engine.dispatch_scheduled()` and the
workload decision points of #698 are not used. The seed of each scenario was chosen
so that the chart's own weights take the path in the table, and the tests check that
path. `breakdown` needs an interruption (0.1), an abort (0.2) and a triage to the
workshop (0.40 / 0.95 with the assignment open), so its seed differs.

## 2. Precedence between lifecycles

| Rule | Cause | Effect | Where |
|---|---|---|---|
| PREC-1 | an assignment becomes active | the vehicle is `assign`ed first, then the assignment activates | #764 |
| PREC-2 | a trip starts or ends | the trip transition first, then the vehicle `depart` or `arrive`, both correlated by the trip id | #766, TRIP-3 |
| PREC-3 | a trip is aborted | the vehicle reports a fault only after it arrived (`report_fault` is illegal `in_operation`) | `react_to_breakdown` |
| PREC-4 | a fault is reported | the triage follows, from `unavailable` | `triage_fault` |
| PREC-5 | the triage chose `request_maintenance` | an MRO work order is raised with `reason = fault` | `maintain_after_fault` |
| PREC-6 | maintenance falls due | the vehicle leaves service first, then the association is saved | #768 |
| PREC-7 | MRO completes the work order | the vehicle returns to service (`maintenance_completed`), to `assigned` if its assignment is still open | `return_to_service` |
| PREC-8 | a vehicle enters `under_maintenance` with an open assignment | the assignment may be transferred to an available vehicle: the predecessor ends at the instant the successor starts | `transfer_on_maintenance` |
| PREC-9 | a purchase or a passage occurs | the third party records it at or after it occurred; Fleet ingests it at or after that, whatever the trip or assignment has done since | #767 |
| PREC-10 | a cause is recorded | a reaction to it happens at a later instant, never at the same one | `causality` |

PREC-10 makes one reaction pass move each causal chain one step, and makes a pass
that is run again at the same instant (a replay, or the retry of a crashed step) see
the same causes.

## 3. Reactions

A reaction is the explicit mechanism by which an event of one entity makes another
entity act. Each one reads its cause from the store, appends one `fleet.reaction`
event, then runs its effect through the lifecycle that owns the target:

| Reaction | Cause | Effect | Automatic |
|---|---|---|---|
| `breakdown` | the trip's `abort` transition | vehicle `report_fault` | yes |
| `fault_triage` | the vehicle's transition into `unavailable` | the sampled triage event | yes |
| `fault_maintenance` | the vehicle's `request_maintenance` transition | `raise_work_order(reason = fault)`; declares the association it creates | yes |
| `return_to_service` | MRO's `complete` transition of the current work order | `reconcile_maintenance`, so `maintenance_completed` | yes |
| `transfer` | the vehicle's entry into `under_maintenance` | `transfer_assignment` to the given vehicle and ordinal | no: a dispatcher's decision |

`reconcile_fleet(engine, tenant)` runs the four automatic reactions once for every
vehicle and aborted trip of the tenant.

The reaction event:

- has the id `("fleet.reaction", cause event id, reaction)`, so a cause has at most
  one reaction of each kind;
- has the cause as `causation_id` and the cause's correlation as `correlation_id`;
- lists its `effects` (`entity_type`, `entity_id`, `trigger`) and the `records` it
  creates; the triage also records its `decision`, `probability` and `visit`.

Every effect command is caused by the reaction event, so the effect's transitions
carry the reaction's correlation and occur at its instant. The commands that
`causality` builds itself are keyed by the reaction event and dispatched once. A
reaction to a trip's abort joins the trip's correlation; a return to service joins
the MRO work order's.

## 4. Provenance

`provenance(persistence, event)` returns the causes of any event, nearest first, up
to its root, from stored events only:

1. the stored event named by `causation_id` (a reaction's cause, the trip step that
   caused a fuel or toll record, the record a correction supersedes);
2. for a transition caused by a command, the reaction that declared it as an effect;
3. for a vehicle step of a trip, the trip transition at the same instant (PREC-2).

In `breakdown`, the vehicle's `request_maintenance` traces to `fault_triage`,
`report_fault`, `breakdown` and the trip's `abort`; its `maintenance_completed`
traces to `return_to_service` and MRO's `complete`. In `vehicle_transfer`, the
successor's `activate` traces to `transfer` and the first vehicle's
`schedule_maintenance`. A fuel or toll record is caused by the trip transition that
began the activity in which it occurred (`start` or `resume`); one outside any trip
has no cause in the simulation: the third party's report is its root.

## 5. Invariants of a history

`check_history(persistence, tenant)` reads only the store and returns every
violation. The tests run it after every scenario, on every adapter, and corrupt a
history once per rule to show that each is detected.

| Rule | Checks |
|---|---|
| FLEET-T1 | an assignment that took effect has `valid_from < valid_to` |
| FLEET-X1, FLEET-X2 | no two assignments of one vehicle, or of one driver, overlap |
| FLEET-R4 | a departed trip runs under an assignment of its vehicle |
| FLEET-T2 | a departed trip lies within its assignment's interval |
| FLEET-T3 | a trip lies within its vehicle's existence |
| FLEET-X3 | no two trips of one vehicle overlap |
| FLEET-X4 | no trip overlaps a maintenance window of its vehicle |
| FLEET-T4 | a fuel or toll record was reported at or after it occurred |
| CAUSE-1 | an event is recorded after its stored cause and does not occur before it |
| CAUSE-2 | every effect a reaction declared is recorded once, at its instant, with its correlation, and every record it declared exists |

## 6. Failures, retries and restarts

Every step is idempotent at its tick: recording is idempotent by identity, every
command is keyed and consumed once, a sampled trip branch is taken only when the trip
has taken the branches before it, and a reaction reuses its stored event and
decision. Therefore:

- running a scenario again on the same store, with a new `Engine`, writes nothing;
- a run stopped after any step and restarted on a reopened store ends with the
  history of an uninterrupted run;
- a crash inside any transition (an `Engine` entity save) is completed by running the
  whole scenario again: a step interrupted between its two aggregates is completed,
  a reaction whose event was written keeps its decision, and nothing is duplicated.

The integration tests check all three on memory, SQLite incremental and PostgreSQL,
and compare each result with an uninterrupted run, event by event.

## 7. Fixtures for the generator

The scenarios are small and traceable on purpose: each is under twenty steps, its
identities follow from its seed and its transitions are listed above. A population
workload (#772) can reuse the same steps as its operational vocabulary and
`reconcile_fleet` as its reaction pass; `check_history` applies to any Fleet history.

## 8. Not in v1

- The workload mode (#772, [workload.md](workload.md)) runs these lifecycles and
  reactions at scale; telemetry is generated from the stored trips
  ([telemetry.md](telemetry.md), #774); the export (#777) writes workload
  runs, not scenarios.
- The seeds select paths; a scenario does not condition a draw. A change to a chart's
  weights changes the paths, and the tests then fail on the listed transitions.
- MRO's process reconcilers drive only its reference work order; the `mro` steps send
  MRO's chart events for raised work orders ([maintenance.md](maintenance.md), gap 1).
- One writer per tenant is assumed, as for every Fleet lifecycle. A reaction whose
  effect is completed at another instant than its event is reported by CAUSE-2.
- Telemetry correlation and fleet transfers between fleets or tenants are not
  modelled (specification, ambiguity 2).
