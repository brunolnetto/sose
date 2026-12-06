# Fleet Management domain

> **Canonical human-readable contract:** [specification.md](specification.md)

## Status

**Specification, dataset contract, population generator and core entities.** The domain has no
StateCharts, workload or export producer yet, and it is not registered in the builtin
catalog. The work is tracked
by the #758 umbrella (#759 domain model, #760 dataset generation).

| Document | Issue | Content |
|---|---|---|
| [specification.md](specification.md) | #762 | vocabulary, aggregates, relations, identifiers, timestamps, invariants and boundaries with MRO, Logistics and Payments |
| [quantities.md](quantities.md) | #773 | seeded, versioned distributions of operational quantities (trip distance, speed and duration, fuel, tolls, maintenance, delays, telemetry interval) with units, bounds and assumed-synthetic parameters |
| [dataset.md](dataset.md) | #770 | dataset configuration, profiles, identities and manifest, built on the canonical export contract |
| [population.md](population.md) | #771 | multi-tenant population of tenants, fleets, vehicles and drivers: sizing, skew, identities, persistence |
| [entities.md](entities.md) | #763 | typed tenant, fleet, vehicle and driver entities: stored and derived attributes, keys, validation, tenant-isolated reads |
| [dataset-v1/](dataset-v1/) | #770 | example configuration and manifest, checked by tests |

Typed configuration, identity, manifest and population code live in
`src/sose/examples/fleet_management/`.
