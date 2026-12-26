# Warehouse / Fulfillment Reference

## Status

**Reference implementation.**

This Reference is grounded in GS1 EPCIS 2.0's event-oriented visibility model:
operational projections can change, while durable events preserve what happened,
where, when, and in which business context.

The executable slice tests three truths that must not collapse into one field:

- Allocation owns promised inventory;
- InventoryLot is the mutable physical projection;
- InventoryOccurrence is immutable movement/correction evidence.

## Executable slice

One order requests 10 units of widget-a. The warehouse has:

- 6 units of widget-a in a primary lot;
- 5 units of an allowed substitute, widget-b.

Allocation plans the whole request before committing anything, consumes the
primary SKU first, and then allocates 4 substitute units. Allocation does not
decrement on-hand inventory.

Picking decrements physical on-hand projection and committed allocation, while
creating one immutable pick occurrence per allocation. Packing and shipping add
their own occurrence evidence.

An inventory correction changes the lot projection by appending a correction
occurrence. It never rewrites prior pick/correction history.

## Restart pressure

A partial pick may commit one lot movement while another allocation remains
unpicked. Rebuild must continue from the durable Allocation and occurrence
states without decrementing the already-picked lot again.

## Demand forecast (workload mode, opt-in)

In workload mode, the customer order stream is the domain's demand series:
each order's arrival time and requested units. A `forecast` block in the workload
spec issues demand forecasts at their cutoff and evaluates them against the
demand observed later (#755). Canonical mode has one configured order and no
series. See
[`supply-chain-demand-forecast.md`](../../architecture/supply-chain-demand-forecast.md).

## Storefront orders (opt-in)

With `storefront_intake` in the configuration (#1025), the job fulfils the orders
the [storefront](../storefront/README.md) releases instead of a configured order
or a workload of its own. There is no `order_to_cash` in between; putting it in
the middle, as the Trading Company composition does, is a later opt-in.

- **Handover.** Each storefront `release` becomes one immutable boundary message
  (ADR-0006), `storefront.order_released` v1, from `storefront` to
  `warehouse_fulfillment`. It is caused by the durable `release` transition event
  and carries the order id, the release time and the items: `line` (the 0-based
  position in the order's `lines`), SKU key and quantity. The storefront's own
  SKU keys are kept; the order item is the pair (`storefront_order_id`, `line`).
  `sose.examples.storefront.release_handoff.publish_releases` publishes the
  releases of a storefront job; publishing twice is a no-op. It reads only the
  events appended since its last publication (`sose.examples.boundary_handoff`,
  #1042): through the `event_log_reads` persistence capability when the store
  has it, else a slice of `events()`, with the same messages either way. The
  read position lives in memory; a restarted run rescans once.
- **Receipt.** At each tick the job consumes, in release order, every message
  produced by then, through the durable claim/consume protocol. The receipt and
  everything it creates commit with the consumption, so an order is never
  received twice. `warehouse_storefront_order` records the storefront order id,
  the message id, the release and receipt times and the items.
- **Shipments.** `warehouse_shipment` is one parcel, with its items (line, SKU,
  quantity), its `units` and its `origin_warehouse`: the configured label, or,
  when `origin_warehouses` is set (#1027), one of those warehouses drawn per
  order (mechanism `origin`, equal weights). A line of two or more units is split with
  probability `split_probability`, the first part drawn in `[1, quantity - 1]`.
  Shipment 1 carries every unsplit line and every first part and leaves
  `handling_time` after receipt. Shipment 2 carries the back-ordered rest and
  leaves after a delay drawn in `[backorder_delay_min, backorder_delay_max]`.
  The order is created `pending` and `receive`d at the receipt instant, each
  shipment `pending` and `plan`ned (#1029); both run at the next tick, so the
  canonical export, which carries an entity from its first transition, never
  holds an order naming a shipment it lacks. The order is then `received`, then
  `partially_shipped` while a part waits, then `shipped`.
- **Draws.** Counter draws from `random_seed`, stream
  `warehouse_fulfillment/storefront_intake`, keyed by the storefront order and
  its line (`split`, `first_part`) or by the order (`backorder_delay`). They never
  depend on the tick, the worker or a restart.

`sose.examples.storefront_fulfillment.StorefrontFulfillment` runs the pair on
one persistence: a storefront tick, its releases published, then the same
fulfillment tick, on the storefront's tick grid. The example population in
`tests/support/storefront_fulfillment.py` has multi-SKU orders, an item shipped
in two parts and items not yet shipped at the cut. Its tests check that every
shipment points to an existing storefront order item, that the shipped sum per
item never exceeds the ordered quantity, that no shipment leaves before the
release, and that a SQLite run reopened before every trigger equals a continuous
run. The mode adds facts only; metrics over them belong to the analytical layer
(ADR-0023). Canonical configurations omit `storefront_intake`, so canonical runs
keep their bytes. The intake requires `auto_progress_fulfillment=true`: the configuration
refuses a paused intake job, which would receive nothing. A line with a non-positive quantity
is refused at receipt.

**Stock of a warehouse network (#1027).** `shipment_handoff.publish_shipments`
(#1026) with `destination="warehouse_management"` gives Warehouse Management its own
`warehouse_fulfillment.shipment_shipped` v1 message per departure.
`sose.examples.fulfillment_network.StorefrontFulfillmentNetwork` adds a Warehouse
Management job with a `network` to the pair: the shipments leave from the
network's warehouses and the network picks their units (see the Warehouse
Management specification). A message delivered after a later stock movement is
booked at that movement's instant, so its pick may fall on a later day than its
`shipped_at`; the daily snapshot follows the movement's `moved_at`.

Each tick still reads the whole event log (to find new releases) and every boundary
delivery (to find due ones), so the cost grows with the horizon. A durable cursor needs an
incremental read of events and deliveries that the persistence port does not offer yet.

Opt-in (#1026): `shipment_handoff.publish_shipments` turns each shipment's `ship` into a
`warehouse_fulfillment.shipment_shipped` boundary message that Logistics with
`fulfillment_intake` delivers (see its
[README](../logistics/README.md#fulfillment-shipments-population-mode-opt-in)).

## Stopping rule

The Reference stops after proving atomic allocation planning, substitution,
projection-versus-ownership separation, immutable movement/correction evidence,
idempotent partial-pick recovery, and restart equivalence.

Wave planning, routing, cartons, carrier tendering, replenishment, cycle-count
workflows, and advanced slotting remain breadth until they expose a distinct
SOSE architectural question.

## Reference

- GS1 EPCIS 2.0 standard and implementation guidance for event-based
  supply-chain visibility.
