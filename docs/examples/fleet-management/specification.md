# Fleet Management Domain Specification

## Status

**Specification only (v1.0). Not implemented, not registered in the domain catalog.**

- **Issue:** #762 (first child of #759, under the #758 umbrella)
- **Version:** 1.0. A change that renames a term, changes an ownership or a
  cardinality, or removes an invariant is a new major version of this document.
  Adding a term, an invariant or an ambiguity is a minor version.
- **Related:** [ADR-0012](../../architecture/decisions/adr-0012-seeded-domain-workload-generation.md)
  and [TRD-0007](../../technical/requirements/trd-0007-seeded-domain-workload-mode.md)
  (workload mode), [ADR-0013](../../architecture/decisions/adr-0013-canonical-export-contract.md)
  and the [canonical export contract](../../architecture/canonical-export-contract.md),
  [MRO](../mro/specification.md), [Logistics & Transport](../logistics/specification.md),
  [Cards & Payments](../cards-payments/specification.md),
  [dataset contract](dataset.md) (#770).

This document fixes the vocabulary, aggregate boundaries, identifiers, timestamps
and invariants of the Fleet Management domain. Entities (#763), assignment history
(#764), the vehicle lifecycle (#765), the trip lifecycle (#766), fuel and toll
transactions (#767), MRO composition (#768) and integrated scenarios (#769) implement
it. Those issues own the exact StateChart states, commands and attribute lists. This
document owns what they must agree on.

It contains no metric, KPI or formula. Fuel efficiency, utilization, idle time, cost
per kilometre and similar measures are downstream analytics on exported data. They
are outside SOSE (#758, section 7).

## 1. Purpose and scope

The domain models the operation of road vehicles that a customer organization owns
or operates: which driver drives which vehicle and when, the trips the vehicles make,
what the vehicles' devices report, the fuel and toll charges that third parties
record against the vehicles, and the maintenance that takes vehicles out of service.

The domain is the causal source of a synthetic dataset (#760). Every record the
dataset contains must come from a simulated process step (a StateChart transition, a
durable command or a recorded observation), never from a row generator.

Inside the domain:

- tenants (customers), fleets, vehicles and drivers;
- the time-bounded assignment of drivers to vehicles;
- trips;
- telemetry observations;
- fuel transactions and toll transactions as recorded third-party facts;
- the link between a vehicle and the maintenance work orders that MRO executes.

Outside the domain:

- shipments, cargo, hubs, routing and delivery (Logistics & Transport);
- payment authorization, capture, settlement, refunds and disputes (Cards & Payments);
- the maintenance work-order lifecycle, technicians, bays and spare parts (MRO);
- route optimization, geospatial road networks, map matching;
- payroll, driver hours-of-service compliance, insurance, leasing contracts;
- metrics, KPIs, Medallion layers and analytical pipelines.

## 2. Operational story

A tenant operates one or more fleets. Each fleet groups vehicles. The tenant employs
drivers. Before a driver may operate a vehicle, the tenant assigns the driver to the
vehicle for a time interval. While assigned, the driver takes the vehicle on trips. A
trip starts when the vehicle departs and ends when it arrives.

A telematics device on the vehicle reports observations (position, odometer, speed,
fuel level, ignition) at sampling instants, whether the vehicle is on a trip or not.
The device does not know about trips or drivers.

Drivers buy fuel with a fuel card. The card issuer records a fuel transaction: the
station, the quantity sold, the amount, the card, and the vehicle that the purchase
is attributed to. Toll operators record a toll transaction when a vehicle's tag or
plate passes a toll point. Both records describe what a third party recorded. A fuel
purchase is not fuel consumption, and a toll transaction does not identify a trip.

When a vehicle needs maintenance, the domain raises a maintenance work order, which
MRO executes. While the work order is in progress the vehicle is out of service and
takes no trips.

## 3. Glossary

| Term | Definition |
|---|---|
| Tenant | A customer organization of the fleet-management service. It owns fleets, vehicles, drivers and all their records. Synonym: customer. |
| Fleet | A tenant-defined group of vehicles, for example by depot or business unit. |
| Vehicle | A physical road vehicle operated by a tenant. |
| Driver | A person a tenant authorizes to drive its vehicles. |
| Assignment | The authorization of one driver to operate one vehicle during a half-open time interval. |
| Trip | One movement of one vehicle from a departure to an arrival, under one assignment. |
| Telemetry observation | One immutable sample a vehicle's device reports for one channel at one instant. |
| Fuel transaction | One immutable fuel purchase record from a card issuer, attributed to a vehicle. |
| Toll transaction | One immutable toll charge record from a toll operator, attributed to a vehicle. |
| Maintenance work order | An MRO `WorkOrder` raised for a vehicle. MRO owns its lifecycle. |
| Configured attribute | A value set when an entity is created, from configuration or a seeded draw. It changes only through an explicit domain command. |
| Observed evidence | An immutable record of what a device or third party reported. It is never edited, and a correction is a new record. |
| Lifecycle state | The current StateChart state of an entity, changed only by transitions. |
| Derived state | A value computed from other records by a declared rule. It is never stored as if it were observed. |
| Logical time | The SOSE simulation clock. Every Fleet timestamp is logical time. |

## 4. Entities and aggregates

Each entity below lists its aggregate, identity, attribute classes and what it does
not own. "Aggregate" is the consistency boundary: one transaction changes at most the
entities of one aggregate, plus immutable records it appends.

### 4.1 Tenant

- **Aggregate:** root of the tenant aggregate. Every other Fleet entity is
  tenant-scoped.
- **Identity:** `tenant_id`, a deterministic ID (recipe in [dataset.md](dataset.md),
  section 4).
- **Configured attributes:** a synthetic display label and the currency of its
  transactions.
- **Lifecycle:** none in v1. A tenant exists for the whole dataset horizon.
- **Does not own:** another tenant's records. No record references two tenants.

### 4.2 Fleet

- **Aggregate:** part of the tenant aggregate.
- **Identity:** `fleet_id`, deterministic, scoped by `tenant_id`.
- **Configured attributes:** a synthetic label.
- **Lifecycle:** none in v1.
- **Does not own:** vehicle lifecycles, drivers.

### 4.3 Vehicle

- **Aggregate:** root of the vehicle aggregate (its lifecycle and its link to
  maintenance work orders).
- **Identity:** `vehicle_id`, deterministic, scoped by `tenant_id`. The plate and VIN
  are configured attributes, not identity: a vehicle can be re-plated.
- **Configured attributes:** `fleet_id`, vehicle class, fuel type, tank capacity,
  plate, VIN, initial odometer.
- **Lifecycle state:** operational status (for example in service, out of service,
  in maintenance, retired). Exact states: #765.
- **Does not own:** drivers, trips, telemetry, transactions, the work-order lifecycle.

### 4.4 Driver

- **Aggregate:** root of the driver aggregate.
- **Identity:** `driver_id`, deterministic, scoped by `tenant_id`.
- **Configured attributes:** synthetic label, home `fleet_id` (optional), licence
  class, licence validity interval.
- **Lifecycle:** none in v1. Availability is expressed by assignments.
- **Does not own:** vehicles, trips.

### 4.5 Assignment

- **Aggregate:** root of its own aggregate. It references one vehicle and one driver.
- **Identity:** `assignment_id`, deterministic, scoped by `tenant_id` and the ordinal
  of the assignment.
- **Configured attributes:** `vehicle_id`, `driver_id`, `valid_from`, `valid_to`
  (`null` while open).
- **Lifecycle state:** scheduled, active, ended or cancelled, or equivalent. Exact
  states and the history model: #764.
- **Does not own:** the trips made under it.

### 4.6 Trip

- **Aggregate:** root of its own aggregate.
- **Identity:** `trip_id`, deterministic, scoped by `vehicle_id` and the trip ordinal.
- **Configured attributes:** `vehicle_id`, `assignment_id` (and through it the
  driver), the planned origin and destination labels.
- **Lifecycle state:** planned, in progress, completed, cancelled or equivalent.
  Exact states: #766.
- **Timestamps:** `departed_at` and `arrived_at` are recorded by the transitions that
  start and end the trip.
- **Does not own:** telemetry, fuel or toll transactions. They are correlated to a
  trip only by a derived rule (section 6.4).

### 4.7 Telemetry observation

- **Aggregate:** an immutable record appended to the vehicle aggregate.
- **Identity:** `observation_id`, deterministic over `vehicle_id`, channel and the
  sample ordinal.
- **Observed evidence:** `vehicle_id`, `channel` (position, odometer, speed,
  fuel_level, ignition), `observed_at`, `value`.
- **Lifecycle:** none.
- **Does not carry:** `trip_id` or `driver_id`. The device does not know them.

### 4.8 Fuel transaction

- **Aggregate:** an immutable record appended to the tenant aggregate.
- **Identity:** `fuel_transaction_id`, deterministic, scoped by `tenant_id`.
- **Observed evidence:** attributed `vehicle_id`, card reference, `driver_id` when the
  card identifies one, station label, fuel type, quantity sold, amount and currency,
  `occurred_at`, `recorded_at`.
- **Lifecycle:** none. A reversal, if modeled, is a new record (#767,
  [transactions.md](transactions.md)).
- **Is not:** fuel consumption, a tank-level change, or a payment lifecycle.

### 4.9 Toll transaction

- **Aggregate:** an immutable record appended to the tenant aggregate.
- **Identity:** `toll_transaction_id`, deterministic, scoped by `tenant_id`.
- **Observed evidence:** attributed `vehicle_id`, tag or plate reference, toll point
  label, amount and currency, `occurred_at`, `posted_at`.
- **Lifecycle:** none.
- **Is not:** a trip identifier. It does not carry `trip_id`.

### 4.10 Maintenance work order

- **Aggregate:** MRO's `WorkOrder` aggregate. Fleet owns only the association of a
  work order with a vehicle and the effect on the vehicle's lifecycle.
- **Identity:** the MRO work-order ID. Fleet does not mint a second identity for it.
- **Lifecycle state:** MRO's `WorkOrder` StateChart, unchanged
  ([MRO specification, section 5.1](../mro/specification.md)).
- **Composition:** #768.

## 5. Relations and cardinality

```mermaid
erDiagram
    TENANT ||--|{ FLEET : "owns"
    TENANT ||--o{ VEHICLE : "operates"
    TENANT ||--o{ DRIVER : "employs"
    FLEET ||--o{ VEHICLE : "groups"
    VEHICLE ||--o{ ASSIGNMENT : "assigned in"
    DRIVER ||--o{ ASSIGNMENT : "assigned in"
    ASSIGNMENT ||--o{ TRIP : "authorizes"
    VEHICLE ||--o{ TRIP : "makes"
    VEHICLE ||--o{ TELEMETRY_OBSERVATION : "reports"
    VEHICLE ||--o{ FUEL_TRANSACTION : "attributed"
    VEHICLE ||--o{ TOLL_TRANSACTION : "attributed"
    VEHICLE ||--o{ MAINTENANCE_WORK_ORDER : "maintained by (MRO)"
```

| Relation | Cardinality | Held by | Kind |
|---|---|---|---|
| Tenant to fleet | 1 to 1..N | `Fleet.tenant_id` | configured |
| Tenant to vehicle, driver | 1 to 0..N | `tenant_id` on each | configured |
| Fleet to vehicle | 1 to 0..N; a vehicle is in exactly one fleet | `Vehicle.fleet_id` | configured |
| Vehicle, driver to assignment | 1 to 0..N each; one assignment has one vehicle and one driver | `Assignment.vehicle_id`, `Assignment.driver_id` | configured |
| Assignment to trip | 1 to 0..N; a trip has exactly one assignment | `Trip.assignment_id` | configured |
| Vehicle to trip | 1 to 0..N | `Trip.vehicle_id` | configured, must equal the assignment's vehicle |
| Vehicle to telemetry observation | 1 to 0..N | `vehicle_id` | observed |
| Vehicle to fuel, toll transaction | 0..1 to 0..N; the attribution can be missing or wrong | attributed `vehicle_id` | observed |
| Vehicle to maintenance work order | 1 to 0..N | Fleet-side association (#768) | composition |
| Trip to telemetry, fuel, toll | none stored | derived rule only | derived |

No relation crosses tenants. Every reference is by deterministic ID, never by label,
plate or VIN.

## 6. Configured, observed and derived

### 6.1 Classes

| Class | Examples | Changed by | Export role (canonical export contract, section 5) |
|---|---|---|---|
| Configured attribute | vehicle class, tank capacity, fleet membership, assignment interval | creation, or an explicit domain command | `authoritative` |
| Lifecycle state | vehicle status, trip state, assignment state | a StateChart transition | `authoritative` (state); `derived` (state entry times) |
| Observed evidence | telemetry value, fuel quantity sold, toll amount | never: appended once | `authoritative` |
| Derived state | "vehicle on a trip at t", the trip a toll falls into | a declared rule over other records | `derived` or `projected` |

### 6.2 Rules

1. Observed evidence is never rewritten into state. A fuel-level reading does not set
   a vehicle attribute, and a fuel purchase does not change a tank level.
2. Lifecycle state is never inferred from observed evidence. A vehicle whose ignition
   is on is not "on a trip" unless the trip lifecycle says so.
3. A derived value states its rule, and is exported in its own column, never in the
   column of the value it is derived from.
4. The absence of an observation is not evidence. A telemetry gap does not mean the
   vehicle stood still.

### 6.3 Events that change state

Lifecycle changes are `entity.state_transition` events of Vehicle, Assignment, Trip
and MRO WorkOrder. Telemetry, fuel and toll records are appended by the process step
that causes them (a trip in progress causes position samples, a fuel stop causes a
fuel transaction), and each carries the causal metadata of that step.

### 6.4 Correlation rules that are derived, not stored

- A telemetry observation falls into a trip when its `observed_at` is inside the
  trip's `[departed_at, arrived_at)` and the vehicle matches.
- A toll transaction may be correlated to a trip by the same rule on `occurred_at`.
  The correlation can be empty or ambiguous; it is a projection.
- A fuel transaction may be correlated to the driver of the assignment active at its
  `occurred_at`. It is not consumption on any trip.

## 7. Lifecycle boundaries

| Entity | Lifecycle | Begins | Ends | Owner of states |
|---|---|---|---|---|
| Tenant, Fleet, Driver | none in v1 | dataset start | dataset end | n/a |
| Vehicle | operational status | commissioning (creation) | retirement, or horizon end | #765 |
| Assignment | assignment interval | scheduling of the assignment | end or cancellation | #764 |
| Trip | trip | planning of the trip | arrival or cancellation | #766 |
| Maintenance work order | MRO `WorkOrder` | Fleet raises it for a vehicle | MRO closes or cancels it | MRO (#768 composes) |
| Telemetry, fuel, toll | none (immutable) | appended once | n/a | #767, #774 |

The horizon end is not a lifecycle event. An entity still active at the horizon end
stays in its current state; the dataset does not close it.

## 8. Identifiers and timestamps

### 8.1 Identifiers

- Every Fleet identity is a `deterministic_id` (`src/sose/core/identity.py`) over
  logical parts: the kind, the parent identity, and an ordinal or natural key. Never
  a random UUID, a wall-clock value, a file path or a worker index.
- Identities are scoped by their parent aggregate as in section 4, so two tenants,
  two datasets or two jobs never collide.
- The recipes of the dataset, job and tenant identities are fixed by
  [dataset.md](dataset.md). The recipes of the other entities are fixed by the issue
  that introduces them (#763, #764, #766, #767, #774), and follow the same rule.
- External identifiers (plate, VIN, card number, tag) are synthetic configured or
  observed attributes. They are not keys and need not be unique over time.

### 8.2 Timestamps

- Every timestamp is SOSE logical time, timezone-aware, offset kept, as in the
  canonical export contract (section 7). None comes from the wall clock.
- `occurred_at`: when the fact happened in the simulated world.
- `observed_at`: the instant a device sampled a telemetry value.
- `recorded_at` (fuel) and `posted_at` (toll): when the third party recorded the
  fact. It is at or after `occurred_at` and may fall after the horizon end; a record
  posted after the horizon end is not in the dataset.
- `departed_at`, `arrived_at`: set by the trip transitions.
- `valid_from`, `valid_to`: a half-open interval `[valid_from, valid_to)`.
  `valid_to = null` means open at the cut.
- `created_at`, `updated_at`: entity bookkeeping, as in the canonical export.
- Ordering of facts uses logical time, then a deterministic key. Never insertion or
  file order.

## 9. Invariants

Hard invariants hold for every record the generator produces. A dataset may contain a
record that violates one only as a declared, labelled anomaly (#776); an unlabelled
violation is a generator bug. The batch validator ([validation.md](validation.md), #775)
checks the hard rules on a stored tenant partition and its telemetry, and tells a
violation from an unresolved association and from a flagged anomaly. Plausibility rules are expectations a valid record
normally meets; a record outside them is legal but rare, and no generator code may
rely on it.

### 9.1 Relational (hard)

- **FLEET-R1:** Every record belongs to exactly one tenant, and every reference it
  holds points to an entity of the same tenant.
- **FLEET-R2:** A vehicle belongs to exactly one fleet at every instant of the
  horizon. In v1 the fleet membership does not change.
- **FLEET-R3:** An assignment references one existing vehicle and one existing
  driver.
- **FLEET-R4:** A trip references one assignment, and `Trip.vehicle_id` equals the
  assignment's vehicle.
- **FLEET-R5:** A maintenance work order linked to a vehicle is an MRO `WorkOrder`;
  Fleet never creates a work-order record of its own.
- **FLEET-R6:** Every record has a causal origin in the simulation: a transition, a
  durable command or the process step that appended it.

### 9.2 Temporal (hard)

- **FLEET-T1:** An assignment has `valid_from < valid_to` when `valid_to` is set.
- **FLEET-T2:** A trip has `departed_at <= arrived_at`, and both lie within its
  assignment's interval.
- **FLEET-T3:** No record of a vehicle (assignment, trip, observation, transaction)
  occurs before the vehicle exists or after it is retired.
- **FLEET-T4:** `recorded_at >= occurred_at` for a fuel transaction, and
  `posted_at >= occurred_at` for a toll transaction.
- **FLEET-T5:** For one vehicle and one channel, telemetry `observed_at` values are
  strictly increasing.

### 9.3 Exclusivity (hard)

- **FLEET-X1:** A vehicle has at most one active assignment at any instant.
- **FLEET-X2:** A driver has at most one active assignment at any instant.
- **FLEET-X3:** A vehicle has at most one trip in progress at any instant.
- **FLEET-X4:** A vehicle has no trip in progress while one of its maintenance work
  orders is in progress.

### 9.4 Plausibility (soft)

- **FLEET-P1:** The quantity of one fuel transaction is at most the attributed
  vehicle's tank capacity, and its fuel type matches the vehicle's.
- **FLEET-P2:** Odometer observations of one vehicle do not decrease.
- **FLEET-P3:** A toll transaction's `occurred_at` falls inside a trip of the
  attributed vehicle.

## 10. Domain boundaries

### 10.1 MRO

- MRO owns the `WorkOrder` lifecycle, technicians, maintenance bays and spare parts.
  Fleet reuses them and does not copy or extend the `WorkOrder` StateChart.
- Fleet owns the decision to raise a work order for a vehicle, the association of the
  work order with the vehicle, and the effect on the vehicle's operational status
  (FLEET-X4).
- MRO's `WorkOrder` has no vehicle attribute today. The association is held on the
  Fleet side, by an immutable `fleet_maintenance` record, without changing MRO's
  canonical mode (#768, [maintenance.md](maintenance.md)).

### 10.2 Logistics & Transport

- Logistics owns shipments, delivery attempts, hubs, line-haul and last-mile
  delivery. Its specification excludes fleet maintenance.
- A Fleet trip is a movement of a vehicle. It is not a shipment, carries no cargo
  record, and has no delivery outcome.
- Fleet does not model routing, hub capacity or courier capacity. Linking a Logistics
  transfer to a Fleet trip is a future cross-domain composition, out of scope here.

### 10.3 Cards & Payments

- Cards & Payments owns authorization, capture, settlement, reversal, refund and
  dispute.
- Fleet records a fuel or toll transaction as a fact reported by its issuer or
  operator. It has no authorization or settlement state, and Fleet does not reconcile
  it against a payment.
- Fleet does not model card fraud. A suspicious transaction appears only as a
  declared anomaly (#776).

## 11. Ambiguities the domain does not resolve

These are recorded so that later issues do not resolve them silently. A later issue
may resolve one only by stating the rule in this document (a minor version).

1. **Team driving.** Two drivers on one vehicle at once violates FLEET-X1 as written.
   v1 does not model it.
2. **Fleet transfer.** A vehicle that moves between fleets would need a temporal
   membership like assignments. v1 fixes membership (FLEET-R2).
3. **Shared fuel cards.** A card used for several vehicles makes the attributed
   `vehicle_id` unreliable. The record keeps the attribution as reported; nothing
   corrects it.
4. **Fuel not put in the attributed vehicle.** A purchase into a container or another
   vehicle is indistinguishable from a normal purchase. Fuel transactions never imply
   consumption.
5. **Toll outside a known trip.** A toll can be recorded while no trip is in progress
   (an untracked movement, a cloned tag, a late or wrong posting). FLEET-P3 is soft
   for this reason.
6. **Telemetry gaps and device replacement.** A missing sample, a device swap or an
   odometer reset are not resolved by the domain. FLEET-P2 is soft for this reason.
7. **Currency and price.** Amounts are recorded in the tenant's currency. There is no
   exchange rate and no reference price.
8. **Local time.** The domain has no tenant time zone. Day boundaries, shifts and
   business hours are downstream interpretations of logical time.
9. **Ownership form.** Owned, leased and rented vehicles are not distinguished.

## 12. Non-goals

- No metric, KPI, formula, aggregate or score is part of this specification.
- No table is shaped for a metric. Datasets follow entities and records.
- No Bronze, Silver or Gold layer, dbt model or analytical reconciliation.

## 13. Evidence

`tests/unit/sose/examples/fleet_management/test_fleet_specification.py` checks that
this document keeps its required sections, defines every entity of section 4 in the
glossary, keeps unique invariant identifiers, states the three domain boundaries, and
has no metric section.
