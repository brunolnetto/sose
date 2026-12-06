# Fleet assignment history (v1)

- **Status:** Implemented. Run by the workload mode ([workload.md](workload.md), #772)
  and exported with a workload run ([export.md](export.md), #777).
- **Issue:** #764 (child of #759, under the #758 umbrella)
- **Code:** `src/sose/examples/fleet_management/statecharts.py` (`AssignmentChart`),
  `assignment.py` (record, validation, intervals, history),
  `assignment_lifecycle.py` (create, activate, end, cancel, transfer through the
  `Engine`), `identity.py` (`assignment_id`)
- **Builds on:** the [specification](specification.md) (#762), the
  [entities](entities.md) (#763) and the [vehicle lifecycle](vehicle-lifecycle.md) (#765)
- **Tests:** `tests/unit/sose/examples/fleet_management/test_fleet_assignment_history.py`,
  `tests/integration/sose/examples/fleet_management/test_fleet_assignment_history_dispatch.py`

An assignment authorizes one driver to operate one vehicle during a half-open interval
`[valid_from, valid_to)` (specification, sections 3 and 4.5). It is a
`fleet_assignment` entity of its own aggregate, with a StateChart, `AssignmentChart`,
registered by `build_registry()`. It is not a population type: assignments are
recorded by the assignment lifecycle, never generated as rows.

## 1. Record

| Attribute | Class | Meaning |
|---|---|---|
| `tenant_id` | configured | The owner. Equal to the vehicle's and the driver's (FLEET-R1). Never changes, also across a transfer. |
| `ordinal` | configured | 0-based ordinal of the assignment over the tenant: the natural key. |
| `vehicle_id`, `driver_id` | configured | The vehicle and the driver (FLEET-R3). |
| `valid_from` | configured | Effective start, an ISO-8601 instant with its offset. |
| `valid_to` | lifecycle | Effective end. `null` until the `end` transition sets it, once. |
| `transferred_from` | configured, optional | The assignment this one continues (section 5). |

Identity: `assignment_id = deterministic_id("sose.fleet.assignment", tenant_id, ordinal)`
(specification 4.5: scoped by the tenant and the ordinal). A transfer never renames an
earlier assignment. `validate_assignment` recomputes the identity, checks the
attributes and requires `valid_to` to be set exactly when the state is `ended`, with
`valid_from < valid_to` (FLEET-T1).

## 2. States and transitions

| State | Meaning |
|---|---|
| `scheduled` | Recorded, not in force yet. Initial state. |
| `active` | In force; the vehicle carries `assignment_open = true`. |
| `ended` | Was in force during `[valid_from, valid_to)`. Final. |
| `cancelled` | Withdrawn before it took effect. Final. |

| Event | From | To | Guard | Effect |
|---|---|---|---|---|
| `activate` | `scheduled` | `active` | none | none |
| `end` | `active` | `ended` | `valid_to` after `valid_from` (FLEET-T1) | sets `valid_to` |
| `cancel` | `scheduled` | `cancelled` | none | none |

`AssignmentChart` sets `allow_event_without_transition = False`: any other event, or
`end` with an end not after the start, raises `TransitionNotAllowed` and the `Engine`
writes nothing. An active assignment cannot be cancelled: a period in force is ended,
never erased.

## 3. Time axes

Two axes are kept apart. Both are SOSE logical time (specification 8.2).

| Axis | Values | Source |
|---|---|---|
| Effective | `valid_from`, `valid_to` | the record's attributes |
| Recording | when the assignment was recorded, activated and closed | `created_at` of the record, `occurred_at` of each `entity.state_transition` event |

They differ when a fact is recorded late: an assignment created with a `valid_from` in
the past, or ended with a `valid_to` before the instant the end is recorded. A
recording never precedes the effect: activation requires `now >= valid_from`, and an end
requires `valid_to <= now` (assumption A2).

## 4. Rules

- **ASG-1 (exclusivity):** two standing assignments (`scheduled`, `active` or
  `ended`) of the same vehicle never overlap (FLEET-X1), and two of the same driver
  never overlap (FLEET-X2). A `cancelled` assignment occupies no interval. Overlap is
  the half-open test: `[a, b)` and `[c, d)` overlap iff `a < d` and `c < b`, with a
  `null` end as unbounded. Coincident boundaries (`b == c`) do not overlap; an open
  assignment blocks every later start on its vehicle and its driver until it ends.
- **ASG-2 (parties):** the vehicle and the driver are entities of the assignment's
  tenant (FLEET-R1, FLEET-R3). The vehicle is not retired and neither starts after
  `valid_from` (FLEET-T3).
- **ASG-3 (interval):** `valid_from < valid_to` (FLEET-T1), enforced by the `end`
  guard.
- **ASG-4 (no rewrite):** `valid_from` and the parties never change. `valid_to` is
  written once. `ended` and `cancelled` are final.
- **ASG-5 (trips):** an assignment whose vehicle is `in_operation` cannot end, because
  the trip must lie within its assignment (FLEET-T2).

ASG-1 and ASG-2 are checked when the assignment is recorded, before anything is
written. ASG-3 and ASG-5 are checked when it ends.

## 5. Transfers

`transfer_assignment(engine, a, at=t, ordinal=n, vehicle_id=..., driver_id=...)` hands
an active assignment over to another driver, another vehicle, or both:

1. `a` ends at `t` and keeps every earlier record and event;
2. a new assignment `b = [t, null)` is recorded with `transferred_from = a`;
3. `b` is activated.

`b` must keep the vehicle or the driver of `a`, start exactly when `a` ended, and
belong to the same tenant: the owner (`tenant_id`) is never changed by a transfer, and
a vehicle or driver of another tenant is refused (FLEET-R1). The provenance is
`transferred_from` plus the unchanged record of `a`.

A transfer that keeps the vehicle (a driver handover) leaves the vehicle `assigned`:
there is no `release` / `assign` pair at the same instant. A transfer to another
vehicle releases the old one and assigns the new one, which must be `available`; that
is checked before `a` ends.

Transfers between fleets or tenants are not modelled. The specification fixes the
fleet of a vehicle in v1 (FLEET-R2, ambiguity 2) and forbids a record that references
two tenants (FLEET-R1), and an assignment holds no fleet. A driver may be assigned to a
vehicle of another fleet of the same tenant: the specification gives the driver's home
fleet no exclusivity.

## 6. Vehicle integration

Every change is a real transition run by `Engine.dispatch(command, once=True)`. One
step touches two aggregates in two transactions, in this order:

| Step | First | Then |
|---|---|---|
| activate | vehicle `assign` with `assignment_open = true` (the vehicle chart refuses a vehicle that is not `available`, VEH-4) | assignment `activate` |
| end | assignment `end` with `valid_to` | vehicle `release` with `assignment_open = false`, when the vehicle is `assigned` and has no other active assignment |
| cancel | assignment `cancel` | nothing: the vehicle was never assigned |

An assignment does not end when its vehicle goes out of service: the vehicle returns
to `assigned` (VEH-5). Ending the assignment of an out-of-service vehicle dispatches
no vehicle event; its next event carries `assignment_open = false` and it returns to
`available`.

Every other vehicle event must carry the right `assignment_open`.
`dispatch_vehicle_event` and `dispatch_vehicle_triage` read it from the active
assignment of the vehicle and refuse `assign` and `release`, which only the
assignment lifecycle sends.

## 7. Replay and retry

Each command id is keyed by the assignment and the step
(`("fleet.assignment", assignment_id, step)`), never by an entity version, and is
consumed once (#811). Recording is idempotent by identity: the same tenant, ordinal and
configured attributes return the stored assignment; the same ordinal with other
attributes is refused. So:

- replaying a step, or a whole history, adds no assignment and no event;
- a step interrupted between its two transactions is completed by calling it again
  with the same arguments; the consumed half is skipped.

## 8. Reconstruction

- `assignments(persistence, tenant, vehicle_id=, driver_id=)`: the current records.
- `history(persistence, tenant, known_at=r)`: every assignment as known at recording
  instant `r`. A record created after `r` is absent; a transition recorded after `r`
  has not happened; `valid_to` is known only once the end is recorded.
- `effective_at(persistence, tenant, t, known_at=r)`: the assignments in force at
  effective instant `t`, as known at `r`. Only activated assignments count.
- `assignment_open(persistence, vehicle)`: the guard input of the vehicle chart.

Because nothing is overwritten (ASG-4), `history(known_at=r)` returns the same answer
before and after any later change.

## 9. Assumptions

- **A1.** An assignment is driver to vehicle (specification glossary and 4.5). There is
  no assignment of a vehicle to a fleet or a customer: fleet membership is configured
  and fixed (FLEET-R2), and the tenant is the owner of every record.
- **A2.** A fact is recorded at or after its effective instant, as FLEET-T4 states for
  transactions. A `scheduled` assignment may start in the future; activating or ending
  one ahead of time is refused.
- **A3.** A `scheduled` assignment occupies its interval, so a plan cannot overlap
  another plan or a period in force. Its end is open until it ends, so a later start
  of the same vehicle or driver waits until it ends.
- **A4.** A transfer starts at the instant its predecessor ends (coincident boundary),
  never after: a gap is an end followed by a new assignment without `transferred_from`.
- **A5.** Licence class is not checked against the vehicle: the specification states no
  such invariant.

## 10. Not in v1

- The `entity.fleet_assignment` dataset of the export ([export.md](export.md), #777) has one
  row per assignment with `assignment_id`, `tenant_id`, `vehicle_id`, `driver_id`,
  `state`, `valid_from`, `valid_to`, `transferred_from` and the bookkeeping columns,
  with recording times derived from the transition events. The dataset-v1 fixtures are
  unchanged.
- The workload reconciler (#772, [workload.md](workload.md)) activates one assignment per
  staffed vehicle; it schedules no end.
- Trips (#766) must start and end inside their assignment (FLEET-T2); ASG-5 is the
  part enforced here, and the trip lifecycle enforces the rest
  ([trip-lifecycle.md](trip-lifecycle.md), TRIP-1 and TRIP-2).
