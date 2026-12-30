# Warehouse Management reference domain

## Purpose

This example models the operational state behind a modern warehouse-management UI. A 2D dashboard, spreadsheet, 3D scene, digital-twin viewer, or game-like React Three Fiber frontend can all project the same durable model; presentation is intentionally outside the domain contract.

The example is broader than `warehouse_fulfillment`. `warehouse_fulfillment` models order allocation, picking, packing, and shipping. `warehouse_management` models multi-site material movement and physical handling capacity: sites, stock positions, trucks, docks, forklifts, shipment timelines, and on-time completion.

## Persistent entities

- `warehouse_management_site` — warehouse/DC operational status.
- `warehouse_management_dock` — destination dock availability and occupancy.
- `warehouse_management_truck` — vehicle progress from scheduled departure through dock release.
- `warehouse_management_forklift` — material-handling capacity at the destination site.
- `warehouse_management_stock` — SKU quantity by site, including transfer reservation.
- `warehouse_management_shipment` — inter-site transfer lifecycle and timestamps.

## Entity relationships

```mermaid
erDiagram
    WAREHOUSE_SITE ||--o{ DOCK : owns
    WAREHOUSE_SITE ||--o{ FORKLIFT : owns
    WAREHOUSE_SITE ||--o{ STOCK_POSITION : holds
    WAREHOUSE_SITE ||--o{ SHIPMENT : originates
    WAREHOUSE_SITE ||--o{ SHIPMENT : receives
    TRUCK ||--o{ SHIPMENT : carries
    SHIPMENT }o--o| DOCK : occupies
    SHIPMENT }o--o| FORKLIFT : uses
```

## State charts

### Shipment

```mermaid
stateDiagram-v2
    [*] --> planned
    planned --> in_transit: start_transit
    in_transit --> arrived: arrive
    arrived --> delayed: delay / no dock
    delayed --> arrived: resume
    arrived --> docked: dock
    docked --> handling: start_handling
    handling --> completed: complete
    completed --> [*]
```

### Truck

```mermaid
stateDiagram-v2
    [*] --> scheduled
    scheduled --> in_transit: depart_origin
    in_transit --> waiting_dock: wait_for_dock
    in_transit --> docked: dock
    waiting_dock --> docked: dock
    docked --> released: release
    released --> [*]
```

### Dock

```mermaid
stateDiagram-v2
    [*] --> available
    available --> reserved: reserve
    reserved --> occupied: occupy
    reserved --> available: release
    occupied --> available: release
```

### Forklift

```mermaid
stateDiagram-v2
    [*] --> available
    available --> assigned: assign
    assigned --> available: release
```

## Reference process

```mermaid
flowchart LR
    A[Plan inter-site shipment] --> B{Origin stock sufficient?}
    B -- no --> X[Remain planned / no side effects]
    B -- yes --> C[Reserve stock and depart]
    C --> D[Truck arrives at destination]
    D --> E{Dock available?}
    E -- no --> F[Truck waits and shipment becomes delayed]
    F --> E
    E -- yes --> G[Reserve + occupy dock]
    G --> H{Forklift available?}
    H -- no --> I[Remain docked with dock ownership]
    I --> H
    H -- yes --> J[Assign forklift and handle load]
    J --> K[Move stock to destination]
    K --> L[Release forklift, dock, and truck]
    L --> M[Completed shipment + KPI projection]
```

## Happy path

1. Origin and destination sites are operational.
2. Origin stock is sufficient for the transfer quantity.
3. The shipment reserves the quantity and the truck enters transit.
4. An available destination dock is reserved and occupied on arrival.
5. An available forklift is assigned.
6. Completion decrements origin on-hand/reserved stock, increments destination on-hand stock, and releases physical capacity.
7. `shipment_kpis()` derives completion, lead time, lateness, and on-time status from persisted timestamps.

## Sad paths and recovery boundaries

- **Insufficient stock** — transfer does not start; stock, shipment, and truck states remain unchanged.
- **No dock capacity** — truck moves to `waiting_dock`; shipment moves to `delayed`; no forklift is consumed.
- **No forklift capacity** — truck and shipment retain dock ownership while the shipment remains `docked`.
- **Corrupt handling ownership** — completing a `handling` shipment without both dock and forklift ownership raises rather than silently moving stock.
- **Inconsistent reserved stock** — completion rejects a quantity larger than durable reserved/on-hand stock.
- **Replay** — terminal completion and already-advanced lifecycle calls are side-effect safe where supported by the public operations.

### Durable phase markers

The transfer intentionally persists phase ownership separately from lifecycle state so a process crash between durable writes can be reconciled without duplicating business effects:

- `stock_reserved` records that origin stock has already been reserved. If a crash occurs before the shipment or truck transition commits, retry finishes the missing lifecycle transition without reserving the quantity again.
- `stock_moved` records that the inter-site quantity has already moved. If a crash occurs before the shipment reaches `completed`, retry performs only the missing terminal transition and does not decrement/increment stock twice.
- `resources_released` records that forklift, dock, and truck cleanup has completed. A `completed` shipment remains reconcilable until all physical capacity is durably released.

The recurring reconciler therefore treats partial combinations such as `shipment=in_transit` with `truck=scheduled` as recovery states rather than ordinary forward-progress states.

## KPIs and projection boundary

The canonical KPI projection currently exposes:

- shipment state;
- completed flag;
- on-time flag;
- lead time in seconds;
- lateness in seconds;
- assigned dock;
- assigned forklift.

These values are intended to feed any presentation layer. A 3D warehouse scene may render each site, dock, truck, forklift, stock position, and shipment as a clickable object, but it must not become the source of business truth.

## Configuration

The reference job exposes:

- origin on-hand stock;
- transfer quantity;
- number of docks;
- number of forklifts;
- planned completion horizon;
- tick step;
- random seed;
- automatic recurring progression.

This keeps the example suitable for parameter sweeps and persistent jobs rather than only a one-shot end-to-end demo.

## Warehouse network (opt-in, #1027)

With `network` in the configuration (`WarehouseNetwork`), the job keeps the stock of
a network of warehouses instead of running the configured transfer. Every number is
an assumed model parameter.

- **Network.** `warehouses` (name, ISO 3166-1 alpha-2 `country`, optional
  `substitute` that serves what the warehouse cannot pick) and `routes`, directed
  legs between two warehouses with a duration in `hours`. A substitute and every
  leg name another warehouse of the network; cycles are allowed, and so is a
  warehouse without legs. The default network has `dc-north` and `dc-south`,
  substitutes of each other with legs both ways, and `dc-west` with no leg.
- **Positions.** `stock` lists one `warehouse_stock_position` per warehouse and
  SKU: `opening` units, `reorder_point` and `reorder_quantity`, and
  `replenish_from` (unset: the supplier; else a warehouse with a leg to this one).
  The position carries `opening_on_hand`, `on_hand`, `on_order` (ordered from the
  supplier and not received) and `in_transit` (transferred and not arrived).
- **Movements.** Every change of `on_hand` is one `warehouse_stock_movement` with
  its own `moved_at`, `warehouse`, `sku`, signed integer `quantity`, `kind`,
  `balance_after`, `sequence` and cause (`cause_type`, `cause_id`; `null` for a
  count, unless `count_calendars` records it):
  - `receipt`: a `warehouse_replenishment` (`ordered` → `received`) at its due
    time, `supplier_lead_time_min`..`supplier_lead_time_max` after the order;
  - `transfer_out` / `transfer_in`: a `warehouse_transfer` (`in_transit` →
    `arrived`) leaves the source when ordered and arrives `hours` later;
  - `pick`: a fulfillment shipment, at its ship time. Each
    `warehouse_fulfillment.shipment_shipped` v1 boundary message is consumed once
    (claim, consume, acknowledge); its `warehouse_stock_pick` and movements commit
    with the consumption. Units come from the origin, then its substitute; units
    neither holds are `short` on the pick;
  - `adjustment`: the daily cycle count at midnight in `start_at`'s offset (00:00 UTC
    for a UTC start) finds a difference with
    probability `adjustment_probability`, drawn in
    `[-adjustment_max_units, adjustment_max_units]` without 0.
- **Rules.** `on_hand` never goes below zero: a pick takes what is there, a count
  never removes more than is there, a transfer takes at most what its source
  holds. `moved_at` never decreases along `sequence`: a fact older than the last
  movement (a shipment message delivered late) is booked at that movement's
  instant, so its movement may fall on a later day than the pick's `shipped_at`.
  The snapshot follows `moved_at`. After the tick's facts, a
  position whose `on_hand + on_order + in_transit` is at or below its reorder
  point orders `reorder_quantity` (a transfer: at most what the source holds).
- **Draws.** Counter draws from `random_seed`, stream
  `warehouse_management/network`: `lead_time` keyed by the position and its
  replenishment number, `adjustment` and `adjustment_units` keyed by the position
  and the day. They never depend on the tick or on a restart.
- **Daily snapshot (ADR-0023).** The snapshot is not an export dataset: the
  consumer computes it. The stock of a position at the end of a day is its
  `opening_on_hand` plus the `quantity` of its movements with `moved_at` before
  the next 00:00 UTC, for every day from the run's start to the cut, with or
  without movement. Units on order per SKU at a day are the replenishments
  ordered by then and not received by then.

Records are saved `pending` and announced by their first transition right after
the fact that creates them commits, so the canonical export selects them; an
interrupted tick announces what it left first. A replenishment's or transfer's
announcement (`order`, `depart`) is durable work scheduled at the reorder instant in
the transaction that places it, ahead of its arrival, and run right after the commit;
after a crash in between, the recovered tick runs it at the same instant first, so the
history equals that of an uncrashed run. `network` requires `auto_progress_transfer=true`:
the configuration refuses a paused network job, which would book nothing. The tests rebuild the stock from the
exported files alone and compare it with the simulated stock after every tick, check
every day of the snapshot, and check that a SQLite run reopened before every trigger
equals a continuous one. `sose.examples.fulfillment_network.StorefrontFulfillmentNetwork`
runs it with the storefront and Warehouse Fulfillment on one persistence and tick grid.
Canonical configurations omit `network` and its charts are registered only when it is
set, so canonical runs keep their bytes.

**Recorded counts with a calendar per warehouse (opt-in, #1062).** With
`count_calendars` in the network, each entry (`warehouse`, `every_days` ≥ 1,
`first_day` ≥ 1, default 1) counts that warehouse's positions on day `first_day` of
the run and every `every_days` days after it; day `n` is the midnight in `start_at`'s offset `n` days
after the run's start date, and a warehouse without an entry is counted every day. Every
count of a position is a `warehouse_stock_count` (`pending` → `counted`), with or
without a difference: `warehouse`, `sku`, `position_id`, `counted_at`, `book_units`
(the ledger's on-hand units before the count), `counted_units` (what the count found,
the on-hand units after it), `adjustment_movement_id` (null when it found no
difference) and `through_sequence`, the last movement of the job's ledger the count
includes. Its difference is one `adjustment` movement whose cause is the count, at the
count's instant, so an adjustment happens only at a count of its position. From the
export alone, `counted_units` is the position's `opening_on_hand` plus its movements up
to `through_sequence`, and the consumer compares it with book stock at any instant. The
count, its adjustment and the ledger commit in one transaction; the count is announced
right after, like every network record. The `adjustment` draws stay keyed by the
position and the day, so a calendar only skips days. The configuration refuses an empty
list, a warehouse listed twice (naming the index of the repeat), or one that holds no stock position. Unset, the count
stays daily, nothing but its differences is recorded, the count chart is not registered
and `count_calendars` is omitted from the serialized network, so existing runs keep their
bytes.

**Purchased replenishment (opt-in, #1028).** With `purchasing` in the network (the job
id of a P2P job with a supplier population), a supplier replenishment draws no lead
time: it is placed with `due_at` null and
`warehouse_management.replenishment_handoff.publish_replenishments` hands its `order`
to Procure-to-Pay as a `warehouse_management.replenishment_ordered` v1 boundary
message. P2P answers each one, and each answer is consumed once:

- `p2p.goods_received` v1: the `receipt` movement commits with the consumption, the
  replenishment's `due_at` becomes the reported receipt time and its `received_at`
  the movement's instant. They are equal unless a later movement was booked first
  (a receipt consumed late): `moved_at` never decreases, so the receipt takes that
  later instant;
- `p2p.purchase_declined` v1 (no supplier under contract): the replenishment is
  `cancelled` (`cancelled_at`, and `retry_at`: the next start of a contract for the
  SKU, null when none starts later) and its units on order are released. The
  ledger holds the position until `retry_at`, or for good when it is null, so it
  reorders at the next contract start rather than every tick; the hold commits with
  the consumption and survives a restart.

The `receive` or `cancel` transition is durable work scheduled in the consumption
transaction and run right after it. A message for an unknown, settled or not
purchased replenishment, or with another warehouse, SKU or quantity, is refused.
Initialization refuses a `purchasing` that names no P2P job initialized before this
one, a P2P job without a population, or a SKU replenished by its supplier that no
contract covers. The configuration refuses `supplier_lead_time_min` or
`supplier_lead_time_max` with `purchasing`, which would be ignored; unset,
`purchasing` is omitted from the serialized network.

## Deliberate gaps for follow-up PRs

The first canonical does not yet model yard slots, appointment scheduling, dock calendars, cross-docking, put-away/slotting, replenishment, picking waves, battery charging, forklift travel distance, labor shifts, trailer detention, or multiple simultaneous shipments. Replenishment and routing between more than two sites exist only in the opt-in network above, and supplier purchasing under contract only with its opt-in `purchasing` (#1028). Those should be added as explicit capacity/process semantics rather than UI-specific fields.
