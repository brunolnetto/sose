# Logistics & Transport

Status: **Reference implementation**

This example is being promoted from the architecture blueprint into a reference-grade domain.
The first slice defines durable business entities, exact StateCharts, probabilistic
last-mile outcomes, scenarios, the persistent model contract, invariants, and executable
topology evidence.

See [specification.md](specification.md) for the authoritative domain contract.

The reference implementation includes durable pickup scheduling, hub Store queues,
capacity-gated movement, distinct failed/retry attempt identities, finite courier
capacity disruption/recovery, and restart-equivalence evidence.

## Fulfillment shipments (population mode, opt-in)

With `fulfillment_intake` in the configuration (#1026), the job delivers the
shipments [Warehouse Fulfillment](../warehouse-fulfillment/README.md#storefront-orders-opt-in)
hands over instead of its one reference shipment. It then has no hub queues,
courier resource or delivery attempts.

- **Handover.** A `warehouse_shipment` that leaves (its `ship` transition)
  becomes one immutable boundary message (ADR-0006),
  `warehouse_fulfillment.shipment_shipped` v1, from `warehouse_fulfillment` to
  `logistics`. It is caused by the durable `ship` transition event and carries
  the shipment id, the storefront order id, the shipment's sequence, the origin
  warehouse, the departure time, the units and the items.
  `sose.examples.warehouse_fulfillment.shipment_handoff.publish_shipments`
  publishes them; publishing twice is a no-op.
- **Receipt.** At each tick the job consumes, in departure order, every message
  produced by then, through the durable claim/consume protocol, and creates one
  `logistics_delivery` per shipment in the same transaction. The delivery
  records the shipment and storefront order ids, the message id, `handed_at`
  (the departure), `received_at`, the units and items, the carrier and the
  `promised_at` the carrier promised (the hand-over plus its
  `promised_transit`). The delivery is `handed_over`, then `in_transit` (pickup
  reading), `out_for_delivery` (last-mile reading) and `delivered`.
- **Route readings.** Each reading is a `logistics_route_reading` record with
  its `sequence`, `kind` (`picked_up`, `hub_arrival`, `carrier_handoff`,
  `hub_departure`, `out_for_delivery`, `delivered`), `location`, `carrier`,
  `observed_at` and `causation_id`. Readings have strictly increasing instants,
  the first strictly after the hand-over, and a delivered delivery has exactly
  one `delivered` reading, the last. Another carrier may take the last mile at
  the hub (`carrier_change_probability`): a `carrier_handoff` reading names it,
  and the readings after it carry it.
- **Problems on the way (opt-in, #1058).** With `route_exceptions` in the
  intake, a held-up leg (`delay_probability`) records, with
  `route_exceptions.probability`, one reading of kind `exception`: a problem
  after which the shipment goes on along the same route. It has its own
  `observed_at`, while the leg is under way: strictly after the reading before it
  and strictly before the next one, which still comes the whole delay later. It
  carries the `location` and `carrier` of the reading before it (where the
  shipment was last seen and who held it) and a `reason` drawn from
  `route_exceptions.reasons` (default `weather`, `vehicle_breakdown`,
  `sorting_backlog`, `address_issue`). Other readings record no reason: their
  exported `reason` is null. An exception does not move the delivery,
  the readings after it are numbered one higher, and the delivery stays the last
  reading, and the only one. A leg has at most one exception, so a route has at
  most eleven readings. `route_exceptions` is refused with
  `delay_probability = 0`, where it would record nothing; unset, it is omitted
  from the serialized intake, so intakes without it keep their bytes.
- **Problems that spread (opt-in, #1059).** With `route_exceptions.spread`
  (`probability`, default 0.25; `within`, default two hours), a shipment's own
  problem observed at `t` can reach another shipment B that shares its hub or
  its carrier at that instant: B is under way at `t` and its last reading before
  `t` names the problem's carrier, or its location when that location is a hub:
  both shipments were last seen at that hub, which does not require both to be
  there at `t`.
  The job must have received the first shipment by `t`. B then records an
  `exception` reading at `t` plus a draw in `[1 s, within]`, strictly before B's
  next reading, with the location and carrier of B's last reading and the
  problem's `reason`. Its `causation_id` names the other shipment's problem, and
  B's next reading names it in turn, so the chain crosses to B and goes on to
  B's delivery. B's reading before it is not a cause: it only came before, which
  `sequence` and `observed_at` keep. Walking back from a spread reading leads to
  the other shipment's problem; B's own previous reading is the reading of B with
  `sequence − 1`. The spread is one hop. A leg of B takes at most one spread problem
  (the earliest), a spread problem does not spread again and does not move B's
  later readings, so a route has at most sixteen readings. Unset, `spread` is
  omitted from the serialized intake.
- **Two times per fact.** `observed_at` is the logical instant of the reading.
  The reading is `recorded` in the first tick that reaches the instant it is due:
  the `entered_at` of its exported state entry is when the fact reached the job.
  Without a lag a reading is due at its `observed_at`. ADR-0015's `late_arrival`
  fault does not model late readings: it moves an ingestion stamp after the cut
  on a faulted copy, and keeps the history in order.
- **Recording lag (opt-in, #1060).** With `recording_lag` (`probability`,
  default 0.2; `lag_min`/`lag_max`, default 30 minutes to 6 hours) a reading
  reaches the job, with that probability, a drawn lag after its `observed_at`.
  It is due at the later of that arrival and the instant its cause is due, so it
  is never recorded before `observed_at` nor before its cause, including the
  other shipment's problem a spread problem names (#1059). The lag changes no
  reading: `observed_at`, `sequence` and `causation_id` stay those of the run
  without it. A reading observed but not yet due at the cut has no record, so it
  is not exported, and no exported reading names a cause the export does not
  hold. The reading before a problem that spread causes nothing after it, so it
  can be recorded after later readings of its shipment. **The delivery's
  state** is the furthest one its recorded readings reach: a pickup, last-mile
  or delivery reading moves it there, through every state before it in the same
  tick, and a late reading of an earlier stop moves nothing. So a delivery is
  `delivered` only once its delivery reading is recorded, and exported. Unset,
  `recording_lag` is omitted from the serialized intake.
- **Causation.** A reading's `causation_id` is the reading before it, or the
  hand-over boundary message for the first one. An `exception` reading is one link of
  that chain: caused by the reading before it, it causes the next one. A problem
  that spread names the other shipment's problem instead (#1059). Every cause is
  strictly earlier than its effect, so the causal graph has no cycle, across
  deliveries too.
- **Freight.** The carrier's bill arrives a drawn delay after the hand-over
  (`freight_delay_min`/`freight_delay_max`). It is then recorded as a
  `logistics_freight_charge` with `carrier`, `amount_minor` (an integer in minor
  units: `freight_base_minor + freight_per_unit_minor * units`), `currency` and
  `billed_at`. Before that the freight is unknown, and there is no record: never
  a zero.
- **Delivery notice.** `sose.examples.logistics.delivery_notice.publish_delivery_notices`
  turns each `deliver` transition into a `logistics.shipment_delivered` v1
  boundary message to `storefront`, with the observed `delivered_at` and the
  `promised_at`. The storefront does not consume it yet, in the integrated run
  (#1029) either: its order keeps its assumed delivery, and the actual delivery is
  the `logistics_delivery` joined by `storefront_order_id`.
- **Draws.** The whole route is a pure function of `random_seed`, the shipment
  and the configuration: counter draws on stream `logistics/fulfillment_intake`,
  keyed by `("logistics_delivery", <shipment id>)` and a mechanism (`carrier`,
  `carrier_change`, `last_mile_carrier`, `hub`, `pickup_delay`, `leg:<n>`,
  `delay:<n>`, `delay_length:<n>`, `freight_delay`, and with `route_exceptions`
  `exception:<n>`, `exception_at:<n>`, `exception_reason:<n>`). The exception
  draws are their own mechanisms, so setting `route_exceptions` moves no other
  reading. They never depend on the
  tick, the worker or a restart. With `spread` the route is no longer a function
  of its own shipment alone: stream `logistics/exception_spread`, keyed by
  `("logistics_delivery", <shipment id>, <other shipment id>)`, draws
  `spread:exception:<n>` and `spread_at:exception:<n>`, and a route depends on
  the plans and the `received_at` of the received deliveries, which are durable,
  so a restart reads them back. The part of a route the clock has reached never
  changes later: a problem at `t` adds readings after `t`, from shipments received
  by `t`. With `recording_lag`, stream `logistics/recording_lag`, keyed by the
  delivery (and for a spread problem the other shipment), draws `lag:<key>` and
  `lag_length:<key>`, where the key is the stop's kind, `exception:<n>` or
  `spread:exception:<n>`.

`sose.examples.storefront_delivery.StorefrontDelivery` runs the storefront,
fulfillment and logistics jobs on one persistence and tick grid. The example
population in `tests/support/storefront_delivery.py` has deliveries on time,
late and still on their way at the cut, a carrier change and freight bills not
yet arrived. Its `EXCEPTIONS` intake adds route exceptions: at the cut some
troubled shipments are delivered and others are still on their way. Its
`SPREADING` intake lets half of the problems spread, and some chains cross from
one shipment to another and end in that shipment's delivery. Its `LAGGING`
intake adds a recording lag: at the cut some readings are observed and not yet
recorded, and one is recorded after a later reading of its shipment. Its tests check the acceptance criteria of #1026, the canonical
export of the three record types, and that a SQLite run reopened before every
trigger equals a continuous run. The mode adds facts only: lateness and freight
totals are metrics of the analytical layer (ADR-0023). Canonical configurations
omit `fulfillment_intake` and the population charts are registered only when it
is set, so canonical runs keep their bytes. The mode requires
`auto_progress_shipment=true`.

Like the fulfillment intake, each tick reads every boundary delivery and every
delivery record, so the cost grows with the horizon.
