# Fleet Management domain

> **Canonical human-readable contract:** [specification.md](specification.md)

## Status

**Specification, dataset contract, population generator, core entities, vehicle
lifecycle, assignment history, trip lifecycle, fuel and toll transactions, maintenance,
integrated scenarios, workload mode, telemetry, batch validation, declared anomalies
and export.** The vehicle
(#765), assignment (#764) and trip (#766) StateCharts are the domain's lifecycles;
fuel and toll transactions (#767) are immutable records without one. An opt-in workload
mode ([workload.md](workload.md), #772) serves seeded trip demand with the population;
telemetry ([telemetry.md](telemetry.md), #774) is derived from the stored trips of a
scenario or a workload run, with the run's own random source; the batch validator
([validation.md](validation.md), #775) checks the referential and temporal consistency
of a tenant partition and its telemetry; declared anomaly profiles
([anomalies.md](anomalies.md), #776) build corrupted variants of an untouched reference
set; the export ([export.md](export.md), #777) writes a run as a Fleet dataset with
versioned schemas, tenant partitions and a verified manifest, reproducible across
reruns, restarts, replays and retries ([reproducibility.md](reproducibility.md), #778). The domain is not
registered in the builtin catalog. The work
is tracked by the #758 umbrella (#759 domain model, #760 dataset generation).

| Document | Issue | Content |
|---|---|---|
| [specification.md](specification.md) | #762 | vocabulary, aggregates, relations, identifiers, timestamps, invariants and boundaries with MRO, Logistics and Payments |
| [quantities.md](quantities.md) | #773 | seeded, versioned distributions of operational quantities (trip distance, speed and duration, fuel, tolls, maintenance, delays, telemetry interval) with units, bounds and assumed-synthetic parameters |
| [maintenance.md](maintenance.md) | #768 | maintenance composed with MRO: the Fleet-side association of an MRO work order with a vehicle, raising and linking work orders, return to service, derived unavailability windows, replay and restart, MRO gaps |
| [dataset.md](dataset.md) | #770 | dataset configuration, profiles, identities and manifest, built on the canonical export contract |
| [anomalies.md](anomalies.md) | #776 | declared anomaly profiles (absence, association ambiguity, resolution inconsistency, delay, duplication, revision): scopes and rates per tenant, source, entity and period, independent seeded selection, corrupted variants of an untouched reference set, row marks, ledger and manifest fragment |
| [export.md](export.md) | #777 | export of a workload run: canonical entity and history datasets, telemetry, corrupted variants, ledgers and validation diagnostics as versioned record tables partitioned by tenant, manifest 1.1 with per-file SHA-256, atomic and idempotent publication, verifier |
| [reproducibility.md](reproducibility.md) | #778 | end-to-end reproducibility of the dataset: export fingerprints equal across reruns, restarts at every trigger, replays, crash recovery and retried ingestion on memory, SQLite and PostgreSQL; what another seed changes and what it does not; invariants in every scenario |
| [workload.md](workload.md) | #772 | opt-in workload mode: the Fleet job definition, trip requests arriving over the population, routing, the reconciliation that runs the lifecycles and reactions, the #698 decision-point gap, invariants and branch-share ground truth, restart, replay and crash equivalence |
| [population.md](population.md) | #771 | multi-tenant population of tenants, fleets, vehicles and drivers: sizing, skew, identities, persistence |
| [scenarios.md](scenarios.md) | #769 | integrated scenarios (one normal, four alternative), precedence between lifecycles, explicit reactions and their provenance, invariant and causal checks over a stored history, replay, restart and crash retry |
| [validation.md](validation.md) | #775 | batch validation of a tenant partition and its telemetry: references to tenant, vehicle, driver, assignment, trip and transaction, half-open intervals of assignments, trips, maintenance windows and telemetry, event time versus ingestion time, unresolved associations, flagged anomalies, diagnostics per entity and rule |
| [telemetry.md](telemetry.md) | #774 | telemetry observations derived from trip histories: record and identity, event and ingestion time, sampling inside trip intervals, odometer, speed, fuel level and ignition values, opt-in gaps, late delivery, duplicates and counter resets, deterministic streams, streaming volume, the #772 integration |
| [assignment-history.md](assignment-history.md) | #764 | temporal driver-to-vehicle assignments: lifecycle, non-overlap rules, effective and recording time, transfers, replay and reconstruction through the Engine |
| [trip-lifecycle.md](trip-lifecycle.md) | #766 | trip StateChart: planned, in progress, interrupted, completed, aborted and cancelled; preconditions on vehicle and assignment, event times, causal order, sampled completion and interruption branches, activity intervals and the telemetry correlation rule, replay and restart through the Engine |
| [transactions.md](transactions.md) | #767 | fuel and toll transactions as immutable third-party evidence: records, units and integer minor-unit money, timestamps, reversal and correction chains, duplicates, unresolved vehicles, derived trip and driver correlation, not consumption |
| [vehicle-lifecycle.md](vehicle-lifecycle.md) | #765 | vehicle operational StateChart: states, events, guards, invariants, the sampled fault triage and its dispatch through the Engine |
| [entities.md](entities.md) | #763 | typed tenant, fleet, vehicle and driver entities: stored and derived attributes, keys, validation, tenant-isolated reads |
| [dataset-v1/](dataset-v1/) | #770 | example configuration and manifest, checked by tests |

Typed configuration, identity, manifest, population and lifecycle code live in
`src/sose/examples/fleet_management/`.
