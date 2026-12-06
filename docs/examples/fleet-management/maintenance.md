# Fleet maintenance composed with MRO (v1)

- **Status:** Implemented. Run by the workload mode ([workload.md](workload.md), #772)
  and exported with a workload run ([export.md](export.md), #777).
- **Issue:** #768 (child of #759, under the #758 umbrella)
- **Code:** `src/sose/examples/fleet_management/maintenance.py` (association record,
  composed registry, unavailability windows), `maintenance_lifecycle.py` (raise, link,
  reconcile through the `Engine`)
- **Builds on:** the [specification](specification.md) (#762, sections 4.10, 9 and
  10.1), the [entities](entities.md) (#763), the [vehicle lifecycle](vehicle-lifecycle.md)
  (#765), the [assignment history](assignment-history.md) (#764) and the
  [MRO domain](../mro/specification.md), unchanged
- **Tests:** `tests/unit/sose/examples/fleet_management/test_fleet_maintenance.py`,
  `tests/integration/sose/examples/fleet_management/test_fleet_maintenance_composition.py`

A vehicle that needs maintenance goes to MRO. MRO does the work; Fleet only decides
that the vehicle goes, records which MRO work order it went for, and reflects the
work order's outcome on the vehicle's operational status. Nothing of MRO is copied,
extended or changed.

## 1. Ownership

| Concern | Owner | Where |
|---|---|---|
| `WorkOrder` and `PartDemand` records, their StateCharts, release, material, technicians, bays, spare parts, interruption, closure, cancellation | MRO | `sose.examples.mro` (unchanged) |
| The decision to send a vehicle to maintenance | Fleet | `raise_work_order`, `link_work_order`, or the fault triage (#765) |
| The association of one work order with one vehicle | Fleet | the `fleet_maintenance` record |
| The vehicle's status while the work order runs (FLEET-X4) | Fleet | `VehicleChart` (`schedule_maintenance`, `request_maintenance`, `maintenance_completed`) |
| The unavailability windows | derived | `windows`, `window_at` |

`build_composed_registry()` is the composition: the Fleet registry plus MRO's
`WorkOrderChart` and `PartDemandChart`, imported from `sose.examples.mro.statecharts`.
One `Engine` built on it runs both domains on one store, under one owner and one
logical clock; MRO's reconcilers (`reconcile_start`, `reconcile_complete`,
`release_capacity`, ...) take that engine as they take MRO's own. No Fleet module
dispatches a `work_order` or `part_demand` event, and no Fleet module defines a chart
with MRO's states (a unit test checks the second).

This is a composition of two example domains inside one runtime, not a PC6 boundary
composition (`sose.composition`, separate owners and boundary messages). The Fleet and
MRO records share the store and the owner, as the specification's aggregate rules
allow (section 4: one transaction changes one aggregate plus the immutable records it
appends).

## 2. The association

A `fleet_maintenance` entity (`FleetMaintenance`) is the Fleet-side association that
the specification left to this issue (section 10.1). It holds:

| Attribute | Meaning |
|---|---|
| `tenant_id` | the vehicle's tenant (FLEET-R1); MRO records carry no tenant |
| `ordinal` | 0-based number of the association over the vehicle |
| `vehicle_id` | the vehicle |
| `work_order_id` | the MRO `WorkOrder` identity, unchanged (specification 4.10) |
| `part_demand_id` | the MRO `PartDemand`, only when Fleet raised the work order |
| `reason` | `scheduled` (maintenance fell due) or `fault` (the triage's `request_maintenance`) |
| `window` | 0-based index of the vehicle's maintenance window it belongs to (section 5) |

Identity: `maintenance_id(vehicle_id, ordinal)`, a `deterministic_id` of kind
`sose.fleet.maintenance`. It identifies the association, not the work order: Fleet
mints no second identity for an MRO record (FLEET-R5). The record has no lifecycle
(empty state), is saved once and never changed.

Rules, checked before anything is written:

- **MNT-1:** a work order is associated with at most one vehicle, ever.
- **MNT-2:** a work order that is already `completed`, `closed` or `cancelled` cannot
  be associated.
- **MNT-3:** a vehicle's current window holds at most one unsettled work order, and a
  done one ends the window: a new association waits for `reconcile_maintenance`.
- **MNT-4:** `reason = fault` needs the vehicle in `under_maintenance` (the triage put
  it there); `reason = scheduled` needs it `available`, `assigned` or already
  `under_maintenance`. `unavailable`, `in_operation` and `retired` vehicles are
  refused.

## 3. Taking a vehicle to MRO

- `raise_work_order(engine, vehicle, ordinal=n, reason=..., priority=..., part_sku=...,
  quantity=...)` records a new MRO `WorkOrder` in `planned` and its `PartDemand` in
  `open`, with MRO's attributes (`priority`, `part_sku`, `quantity`; `sku`,
  `quantity`), using MRO's entity classes and the entity factory, keyed by the
  association. From there MRO's process drives them.
- `link_work_order(engine, vehicle, work_order_id, ordinal=n, reason=...)` associates a
  work order that MRO already holds, for example MRO's own reference work order
  (`seed_reference`). The work order is not touched.

Both run the same two steps: first the vehicle leaves service by `schedule_maintenance`
(skipped when the fault triage already moved it to `under_maintenance`), then one
transaction saves the association, with the new MRO records when Fleet raised them.
A vehicle is therefore never in service while one of its work orders is open
(FLEET-X4), and an MRO record raised by Fleet always has its association.

## 4. Returning to service

`reconcile_maintenance(engine, vehicle)` reads the MRO state of the last work order of
the vehicle's current window and returns:

| Outcome | Work order | Vehicle |
|---|---|---|
| `not_in_maintenance` | n/a | not `under_maintenance`; nothing to do |
| `unlinked` | none associated with this window yet | stays `under_maintenance` |
| `waiting` | `planned`, `released`, `waiting_material`, `waiting_resource`, `in_progress` or `interrupted` | stays `under_maintenance` |
| `cancelled` | `cancelled` | stays `under_maintenance` until Fleet associates a successor (next ordinal, same window) |
| `returned` | `completed` or `closed` | `maintenance_completed` is dispatched: back to `assigned` if an assignment is still open, else `available` (VEH-5) |

The vehicle returns when the work is `completed`; MRO's `close` is administrative and
does not hold the vehicle. The return command is caused by MRO's `complete`
transition event, so it joins the work order's correlation (MRO's flow correlation for
the reference work order).

A cancelled work order needs no new vehicle event: the vehicle stays out of service,
because the reason it went (a due date, a fault) has not gone away. The
`vehicle-lifecycle.md` note that #768 "adds one if the composition needs it" is
answered: it does not.

## 5. Unavailability windows

A maintenance window is one stretch the vehicle spent `under_maintenance`, read from
the vehicle's own `entity.state_transition` events: it starts at the entry
(`schedule_maintenance` or `request_maintenance`) and ends at the exit
(`maintenance_completed`), half-open, `end = None` while it lasts. The window index is
the count of earlier entries; each association stores the index of the window it was
made in, so `windows(persistence, vehicle)` lists every window with its work orders
(a cancelled one followed by its successor) and `window_at(persistence, vehicle, at)`
answers whether the vehicle was out of service for maintenance at `at`. Nothing is
stored for a window: it is derived state (specification, section 6), recomputed from
recorded transitions on every adapter.

## 6. Durability, replay and restart

- Every vehicle command is keyed by the association and the event
  (`("fleet.maintenance", maintenance_id, "vehicle", event)`) and dispatched with
  `once=True`, so a redelivery commits nothing (#811).
- Calling `raise_work_order` / `link_work_order` again with the same ordinal returns the
  stored association; the same ordinal for another work order or reason is refused.
- A process that dies between the vehicle step and the association transaction leaves
  the vehicle `under_maintenance` with no association; rerunning the same call, also
  on a reopened store, saves it in the same window.
- The integration tests run the reference MRO flow, cancellation and successor, the
  fault path, replay and an interrupted step with restart on memory, SQLite
  incremental and PostgreSQL. With MRO's reference work order linked to a vehicle,
  MRO's transitions are exactly those `run_happy_path` produces alone.

## 7. Dependencies

- **#762** (specification) and **#763** (entities): the association follows their
  identity, tenant and attribute rules.
- **#765** (vehicle lifecycle): the three vehicle events above; the vehicle chart is
  unchanged.
- **#764** (assignments): `assignment_open` is read from the assignments for every
  vehicle event, so a vehicle returns to `assigned` when its assignment stayed open.
- **#766** (trips), not required: the vehicle chart already refuses
  `schedule_maintenance` in `in_operation`, so no trip is in progress during a window
  (FLEET-X4). A trip-aware check, and integrated scenarios that time maintenance
  against trips, belong to #769.
- **MRO**: `WorkOrder`, `PartDemand`, their charts and `PART_SKU`, imported.

## 8. MRO gaps and limitations

Recorded instead of being fixed by copying MRO:

1. **Single reference flow.** MRO's process reconcilers drive one reference work order:
   fixed spare-part lot and request ids (`part-lot-1`, `consume-spare-part-1`,
   `seed-spare-parts`) and one flow correlation id. Several Fleet-raised work orders
   cannot run through them concurrently; in v1 they are driven through MRO's own chart
   events. Multi-asset planning is outside MRO's slice (MRO specification, section 1).
2. **No asset on the work order.** MRO's `WorkOrder` has no vehicle or asset
   attribute; the association lives on the Fleet side only.
3. **No tenant on MRO records.** MRO is single-owner; tenant isolation of maintenance
   holds through the association, not through the work order.
4. **No release scheduling for raised work orders.** `seed_reference` schedules the
   reference work order's `release`; nothing schedules it for a raised one. Whoever
   runs MRO's process releases it.
5. **Workload and export.** The workload reconciler runs the composition on a tick
   (#772) and the export writes `entity.fleet_maintenance` ([export.md](export.md),
   #777); integrated scenarios are #769.
6. **No interruption feedback.** An MRO interruption (emergency preemption) keeps the
   vehicle `under_maintenance`; the vehicle has no finer state for it.
