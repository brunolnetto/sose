# Marketing funnel Reference

## Status

**Executable reference domain (#733, child of #711).** It is admitted by
`sose.examples.catalog.metric_domain_catalog()`, not by `builtin_catalog()`,
whose domain set is pinned by the canonical byte-identity baseline (#702).
For the same reason it is not yet in the reference conformance catalog, the
domain organization matrix or the built-in process audit; its process
evidence is `sose.examples.marketing_funnel.process_audit.process_manifest()`.

The domain supplies the process behind the 18 Marketing metrics of the
meta_metrics catalog
([metric-catalog-derivation.md](../../architecture/metric-catalog-derivation.md)):
campaigns bring visitors to a website, a visitor converts in a session by
filling a lead form or by signing up for the product, a lead is nurtured by
email and scored, becomes a marketing-qualified lead (MQL), and is accepted by
sales (an SQL) or rejected.

## Executable slice

- Canonical mode runs one configured visitor's journey with no sampling.
- Workload mode (ADR-0012, TRD-0007) runs a seeded population of visitors with
  four sampled decision points: engagement, conversion, email response and
  sales review.
- 12 of the 18 catalog metrics are derived from persisted events; 6 are reported
  as not derivable, never as 0 (`src/sose/examples/marketing_funnel/metric_catalog.py`).
- Five rates have mechanistic ground truth in workload mode (`ground_truth.py`).
- The domain records the visitor and signup events behind
  `product.signup_conversion_rate`; section 15 of the specification states the
  bridge that would make that metric derivable.

## Stopping rule

The funnel stops at two handoffs: a product signup (to `product_usage`, #731)
and an accepted SQL (to `sales_pipeline`, #732). Revenue, bookings and customers
are not modelled, so revenue-based marketing metrics are not derivable here.
The domain has no finite resource and audits at PC2.

See [specification.md](specification.md).
