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

### §7 status (#974, assessed 2026-12-23)

The adoption path is the [getting-started guide](../getting-started/README.md):
[Build your first durable domain](../getting-started/first-domain.md), then the
README quickstart. Both are now executed by tests.

| Criterion | Status | Evidence |
|---|---|---|
| A new user can build a minimal restart-safe domain from public APIs | met | `tests/unit/sose/examples/tutorial_job/test_first_domain_guide.py` runs every Python block of [first-domain.md](../getting-started/first-domain.md) top to bottom as one script, and step by step: the backend advances part way, a restart after that progress starts at the persisted `simulation_position` (or the origin when nothing has committed) and rebuilds the pending completion from durable ScheduledWork, and the same code then runs against SQLite. `test_guide_imports_only_the_public_facade_and_the_named_backend` fails if the guide imports anything but `sose.api` and the explicitly optional `sose.backends.simpy`. Running it found two defects, corrected in #974: `Engine(...)` lacked the required `owner_id`, and the restart step called the test helper `restart_reference_runtime`, which is not public. `tests/unit/sose/cli/test_readme_quickstart.py` runs the README quickstart commands (`init`, `validate`, `apply`, `run`, `inspect`) as written. The tutorial domain itself is `sose.examples.tutorial_job` (`tests/unit/sose/examples/tutorial_job/test_tutorial_job.py`, `tests/integration/sose/workload/test_tutorial_workload.py`). |
| Persistence setup and migration are documented | met | Setup: [storage configuration](../getting-started/storage-config.md) (adapter choice, required capabilities, sinks; moving a job between databases is an explicit step, never implicit). Schema migration: [SQLite migrations](sqlite-migrations.md), [PostgreSQL persistence](postgres-persistence.md) (`schema_migrations` table), and the `schema_migrations` row of the [capability matrix](persistence-capability-matrix.md), whose cells cite `test_populated_v1_database_migrates_and_preserves_durable_state` and `test_a_populated_v1_schema_migrates_and_its_records_stay_readable`. Upgrades: each [release note](../releases/README.md) carries its migration guidance, and the release workflow's "Upgrade gate from the previous minor" step runs `scripts/check_release_upgrade.py` against the previous minor's wheel. |
| Public, advanced and internal surfaces are documented | met | [Public API contract](public-api.md) defines the public (`sose.api.__all__`), advanced, compatibility-only and internal tiers, and says that References are not a reusable business-domain API. `tests/unit/sose/architecture/test_public_api_tiers_doc.py` fails if a documented advanced module no longer exists or the public tier's contract test moves. Open decision: [#978](https://github.com/brunolnetto/sose/issues/978) decides whether the `Persistence` and `UnitOfWork` protocols, listed today under the public tier, stay public or become advanced; the tier text changes with that decision. |
| At least one external-user feedback cycle has informed docs/API decisions | **gap** ([#998](https://github.com/brunolnetto/sose/issues/998)) | The 2026-12 outside contributions (PRs #928, #929, #931 and the design drafts on #906 and #907) fed the decisions recorded on 2026-12-22 for #906, #907 and #911. Those contributors worked from maintainer-written task prompts rather than adopting SOSE for their own use, so whether this counts as an external-user feedback cycle is a maintainer call that has not been recorded. |
| References remain executable specifications rather than required reading for basic adoption | met | The getting-started README sends new users to the one-entity tutorial first and to the References only afterwards; first-domain.md uses no Reference. [Public API contract § Internal](public-api.md#internal) classifies `sose.examples` as executable specifications. The References are checked by [reference conformance](reference-conformance.md) (`tests/e2e/sose/testing/reference/test_reference_conformance.py`). |

Gap issue: [#998](https://github.com/brunolnetto/sose/issues/998) (external-user feedback cycle).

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
