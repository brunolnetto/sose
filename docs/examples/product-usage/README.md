# Product usage Reference

## Status

**Reference implementation.**

Issue #731, a child of #711. The domain supplies the process behind the 20
Product metrics of the meta_metrics catalog
([metric-catalog-derivation.md](../../architecture/metric-catalog-derivation.md)):
a self-serve SaaS product in which a user signs up into a free trial, works
through an onboarding checklist, uses features in sessions, may reach an
activation milestone, and may buy a paid plan during the trial or later from
the free tier.

## Executable slice

- Canonical mode runs one configured user's journey with no sampling.
- Workload mode (ADR-0012, TRD-0007) runs a seeded population of signups. Each
  day a user returns, stays away or abandons, and before each session it buys
  or defers. These are sampled decisions with declared weights.
- 17 of the 20 catalog metrics are derived from persisted events, 1 is a
  labelled proxy and 2 are reported as not derivable
  (`src/sose/examples/product_usage/metric_catalog.py`).
- Day-1, day-7 and day-30 retention have mechanistic ground truth in workload
  mode (`ground_truth.py`).

## Stopping rule

The domain stops at the commercial handoff. A purchase converts or upgrades the
trial and nothing more: prices, invoices, billing, plan changes and paid churn
belong to `subscription_saas` and finance (#739, #741). Visitors before signup
belong to the marketing funnel (#733). The domain has no finite resource: a
self-serve product serves every session, and none is invented to raise its
maturity (it audits at PC2).

See [specification.md](specification.md).
