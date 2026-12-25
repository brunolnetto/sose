# Warehouse / Fulfillment — Executable Specification

## 1. Purpose

Test whether SOSE can distinguish inventory ownership, current physical
projection, and immutable movement evidence without introducing a generic
inventory ledger primitive prematurely.

## 2. Durable entities

FulfillmentOrder lifecycle:
requested -> allocated -> picking -> packed -> shipped.

Allocation lifecycle:
committed -> picked -> shipped, with committed -> released available for future
cancellation breadth.

InventoryLot stores SKU, on_hand, allocated, and occurrence IDs. It is a
mutable projection rather than historical evidence.

InventoryOccurrence lifecycle:
captured -> committed.

## 3. Allocation semantics

Allocation computes a complete plan before persistence. If eligible inventory
cannot satisfy the order, no partial allocations or allocated balances are
committed.

Primary SKU inventory is preferred. Explicitly acceptable substitute SKUs may
satisfy the remainder. Allocation increments lot allocated quantity but does not
change physical on_hand.

## 4. Picking semantics

Each Allocation has one deterministic pick occurrence. The first execution:

1. decrements lot on_hand;
2. decrements lot allocated;
3. persists captured immutable occurrence in the same transaction;
4. commits occurrence;
5. moves Allocation to picked.

If execution stops after step 3, retry/restart observes the existing occurrence
and resumes state transitions without applying the physical decrement again.

## 5. Corrections

A correction has deterministic identity (lot, sequence), delta, and resulting
on-hand quantity. Reusing its identity with a different delta is illegal.

A correction may not drive on-hand below already allocated stock.

## 6. Invariants

WH-01 — Allocation ownership and physical on-hand are distinct durable truths.

WH-02 — Insufficient inventory cannot leave partial allocation ownership.

WH-03 — Substitute use is explicit on Allocation evidence.

WH-04 — Physical on-hand changes only when picking or correction evidence is
persisted.

WH-05 — Pick occurrence identity prevents duplicate decrement on retry/restart.

WH-06 — Corrections append evidence; prior occurrences remain immutable.

WH-07 — Packing requires every Allocation to be picked.

WH-08 — Restart after a partial pick continues remaining work without replaying
committed movement.

## 7. Happy path

Allocate 10 units across primary and substitute lots, pick both allocations,
pack, ship, and verify final lot projections plus immutable occurrence indexes.

## 8. Representative sad paths

- insufficient total inventory;
- pack before every allocation is picked;
- conflicting replay of a correction identity;
- correction below already allocated quantity.

## 9. Restart recovery

Commit the first pick, rebuild the backend/runtime, finish the second pick,
pack and ship. This proves that the interrupted path can resume without losing
its durable lifecycle state.

This is not yet the stronger process-canonical `RESTART_EQUIVALENCE` claim. The
current test does not execute a continuous baseline and compare the complete
final durable state against the rebuilt execution.

## 10. Executable evidence

| Requirement | Evidence |
| --- | --- |
| statecharts | test_warehouse_fulfillment_statecharts.py |
| happy path / substitution | test_warehouse_fulfillment_happy_path.py |
| sad paths / corrections | test_warehouse_fulfillment_sad_paths.py |
| restart recovery | test_warehouse_fulfillment_restart_equivalence.py |
| immutable occurrences / replay safety | happy/sad/restart suites |

## 11. Promotion decision

Current status: **Reference implementation**.

Do not extract a generic inventory-ledger abstraction until another materially
different domain repeats the same ownership/projection/occurrence contract.

## 12. Process-canonical audit

Current audited maturity: **PC5 — Observable**.

Warehouse Fulfillment now satisfies the complete standalone process-canonical contract:

- PC3: finite picker, packing-station, and shipping-dock resources; capacity contention; explicit service durations and queue wait;
- PC4: durable resource/service state, replay idempotence, recurring reconciliation, fault recovery, and continuous-vs-rebuild restart equivalence;
- PC5: KPI projection, persistent ERD, full StateChart documentation, normative process diagram, projection boundary, and configuration contract.

Inventory remains material/business state. Picker/packing/shipping resources are the finite operational capacities.

## 13. Persistent ERD

```mermaid
erDiagram
    FULFILLMENT_ORDER ||--o{ ALLOCATION : owns
    INVENTORY_LOT ||--o{ ALLOCATION : supplies
    FULFILLMENT_ORDER ||--o{ INVENTORY_OCCURRENCE : correlates
    INVENTORY_LOT ||--o{ INVENTORY_OCCURRENCE : records
    FULFILLMENT_ORDER ||--o{ SERVICE_TASK : requires

    FULFILLMENT_ORDER {
        string id
        string state
        float requested_quantity
    }
    ALLOCATION {
        string id
        string state
        float quantity
        boolean substituted
    }
    INVENTORY_LOT {
        string id
        string state
        float on_hand
        float allocated
    }
    INVENTORY_OCCURRENCE {
        string id
        string state
        string kind
        float delta_on_hand
    }
    SERVICE_TASK {
        string id
        string state
        string stage
        string resource_name
        datetime requested_at
        datetime acquired_at
        datetime completion_due_at
    }
```

Durable ownership remains split deliberately: inventory lots own material projection; allocations own reservation/fulfillment claims; immutable occurrences own movement evidence; resource reservations own finite service capacity.

## 14. StateCharts

### FulfillmentOrder

```mermaid
stateDiagram-v2
    [*] --> requested
    requested --> allocated: allocate
    allocated --> picking: start_pick
    picking --> packed: pack
    packed --> shipped: ship
    requested --> cancelled: cancel
    allocated --> cancelled: cancel
```

### Allocation

```mermaid
stateDiagram-v2
    [*] --> committed
    committed --> picked: pick
    committed --> released: release
    picked --> shipped: ship
```

### FulfillmentServiceTask

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> in_progress: start
    in_progress --> completed: complete
```

### InventoryOccurrence

```mermaid
stateDiagram-v2
    [*] --> captured
    captured --> committed: commit
```

## 15. Normative process flow

```mermaid
flowchart TD
    A[Requested order] --> B{Inventory sufficient?}
    B -- no --> X[Remain requested / no partial allocation]
    B -- yes --> C[Persist complete allocations]
    C --> D[Queue picker tasks]
    D --> E[Acquire finite picker capacity]
    E --> F[Wait pick duration]
    F --> G[Commit pick occurrences + lot decrements]
    G --> H{All allocations picked?}
    H -- no --> D
    H -- yes --> I[Queue packing task]
    I --> J[Acquire packing station]
    J --> K[Wait pack duration]
    K --> L[Commit pack occurrence]
    L --> M[Queue shipping task]
    M --> N[Acquire shipping dock]
    N --> O[Wait ship duration]
    O --> P[Commit ship occurrence]
    P --> Q[Order shipped]
```

Service completion never creates an early business effect: the durable service task completes first, then reconciliation applies the idempotent business transition and releases capacity.

## 16. KPI contract

`warehouse_fulfillment_kpis()` is a read-only projection over persisted facts.

| KPI | Definition |
|---|---|
| `completion` | true only when the durable order state is `shipped` |
| `lead_time_seconds` | shipped order `updated_at - created_at`; null before shipment |
| `fulfilled_quantity` | picked quantity for a shipped order; otherwise zero |
| `fill_rate` | fulfilled quantity / requested quantity |
| `transition_count` | correlated immutable lifecycle transition events |
| `substitution_count` | durable allocations marked as substitutions |
| `correction_count` | durable correction occurrences |

KPIs are descriptive outputs. They do not advance logical time, mutate inventory, dispatch commands, or become operational truth.

## 17. Projection contract

`warehouse_fulfillment_projection()` exposes:

- order identity/state/completion;
- requested quantity;
- allocation count and allocated quantity;
- picked quantity;
- substitution allocation count;
- immutable occurrence count;
- terminal lead time.

Rules:

1. projection is read-only and idempotent;
2. a missing referenced order/allocation is an error, not an invented row;
3. values are derived only from persisted entities/evidence;
4. terminal lead time remains null before `shipped`;
5. projection never becomes a mutation API or source of truth.

## 18. Configuration contract

The recurring job uses `WarehouseFulfillmentConfig`.

| Field | Default | Meaning | Runtime mutable |
|---|---|---|---|
| `start_at` | reference origin | logical job origin | no |
| `tick_step` | 1 hour | recurring logical step | yes |
| `random_seed` | 1429 | deterministic root seed | yes |
| `requested_quantity` | 10 | requested order quantity | no |
| `primary_on_hand` | 6 | initial primary inventory | no |
| `substitute_on_hand` | 5 | initial substitute inventory | no |
| `allow_substitute` | true | substitution policy | no |
| `picker_capacity` | 1 | finite picker capacity | no |
| `packing_station_capacity` | 1 | finite packing capacity | no |
| `shipping_dock_capacity` | 1 | finite shipping capacity | no |
| `pick_duration` | 1 hour | configured pick service time | no |
| `pack_duration` | 1 hour | configured pack service time | no |
| `ship_duration` | 1 hour | configured ship service time | no |
| `auto_progress_fulfillment` | true | recurring progression toggle | yes |
| `storefront_intake` | unset (omitted from the serialized configuration) | opt-in (#1025): receive the storefront's released orders by boundary message and ship them in parts; `origin_warehouse` (`dc-main`), `handling_time` (2 h), `split_probability` (0.3), `backorder_delay_min` (12 h), `backorder_delay_max` (36 h). See the [README](README.md#storefront-orders-opt-in) | no |

Configuration is an input contract and cannot bypass StateCharts, durable occurrences, resource ownership, or inventory invariants.

## 19. Promotion decision

Warehouse Fulfillment is promoted to **PC6 — Composable** when this version of the process manifest is accepted and merged. All previously audited **PC5 — Observable** guarantees remain intact.

The Trading Company composition uses durable, versioned boundary messages. Ingress is `o2c.fulfillment_requested.v1` and `warehouse.inventory_reserved.v1`. Egress is `warehouse.inventory_reservation_requested.v1`, `warehouse.inventory_consumption_requested.v1`, and `warehouse.dispatch_ready.v1`.

The O2C ingress consumer materializes the fulfillment order from the immutable payload and validates its producer identity; it does not rely on a pre-seeded local order or a mutable O2C-owned database row. A completed order references WM-owned stock rather than maintaining a second authoritative inventory.

At committed pick completion, the reconciliation procedure reconstructs `warehouse.inventory_consumption_requested.v1` from durable accepted boundary messages, the order-owned allocation, and an immutable committed pick occurrence. Packing and shipment are independently resumable after worker death. Only after terminal shipment and WM-owned inventory consumption does the reconciler publish `warehouse.dispatch_ready.v1` for Logistics. Repeated execution preserves the same message and business-effect identities, rejects conflicting facts, and does not require an in-memory stage list. Crash/restart tests cover failures after picking and at both outbound publication boundaries.

**Evidence sources:**
- `src/sose/composition/trading_company_customer.py` and `src/sose/composition/boundary.py`
- `tests/integration/sose/composition/test_trading_company_payload_driven_ingress.py`
- `tests/integration/sose/composition/test_trading_company_shipped_egress_recovery.py`
- `tests/integration/sose/composition/test_trading_company_recovery_conformance.py`
- `tests/integration/sose/composition/test_composed_inventory_ownership.py`
- `tests/integration/sose/composition/test_trading_company_pc6_contract_matrix.py`

**Limits:** The legacy v1 reference assumes exactly one Logistics shipment; multiple shipments require a versioned correlation contract. PC6 is a process-composition claim, not proof of real-world organizational performance. Manufacturing, O2C and MRO scientific v1 releases remain immutable at their original commits; the separate historical replay workflow verifies them after current code evolves.
