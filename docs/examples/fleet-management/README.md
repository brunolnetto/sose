# Fleet Management domain

> **Canonical human-readable contract:** [specification.md](specification.md)

## Status

**Specification and dataset contract only.** The domain has no entities, StateCharts
or generator yet, and it is not registered in the builtin catalog. The work is tracked
by the #758 umbrella (#759 domain model, #760 dataset generation).

| Document | Issue | Content |
|---|---|---|
| [specification.md](specification.md) | #762 | vocabulary, aggregates, relations, identifiers, timestamps, invariants and boundaries with MRO, Logistics and Payments |
| [dataset.md](dataset.md) | #770 | dataset configuration, profiles, identities and manifest, built on the canonical export contract |
| [dataset-v1/](dataset-v1/) | #770 | example configuration and manifest, checked by tests |

Typed configuration, identity and manifest models live in
`src/sose/examples/fleet_management/`.
