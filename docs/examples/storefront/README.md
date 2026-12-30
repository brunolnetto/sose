# Storefront Reference

## Status

**Executable reference domain (#737, child of #711).** It is admitted by
`sose.examples.catalog.metric_domain_catalog()`, not by `builtin_catalog()`,
whose domain set is pinned by the canonical byte-identity baseline (#702).
For the same reason it is not yet in the reference conformance catalog, the
domain organization matrix or the built-in process audit; its process
evidence is `sose.examples.storefront.process_audit.process_manifest()`.

The domain supplies the process behind the ecommerce metrics of the
meta_metrics catalog
([metric-catalog-derivation.md](../../architecture/metric-catalog-derivation.md)):
a shopper's session, product views, a cart, a checkout that reserves the
sellable allocation of each SKU and makes one payment authorization attempt,
the order it places, and the order's cancellation or return.

## Executable slice

- Canonical mode runs configured scripted sessions, with no sampling.
- Workload mode (ADR-0012, TRD-0007) runs a seeded population of visits whose
  browsing, cart, payment, authorization and after-purchase choices are
  sampled decisions with declared weights.
- Workload mode can also sign visits in to an opt-in population of customer
  accounts (#1021): a returning account buys again, and its region and segment
  change through dated revisions that a consumer turns into SCD2 versions. An
  account may also close (#1061, opt-in) once nothing of it is open: its last
  version ends there, and later visits that pick it shop as guests or, with
  `closed_account_visits = "leave"`, leave without buying. An order
  can also change the account's region or segment at its placement (#1061,
  opt-in): the new version begins at the order's `placed_at`.
- Workload mode can also promise a delivery date at placement and return orders
  by item (#1023, opt-in): an order may have two returns, each with items,
  quantities, a refund due (at most the price of the units) and an optional
  reason. The refund payment stays in `cards_payments`.
- Workload mode can also record the campaign contacts that led to each visit and
  link an order to the contacts that precede it (#1024, opt-in), with the
  campaign identity `marketing_funnel` exports (`campaign_key`, `channel`) and
  each contact's instant. An order has zero, one or several campaigns; the
  attribution weights are the consumer's (ADR-0023).
- Of the 15 catalog ecommerce metrics, 9 are derived from persisted events,
  3 (purchasers, repeat purchase rate, lifetime orders) are derivable downstream
  from the export with the opt-in accounts (ADR-0023), 1 is a labelled proxy and
  2 are reported as not derivable; 3 storefront process metrics are also derived
  (`src/sose/examples/storefront/metric_catalog.py`).
- An opt-in catalog (#1022) adds a brand and a category tree of any depth to
  the SKU listings. The export then carries `storefront_category` (each row with
  its `parent_category_id`) and the classified `storefront_sku` listings; a
  configuration without it records the same data as before.
- Cart-add rate, return rate, cancellation rate and payment authorization rate
  have mechanistic ground truth in workload mode (`ground_truth.py`).

## Stopping rule

The domain stops at the hand-over of a placed order. Fulfilment, invoicing and
cash belong to `order_to_cash` and `warehouse_fulfillment`; capture, settlement
and refunds to `cards_payments`; stock to `warehouse_management`. The order's
`release` is the bridge to `order_to_cash`, and its delivery notice arrives
after an assumed lead time. The one finite resource is each SKU's sellable
allocation, reserved at checkout; the domain audits at PC5.

See [specification.md](specification.md).
