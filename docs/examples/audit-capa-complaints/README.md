# Audit, CAPA and Complaints domain

> **Canonical human-readable contract:** [specification.md](specification.md)

## Status

**Executable reference domain (#738, child of #711).** Audits, findings, customer
complaints and CAPAs have StateCharts; quality engineers are a finite, durable resource
pool. The domain runs as a recurring `SimulationJob` on memory, SQLite and PostgreSQL,
with opt-in workload mode (ADR-0012). It is admitted by
`sose.examples.catalog.metric_domain_catalog()`, not by `builtin_catalog()`, whose
domain set is pinned by the canonical byte-identity baseline (#702).

| Document | Content |
|---|---|
| [specification.md](specification.md) | scope, entities, ERD, StateCharts, process, invariants, evidence taxonomy, durability, configuration, workload mode, boundaries |
| [metrics.md](metrics.md) | derivation of the three `quality.*` metrics: formula, timestamp, evidence class, derivability |

Code: `src/sose/examples/audit_capa_complaints/`. Process evidence:
`sose.examples.audit_capa_complaints.process_audit.process_manifest()`.
