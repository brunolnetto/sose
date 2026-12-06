# Security Operations domain

> **Canonical human-readable contract:** [specification.md](specification.md)

## Status

**Executable reference domain (#736, child of #711).** Threats (ground truth),
detections, incidents, vulnerabilities and control tests have StateCharts; analysts are
a finite, durable resource pool. The domain runs as a recurring `SimulationJob` on
memory, SQLite and PostgreSQL, with opt-in workload mode (ADR-0012). It is admitted by
`sose.examples.catalog.metric_domain_catalog()`, not by `builtin_catalog()`, whose
domain set is pinned by the canonical byte-identity baseline (#702).

| Document | Content |
|---|---|
| [specification.md](specification.md) | scope, entities, ERD, StateCharts, process, invariants, evidence taxonomy, durability, configuration, workload mode, boundaries |
| [metrics.md](metrics.md) | derivation of the eight `security.*` metrics: formula, timestamp, evidence class, derivability |

Code: `src/sose/examples/security_operations/`. Process evidence:
`sose.examples.security_operations.process_audit.process_manifest()`.
