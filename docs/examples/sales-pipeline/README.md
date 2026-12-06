# Sales Pipeline domain

> **Canonical human-readable contract:** [specification.md](specification.md)

## Status

**Executable reference domain (#732, child of #711).** Leads, opportunities and
contracts have StateCharts; reps have a durable portfolio-capacity resource; quotas are
exogenous input. The domain runs as a recurring `SimulationJob` on memory, SQLite and
PostgreSQL. It is admitted by `sose.examples.catalog.metric_domain_catalog()`, not by
`builtin_catalog()`, whose domain set is pinned by the canonical byte-identity baseline
(#702). Workload mode (ADR-0012) is opt-in: a seeded population of deals contending for
rep capacity, with eligible ground truth for its sampled decisions (specification,
section 17). The pipeline forecast (#757) is not implemented.

| Document | Content |
|---|---|
| [specification.md](specification.md) | scope, entities, ERD, StateCharts, process, invariants, evidence taxonomy, durability, configuration, boundaries, workload mode |
| [metrics.md](metrics.md) | derivation of the twenty `sales.*` metrics: formula, timestamp, evidence class, derivability, inputs |

Code: `src/sose/examples/sales_pipeline/`. Process evidence:
`sose.examples.sales_pipeline.process_audit.process_manifest()`.
