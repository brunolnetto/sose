# SOSE 1.0 readiness criteria

SOSE 1.0 should mean **compatibility confidence**, not feature completeness.

A library can always gain new adapters, domains, optimizations, and tooling after
1.0. The threshold is whether users can depend on the documented contract
without routine breaking changes.

## 1. Public API stability

Required evidence:

- `sose.api` has remained stable through at least one adoption-oriented minor
  release;
- public additions/removals are reviewed as compatibility changes;
- any replacement of a public symbol has exercised a documented deprecation
  cycle;
- public type/signature changes have executable anti-drift coverage;
- optional backends remain opt-in and do not make the core facade import-heavy.

1.0 promise:

- public API breaking changes require a major version;
- compatible additions may ship in minor versions;
- compatible fixes ship in patch versions.

## 2. Durable semantic compatibility

Required evidence:

- deterministic identity and event semantics remain stable across upgrades;
- ScheduledWork ownership/replay remains idempotent;
- Resource, Store, Container, and preemption terminal identities survive
  supported upgrades;
- restart equivalence remains green across supported persistence adapters;
- immutable occurrence/event history is not silently reinterpreted.

1.0 promise:

- supported upgrades preserve durable semantic truth or provide an explicit
  migration.

## 3. Persistence compatibility

Required evidence:

- schema and codec versions are explicit;
- every supported schema bump has a tested migration path;
- future schemas/codecs are rejected without mutation;
- at least one external persistence adapter has survived real upgrade/reopen
  usage;
- persistence compatibility policy covers module/type-path changes used by the
  durable codec;
- backup/restore and migration failure recovery are documented.

PostgreSQL is **not** itself a 1.0 requirement. A stable persistence contract is.

What each adapter guarantees today, guarantee by guarantee and with the test that
shows it, is in the
[persistence capability and conformance matrix](persistence-capability-matrix.md).
Its "guaranteed but untested" cells are open work before an adapter can be called
supported.

## 4. Release/distribution maturity

Required evidence:

- wheel and source distribution build on every change;
- built wheel installs in a clean environment;
- supported Python versions are explicit;
- release candidate metadata/tag/release-note checks are automated;
- published tags/artifacts are immutable;
- changelog and release closure documents describe actual behavior;
- at least two consecutive release cycles use the same release discipline.

## 5. Diagnostics and operability

Required evidence:

- users can inspect durable recovery position and subsystem ownership;
- consistency problems have stable machine-readable issue codes;
- support/debug guidance does not require backend-private state;
- common recovery failures have documented diagnostic paths;
- telemetry integrations, if added, observe rather than own semantic truth.

## 6. Performance characterization

Required evidence:

- benchmark workloads are reproducible and versioned;
- performance reports record environment metadata;
- key persistence/runtime cost centers are understood;
- any claimed performance targets are measured on controlled runners;
- optimizations do not weaken deterministic/restart semantics.

A specific throughput number is not a 1.0 gate unless the project publishes it
as an SLA.

## 7. Documentation/adoption

Required evidence:

- a new user can build a minimal restart-safe domain from public APIs;
- persistence setup/migration is documented;
- public vs advanced vs internal surfaces are documented;
- at least one external-user feedback cycle has informed docs/API decisions;
- References remain executable specifications rather than required reading for
  basic adoption.

## 8. Architecture restraint

Before 1.0, the project should re-evaluate abstractions that were deliberately
not promoted:

- Money;
- TemporalCapacity;
- QualifiedResource;
- generic inventory ledger.

They should enter core only if repeated independent domain/adoption evidence
shows a stable shared contract.

Absence of these abstractions is not a 1.0 blocker.

### §8 status (#975, assessed 2026-12-23)

The standing decision for the four abstractions is the one recorded in
[v0.8.0 § cross-domain abstractions deliberately not promoted](../releases/v0.8.0.md#cross-domain-abstractions-deliberately-not-promoted).
This re-evaluation lists what has changed since, so maintainers can confirm or
revise it; the recommendations below are the assessor's, not decisions.
`tests/unit/sose/architecture/test_unpromoted_abstractions.py` fails if any of the
four appears as a class in `sose.core` or a name in `sose.api.__all__`, so a
promotion has to come back to this table.

| Criterion | Status | Evidence |
|---|---|---|
| Money: re-evaluated, decision recorded | **gap** (decision not recorded; [#999](https://github.com/brunolnetto/sose/issues/999)) | v0.8 reopens Money when independent domains repeat a contract such as "immutable ledger posting". Since then `sose.accounting` posts immutable ledger lines as integer `amount_minor` plus `currency` (`accounting/posting.py`, `accounting/ledger.py`), while `composition/bindings.py` carries `amount: float` plus `currency`, and `unit_economics/results.py` an optional `currency`. Two representations of money now live outside the References. Recommendation: decide before 1.0 whether the accounting pair becomes a shared value type or stays package-local. |
| TemporalCapacity: re-evaluated, decision recorded | **gap** (decision not recorded; [#999](https://github.com/brunolnetto/sose/issues/999)) | v0.8 found two domains (Field Service, Hospitality) with different ownership lifecycles. Since then Fleet has its own half-open `Interval` for driver–vehicle assignments (`examples/fleet_management/assignment.py`, #764), and PostgreSQL has an opt-in temporal resource ledger ([PC6](pc6-authoritative-temporal-resource-ledger.md)). Each still owns a different lifecycle. Recommendation: keep it unpromoted for 1.0. |
| QualifiedResource: re-evaluated, decision recorded | **gap** (decision not recorded; [#999](https://github.com/brunolnetto/sose/issues/999)) | v0.8 had one domain (Field Service skill, territory and window eligibility). Fleet records a driver's `licence_class` and a vehicle's `required_licence_class` (`examples/fleet_management/entities.py`), but no assignment rule checks them yet, so there is still only one executable eligibility contract. Recommendation: keep it unpromoted. |
| Generic inventory ledger: re-evaluated, decision recorded | **gap** (decision not recorded; [#999](https://github.com/brunolnetto/sose/issues/999)) | v0.8: Warehouse separates allocation, physical projection and movement evidence. Since then the Warehouse Fulfillment workload keeps its own stock ledger (`examples/warehouse_fulfillment/workload_stock.py`, #744) and the Trading Company composition its replenishment (`composition/trading_company_replenishment.py`). Recommendation: keep it unpromoted. |
| ADR-0021 debt edges that must go before 1.0 | **gap** (decision not recorded; [#1000](https://github.com/brunolnetto/sose/issues/1000)) | [ADR-0021](decisions/adr-0021-package-import-rules.md) is Proposed. Its baseline in [`import-rules.v1.json`](import-rules.v1.json) holds 126 runtime edges, 18 of them against the target order (119 statements), and one type-checking edge (`domain` → `workload`). `tests/unit/sose/architecture/test_package_import_rules.py` fails on any new edge or extra statement, so the debt cannot grow. The edges are internal, so none breaks the public contract by itself, with one exception: `persistence/base.py` declares the `Persistence` port with records from `composition`, `jobs` and `sinks`. If [#978](https://github.com/brunolnetto/sose/issues/978) makes that port public, those three edges become part of the 1.0 contract. Recommendation: accept ADR-0021, tie the `persistence` → composition/jobs/sinks edges to the #978 outcome, and leave the `core` wiring and the `examples` edges for after 1.0. |

Proposed gap issues:

- "1.0 readiness §8: record promotion decisions for Money, TemporalCapacity,
  QualifiedResource and the inventory ledger" (the four abstraction rows);
- "1.0 readiness §8: accept ADR-0021 and decide which debt edges must be removed
  before 1.0" (the last row, after #978).

## 9. Proposed 1.0 release gate

A 1.0 release candidate should require:

1. all normal CI/release artifact gates green;
2. no unresolved public API migration;
3. no unresolved durable schema migration;
4. all supported persistence adapters pass conformance;
5. restart/hardening suites green;
6. release upgrade test from the previous supported minor version;
7. completed 1.0 compatibility/release document;
8. no known defect that can corrupt durable semantic truth.

## Decision rule

Do not release 1.0 because the feature list looks long.

Release 1.0 when:

> the cost of preserving the documented contract is understood and accepted,
> and users can upgrade without guessing what durable truth means.
