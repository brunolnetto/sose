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

### §3 status (#970, assessed 2026-12-22)

[Persistence compatibility](persistence-compatibility.md) gives, for each adapter and
from its code, the versions it stores and what opening a store does. It also covers
backup and restore, and how to detect and recover from a failed migration.

| Criterion | Status | Evidence |
|---|---|---|
| Schema and codec versions explicit | **gap** ([#993](https://github.com/brunolnetto/sose/issues/993)) | Every durable adapter stores a schema version for its main tables. Only `sqlite` stores a codec version (`sose_state.codec_version`, currently 2). The record-oriented adapters rely on self-describing tagged JSON, which fails closed on an unknown tag, class or field, but a change of meaning that keeps the names would go unnoticed. These tables have no version at all: the writer-scope and recovery-owner tables, the PostgreSQL resource ledger, the resource-intent tables and the domain entity stores. |
| Every supported schema bump has a tested migration path | met | `sqlite` 1 → 2: `test_sqlite_migrations.py::test_populated_v1_database_migrates_and_preserves_durable_state`; codec 1 → 2: `::test_codec_1_owner_qualified_snapshot_is_accepted_and_stamped_codec_2`. `sqlite_incremental` 1 and 2 → 3 and `postgres` 1 → 2: `test_persistence_adapter_conformance.py::test_a_populated_v1_schema_migrates_and_its_records_stay_readable`, plus `test_coverage_sqlite_incremental_edges.py::test_legacy_schema_migration_accepts_columns_already_present`. Mutations M-sqlite, M-sqlite_incremental and M-postgres in the matrix. Unowned ≤ 0.8 data goes through `sose migrate-owners` (`test_owner_migration.py`). `duckdb`, `ducklake` and `jsonl` have had no schema bump. |
| Future schemas and codecs rejected without mutation | **gap** ([#994](https://github.com/brunolnetto/sose/issues/994)) | Met for `sqlite` (`test_future_schema_is_rejected_without_mutation`, `test_future_codec_is_rejected_without_interpreting_payload`) and `sqlite_incremental` (`test_future_schema_is_rejected_and_constructor_rolls_back`). `postgres` refuses inside its bootstrap transaction, but the only test (`test_postgres_validation_and_guard_paths`) is mocked. `jsonl` refuses during replay, before any write, and its test (`test_jsonl_journal_rejects_unknown_schema_version`) checks only the refusal. `duckdb` and `ducklake` create `sose_record_meta` and `sose_record` before checking the version. A version-2 DuckDB file without `sose_record` is refused but gains that table (reproduced on main). |
| An external adapter survived real upgrade and reopen | **gap** ([#995](https://github.com/brunolnetto/sose/issues/995)) | `sqlite` survives one: the release upgrade gate (`scripts/check_release_upgrade.py`, `release.yml`) writes a mid-flight job with the previous minor's wheel, and this release reopens it and finishes it. If "external" means a server-backed (`remote`) adapter, nothing qualifies. PostgreSQL migration is tested only from a hand-built v1 layout, never from a released wheel. |
| Compatibility policy covers module and type-path changes | met | [Persistence compatibility § Codec class paths](persistence-compatibility.md#codec-class-paths), ADR-0011 point 5, [v0.11.0](../releases/v0.11.0.md). `tests/unit/sose/persistence/test_codec_class_path_pins.py` (new) finds every pinned class path in `src/sose` (27 today) and checks that each still encodes and resolves. It fails if a recorded pin is dropped. `test_od_module_paths_removed.py::test_persisted_entity_classes_keep_their_codec_class_path` checks the two paths kept after their modules were removed. Limitation: a persisted class moved *without* a pin is caught only when old data fails to decode. |
| Backup/restore and migration-failure recovery documented | met | [Persistence compatibility](persistence-compatibility.md), sections *Backup and restore*, *Detecting a failed or refused open* and *Recovering*. Migrations are atomic in `sqlite`, `sqlite_incremental` and `postgres`, which run them in one transaction. The other adapters have no migration. Findings recorded there: there is no downgrade; opening a store migrates it, and so does any CLI command that opens it, so the backup must come first; the `duckdb`/`ducklake` refusal creates tables. |
| Supported adapters decided; each passes conformance (gate item 4) | **gap, decision** ([#996](https://github.com/brunolnetto/sose/issues/996)) | Not decided. **Recommendation:** for 1.0, support `sqlite`, `sqlite_incremental` and `postgres`. They are T on every applicable row of the matrix, including migration, and run the Engine. Treat `jsonl`, `duckdb` and `ducklake` as experimental: they have no migration path, and DuckDB and DuckLake cannot run the Engine tick (#953). Treat `clickhouse` as a write-only mirror and `memory` as in-process only. The `postgres` cells need `SOSE_TEST_POSTGRES_DSN`, which the coverage job provides. |

Gaps to open as issues:

- *Record-oriented adapters: store a codec version, and version the auxiliary
  tables.* Alternatively, record a decision that the tagged codec and the
  fail-closed decode are enough.
- *DuckDB/DuckLake: refuse an unsupported schema before creating tables.* Also add
  no-mutation tests for `duckdb`, `ducklake` and `jsonl`, and one against a real
  PostgreSQL.
- *Release upgrade gate for PostgreSQL.* The previous minor's wheel writes a namespace,
  and this release reopens it and finishes the job. This is needed only if "external"
  means a server-backed adapter.
- *Decide the 1.0 supported adapters.* Record it in the matrix and the registry, and
  make every supported adapter's conformance job a required check.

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
