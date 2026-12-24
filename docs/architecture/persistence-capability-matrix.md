# Persistence adapter capability and conformance matrix

Issue #907. This page states which semantic guarantees each registered persistence
adapter provides, and which test shows it. The machine-readable source is
[`persistence-capability-matrix.v1.json`](persistence-capability-matrix.v1.json); the
section between the generated markers below is rendered from it, and
`tests/unit/sose/persistence/test_persistence_capability_matrix.py` fails when the two
drift apart.

## How to read a cell

- **T**, guaranteed and tested: the cell cites tests that fail when the guarantee is
  broken. Each such cell names the mutation that showed it (see *Mutation evidence*).
  That evidence is a hand-run audit recorded with its date and commit; CI checks the
  record's consistency, not the mutations themselves.
- **G**, guaranteed but untested: the adapter declares the capability (registry flag
  or durable-candidate status) and no test runs it. Each G cell is a follow-up issue.
- **N**, not provided: the adapter does not offer the guarantee; the reason says why.
- **—**, not applicable: the guarantee has no meaning for the adapter; the reason
  says why.

The matrix is also held to the adapter registry
(`src/sose/persistence/registry.py`): for a guarantee mapped to a registry flag, a
flag set to True must be a T or G cell, and a T or G cell needs the flag set to True.

## Where the tests live

- `tests/support/persistence_conformance.py`: `PersistenceConformanceSuite`, the
  contract through one live handle.
- `tests/support/durable_persistence_conformance.py`:
  `DurablePersistenceConformanceSuite`, the contract through a closed and reopened
  handle (crash after the durable write, retry after reopen, order and owner isolation
  after reopen, canonical export bytes).
- `tests/unit/sose/persistence/test_persistence_adapter_conformance.py` runs both
  suites, parametrized over the adapters in `tests/support/persistence_adapters.py`,
  plus namespace isolation and legacy-schema migration for the namespaced adapters.
  The PostgreSQL parameters need `SOSE_TEST_POSTGRES_DSN`; in CI the coverage job
  provides it.
- The `ducklake` parameters run where the DuckLake extension is already installed and
  skip elsewhere: DuckDB downloads it at first use, and the tests never do. The
  `ducklake conformance` CI job (a required check) installs one pinned build:
  it caches the artifact by DuckDB version, extension version and SHA-256, downloads
  it only on a cache miss, checks the SHA-256 on every run, and sets
  `SOSE_TEST_DUCKLAKE_REQUIRED=1` so that a missing extension fails instead of
  skipping (#951).

`ducklake` and `clickhouse` are adapters, not sinks, and stay in the matrix.

ClickHouse's one declared guarantee, concurrent writers, is tested against a real
server by `tests/e2e/sose/persistence/test_clickhouse_concurrent_writers.py`, which
skips without `SOSE_TEST_CLICKHOUSE_HOST`. The `clickhouse concurrent writers` CI job
(a required check) runs it against a pinned `clickhouse/clickhouse-server`
service container (#952).

## Support tiers

Since #996 each adapter has a 1.0 support tier, held in the JSON's `support_tiers`
field and rendered below under *Tier by adapter*. Only the *supported* adapters (`sqlite`,
`sqlite_incremental`, `postgres`) are covered by the persistence compatibility promise
in the [release policy](../releases/release-policy.md#persistence-compatibility-in-1x).
`test_every_adapter_has_a_support_tier_and_supported_ones_are_tested` fails if an
adapter has no tier, or a supported adapter has a G cell or an untested migration
row. Their N cells are the concurrent-writers row of `sqlite` and
`sqlite_incremental`, which are single-writer by design.

<!-- BEGIN GENERATED from persistence-capability-matrix.v1.json -->

## Tier by adapter

Maintainer decision of 2026-12-23 (#996).

| Adapter | Tier | Meaning |
|---|---|---|
| `memory` | in process | Nothing outlives the process, so there is no durable format to keep compatible. The canonical reference backend. |
| `sqlite` | supported | Covered by the 1.0 persistence compatibility promise: a store written by a 1.x release opens in every later 1.x release (release-policy.md). |
| `sqlite_incremental` | supported | Covered by the 1.0 persistence compatibility promise: a store written by a 1.x release opens in every later 1.x release (release-policy.md). |
| `jsonl` | experimental | No promise on the storage format or the conformance level: a minor release may change either, and a store it wrote need not open in a later release. Removing or renaming the adapter class still follows the deprecation cycle wherever it is public API. |
| `postgres` | supported | Covered by the 1.0 persistence compatibility promise: a store written by a 1.x release opens in every later 1.x release (release-policy.md). |
| `duckdb` | experimental | No promise on the storage format or the conformance level: a minor release may change either, and a store it wrote need not open in a later release. Removing or renaming the adapter class still follows the deprecation cycle wherever it is public API. |
| `ducklake` | experimental | No promise on the storage format or the conformance level: a minor release may change either, and a store it wrote need not open in a later release. Removing or renaming the adapter class still follows the deprecation cycle wherever it is public API. |
| `clickhouse` | experimental mirror | Experimental and write-only: a mirror of committed state for analytics, never read back, so it is no source of truth and has no storage-format promise. Removing or renaming the adapter class still follows the deprecation cycle wherever it is public API. |

## Matrix

T: guaranteed and tested. G: guaranteed but untested. N: not provided. —: not applicable.

| Guarantee | `memory` | `sqlite` | `sqlite_incremental` | `jsonl` | `postgres` | `duckdb` | `ducklake` | `clickhouse` |
|---|---|---|---|---|---|---|---|---|
| Atomic commit | **T** | **T** | **T** | **T** | **T** | **T** | **T** | N |
| Idempotent retry | **T** | **T** | **T** | **T** | **T** | **T** | **T** | N |
| Crash recovery (durable replay) | — | **T** | **T** | **T** | **T** | **T** | **T** | N |
| Namespace / organization isolation | **T** | **T** | **T** | **T** | **T** | **T** | **T** | — |
| Ordering of events and schedules | **T** | **T** | **T** | **T** | **T** | **T** | **T** | — |
| Concurrent writers / workers | N | N | N | N | **T** | N | N | **T** |
| Migration and legacy read | — | **T** | **T** | N | **T** | N | N | N |
| Export byte identity | — | **T** | **T** | **T** | **T** | **T** | **T** | — |

## Evidence by guarantee

### Atomic commit

The writes of one transaction become durable together or not at all, including when the process dies after the adapter's durable write and before the commit is acknowledged.

Registry flags: `transactional_commits`.

- `memory` (T): `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::TestSharedContract::test_transaction_exception_rolls_back_every_write[memory]` (mutations: A-memory)
- `sqlite` (T): `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::TestDurableContract::test_a_crash_after_the_durable_write_leaves_no_partial_transaction[sqlite]` (mutations: A-sqlite)
- `sqlite_incremental` (T): `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::TestDurableContract::test_a_crash_after_the_durable_write_leaves_no_partial_transaction[sqlite_incremental]` (mutations: A-sqlite_incremental)
- `jsonl` (T): `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::TestDurableContract::test_a_crash_after_the_durable_write_leaves_no_partial_transaction[jsonl]` (mutations: A-jsonl). A crash leaves a torn last line, which replay ignores; the next commit settles it first (fixed in this change).
- `postgres` (T): `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::TestDurableContract::test_a_crash_after_the_durable_write_leaves_no_partial_transaction[postgres]` (mutations: A-postgres)
- `duckdb` (T): `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::TestDurableContract::test_a_crash_after_the_durable_write_leaves_no_partial_transaction[duckdb]` (mutations: A-duckdb)
- `ducklake` (T): `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::TestDurableContract::test_a_crash_after_the_durable_write_leaves_no_partial_transaction[ducklake]` (mutations: A-ducklake). Runs where the DuckLake extension is installed; the ducklake conformance CI job installs a pinned, checksummed copy.
- `clickhouse` (N): transactional_commits is False: the snapshot is appended after the in-memory commit, so a crash between the two loses it in ClickHouse.

### Idempotent retry

Retrying an identical write is accepted and changes nothing; a conflicting write under the same identity and a completed request are refused, also after a reopen.

Registry flags: none.

- `memory` (T): `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::TestSharedContract::test_identical_definition_save_is_idempotent[memory]`; `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::TestSharedContract::test_conflicting_definition_is_rejected_without_partial_commit[memory]`; `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::TestSharedContract::test_completed_request_identity_cannot_be_reopened[memory]` (mutations: I-identical, I-conflict, I-terminal)
- `sqlite` (T): `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::TestDurableContract::test_a_retry_after_reopen_is_idempotent_or_refused[sqlite]` (mutations: I-identical, I-conflict, I-terminal)
- `sqlite_incremental` (T): `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::TestDurableContract::test_a_retry_after_reopen_is_idempotent_or_refused[sqlite_incremental]` (mutations: I-identical, I-conflict, I-terminal)
- `jsonl` (T): `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::TestDurableContract::test_a_retry_after_reopen_is_idempotent_or_refused[jsonl]` (mutations: I-identical, I-conflict, I-terminal)
- `postgres` (T): `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::TestDurableContract::test_a_retry_after_reopen_is_idempotent_or_refused[postgres]` (mutations: I-identical, I-conflict, I-terminal). Uncertain-commit retries are also exercised by tests/e2e/sose/persistence/test_postgres_pc6_uncertain_ack_commit.py (not mutation-checked here).
- `duckdb` (T): `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::TestDurableContract::test_a_retry_after_reopen_is_idempotent_or_refused[duckdb]` (mutations: I-identical, I-conflict, I-terminal)
- `ducklake` (T): `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::TestDurableContract::test_a_retry_after_reopen_is_idempotent_or_refused[ducklake]` (mutations: I-ducklake). Runs where the DuckLake extension is installed; the ducklake conformance CI job installs a pinned, checksummed copy.
- `clickhouse` (N): Every commit appends a new snapshot_id, so a retried commit appends a second snapshot. ClickHouse is written, never read back: the adapter appends a snapshot per commit and cannot be reopened as a source (process_durable and restart_reconstructible are False).

### Crash recovery (durable replay)

Every committed record is read back unchanged by a new handle on the same store after the previous one is closed.

Registry flags: `process_durable`.

- `memory` (—): In-process by design (process_durable is False): nothing outlives the process.
- `sqlite` (T): `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::TestDurableContract::test_committed_records_survive_close_and_reopen[sqlite]` (mutations: R-sqlite)
- `sqlite_incremental` (T): `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::TestDurableContract::test_committed_records_survive_close_and_reopen[sqlite_incremental]` (mutations: R-sqlite_incremental)
- `jsonl` (T): `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::TestDurableContract::test_committed_records_survive_close_and_reopen[jsonl]` (mutations: R-jsonl)
- `postgres` (T): `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::TestDurableContract::test_committed_records_survive_close_and_reopen[postgres]` (mutations: R-postgres)
- `duckdb` (T): `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::TestDurableContract::test_committed_records_survive_close_and_reopen[duckdb]` (mutations: R-duckdb)
- `ducklake` (T): `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::TestDurableContract::test_committed_records_survive_close_and_reopen[ducklake]` (mutations: R-ducklake). Runs where the DuckLake extension is installed; the ducklake conformance CI job installs a pinned, checksummed copy.
- `clickhouse` (N): ClickHouse is written, never read back: the adapter appends a snapshot per commit and cannot be reopened as a source (process_durable and restart_reconstructible are False).

### Namespace / organization isolation

Owner-scoped records (positions, committed ticks, scenario state) of distinct owners are independent, across a reopen; where the adapter hosts several namespaces in one database, they do not see each other's records.

Registry flags: none.

- `memory` (T): `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::TestSharedContract::test_owner_scoped_records_are_isolated_between_owners[memory]` (mutations: S-owner). One store per instance: namespaces do not apply.
- `sqlite` (T): `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::TestDurableContract::test_owner_scoped_records_are_isolated_across_reopen[sqlite]` (mutations: S-owner). One store per file: namespaces do not apply.
- `sqlite_incremental` (T): `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::TestDurableContract::test_owner_scoped_records_are_isolated_across_reopen[sqlite_incremental]`; `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::test_namespaces_of_one_database_are_isolated[sqlite_incremental]` (mutations: S-owner, S-namespace-sqlite_incremental)
- `jsonl` (T): `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::TestDurableContract::test_owner_scoped_records_are_isolated_across_reopen[jsonl]` (mutations: S-owner). One store per file: namespaces do not apply.
- `postgres` (T): `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::TestDurableContract::test_owner_scoped_records_are_isolated_across_reopen[postgres]`; `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::test_namespaces_of_one_database_are_isolated[postgres]` (mutations: S-owner, S-namespace-postgres)
- `duckdb` (T): `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::TestDurableContract::test_owner_scoped_records_are_isolated_across_reopen[duckdb]` (mutations: S-owner). One store per file: namespaces do not apply.
- `ducklake` (T): `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::TestDurableContract::test_owner_scoped_records_are_isolated_across_reopen[ducklake]` (mutations: S-ducklake). One store per catalog: namespaces do not apply. Runs where the DuckLake extension is installed; the ducklake conformance CI job installs a pinned, checksummed copy.
- `clickhouse` (—): ClickHouse is written, never read back: the adapter appends a snapshot per commit and cannot be reopened as a source (process_durable and restart_reconstructible are False).

### Ordering of events and schedules

The event log keeps append order and sequence-bearing records read back in semantic order, not storage order, also after a reopen.

Registry flags: none.

- `memory` (T): `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::TestSharedContract::test_sequence_order_is_backend_independent[memory]` (mutations: O-memory)
- `sqlite` (T): `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::TestDurableContract::test_event_log_and_schedule_order_survive_reopen[sqlite]` (mutations: O-sqlite)
- `sqlite_incremental` (T): `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::TestDurableContract::test_event_log_and_schedule_order_survive_reopen[sqlite_incremental]` (mutations: O-sqlite_incremental)
- `jsonl` (T): `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::TestDurableContract::test_event_log_and_schedule_order_survive_reopen[jsonl]` (mutations: O-jsonl)
- `postgres` (T): `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::TestDurableContract::test_event_log_and_schedule_order_survive_reopen[postgres]` (mutations: O-postgres)
- `duckdb` (T): `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::TestDurableContract::test_event_log_and_schedule_order_survive_reopen[duckdb]` (mutations: O-duckdb)
- `ducklake` (T): `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::TestDurableContract::test_event_log_and_schedule_order_survive_reopen[ducklake]` (mutations: O-ducklake). Runs where the DuckLake extension is installed; the ducklake conformance CI job installs a pinned, checksummed copy.
- `clickhouse` (—): ClickHouse is written, never read back: the adapter appends a snapshot per commit and cannot be reopened as a source (process_durable and restart_reconstructible are False).

### Concurrent writers / workers

Independent connections commit disjoint records at the same time without losing either update.

Registry flags: `concurrent_writers`.

- `memory` (N): concurrent_writers is False: a transaction publishes a whole-state fork and the last commit wins.
- `sqlite` (N): concurrent_writers is False: one writer at a time (BEGIN IMMEDIATE), whole snapshot per commit.
- `sqlite_incremental` (N): concurrent_writers is False: a second writer gets an explicit lock failure (tests/unit/sose/persistence/test_sqlite_incremental_concurrency.py::test_second_writer_gets_explicit_lock_failure_while_first_holds_write_lock).
- `jsonl` (N): concurrent_writers is False: single-writer append-only journal.
- `postgres` (T): `tests/e2e/sose/persistence/test_postgres_persistence.py::test_postgres_independent_connections_commit_disjoint_records_concurrently` (mutations: C-postgres). Disjoint records only: stale same-record writes are last-writer-wins (persistence-adapter-roadmap.md).
- `duckdb` (N): concurrent_writers is False: one local DuckDB file and connection.
- `ducklake` (N): concurrent_writers is False.
- `clickhouse` (T): `tests/e2e/sose/persistence/test_clickhouse_concurrent_writers.py::test_concurrent_writers_append_every_snapshot_whole_and_unmixed` (mutations: C-clickhouse). Concurrent append-only snapshot inserts, not transactional writers: each handle keeps its own in-memory state, and six writers committing at once must store every snapshot whole, once and unmixed. Needs a ClickHouse server: the clickhouse concurrent writers CI job provides one.

### Migration and legacy read

A store written by an older supported schema opens, migrates once and reads its records.

Registry flags: `schema_migrations`.

- `memory` (—): Nothing is persisted, so there is no schema to migrate.
- `sqlite` (T): `tests/unit/sose/persistence/test_sqlite_migrations.py::test_populated_v1_database_migrates_and_preserves_durable_state` (mutations: M-sqlite)
- `sqlite_incremental` (T): `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::test_a_populated_v1_schema_migrates_and_its_records_stay_readable[sqlite_incremental]` (mutations: M-sqlite_incremental)
- `jsonl` (N): schema_migrations is False: journal schema 1 and 2 lines are both read (#993); any other is refused.
- `postgres` (T): `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::test_a_populated_v1_schema_migrates_and_its_records_stay_readable[postgres]` (mutations: M-postgres)
- `duckdb` (N): schema_migrations is False: the 1 → 2 version-table step (#993) is tested in `tests/unit/sose/persistence/test_record_versions.py`, but a T cell also needs the shared `test_a_populated_v1_schema_migrates_and_its_records_stay_readable` case and a killed migration mutation, and neither covers DuckDB yet; any schema other than 1 or 2 is refused.
- `ducklake` (N): schema_migrations is False: the 1 → 2 version-table step (#993) is tested in `tests/unit/sose/persistence/test_record_versions.py`, but a T cell also needs the shared `test_a_populated_v1_schema_migrates_and_its_records_stay_readable` case and a killed migration mutation, and neither covers DuckLake yet; any schema other than 1 or 2 is refused.
- `clickhouse` (N): schema_migrations is False: CREATE TABLE IF NOT EXISTS only.

### Export byte identity

A run persisted in the adapter and reopened exports the same canonical bytes as the same run on the canonical backend (MemoryPersistence).

Registry flags: none.

- `memory` (—): The canonical backend: the reference every other adapter is compared with.
- `sqlite` (T): `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::TestDurableContract::test_canonical_export_is_byte_identical_after_reopen[sqlite]` (mutations: E-sqlite, E-order-sqlite)
- `sqlite_incremental` (T): `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::TestDurableContract::test_canonical_export_is_byte_identical_after_reopen[sqlite_incremental]` (mutations: E-sqlite_incremental, E-order-sqlite_incremental)
- `jsonl` (T): `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::TestDurableContract::test_canonical_export_is_byte_identical_after_reopen[jsonl]` (mutations: E-jsonl, E-order-jsonl)
- `postgres` (T): `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::TestDurableContract::test_canonical_export_is_byte_identical_after_reopen[postgres]` (mutations: E-postgres, E-order-postgres)
- `duckdb` (T): `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::TestDurableContract::test_canonical_export_is_byte_identical_after_reopen[duckdb]` (mutations: E-duckdb, E-order-duckdb)
- `ducklake` (T): `tests/unit/sose/persistence/test_persistence_adapter_conformance.py::TestDurableContract::test_canonical_export_is_byte_identical_after_reopen[ducklake]` (mutations: E-ducklake). Runs where the DuckLake extension is installed; the ducklake conformance CI job installs a pinned, checksummed copy.
- `clickhouse` (—): Cannot be reopened as a source. ClickHouse is written, never read back: the adapter appends a snapshot per commit and cannot be reopened as a source (process_durable and restart_reconstructible are False).

## Mutation evidence

A recorded audit, run by hand on 2026-12-22 at commit `d67d353ee74a`, unless the *Run* column names a later run. Each mutation was applied to the working tree as a scratch patch, never committed; only its cited tests were run; the file was restored. CI does not re-run it: the matrix tests check only that this record is consistent (ids, guarantees, results), not that each mutation still makes its cited test fail. Re-run it by hand when a cited test or adapter changes.

| Mutation | Guarantee | File | Change | Tests run | Result | Run |
|---|---|---|---|---|---|---|
| A-memory | atomic_commit | `src/sose/persistence/memory.py` | the transaction writes the live state instead of a fork | 1 | killed | 2026-12-22 `d67d353ee74a` |
| A-sqlite | atomic_commit | `src/sose/persistence/sqlite.py` | a failed transaction commits instead of rolling back | 1 | killed | 2026-12-22 `d67d353ee74a` |
| A-sqlite_incremental | atomic_commit | `src/sose/persistence/sqlite_incremental.py` | a failed transaction commits instead of rolling back | 1 | killed | 2026-12-22 `d67d353ee74a` |
| A-jsonl | atomic_commit | `src/sose/persistence/jsonl_journal.py` | a transaction is journaled one line per record | 1 | killed | 2026-12-22 `d67d353ee74a` |
| A-duckdb | atomic_commit | `src/sose/persistence/duckdb.py` | a failed transaction commits instead of rolling back | 1 | killed | 2026-12-22 `d67d353ee74a` |
| A-postgres | atomic_commit | `src/sose/persistence/postgres.py` | no database transaction: each autocommit statement is durable alone | 1 | killed | 2026-12-22 `d67d353ee74a` |
| R-sqlite | crash_recovery | `src/sose/persistence/sqlite.py` | the commit is never made durable | 1 | killed | 2026-12-22 `d67d353ee74a` |
| R-sqlite_incremental | crash_recovery | `src/sose/persistence/sqlite_incremental.py` | the commit is never made durable | 1 | killed | 2026-12-22 `d67d353ee74a` |
| R-jsonl | crash_recovery | `src/sose/persistence/jsonl_journal.py` | the journal is lost after each commit | 1 | killed | 2026-12-22 `d67d353ee74a` |
| R-duckdb | crash_recovery | `src/sose/persistence/duckdb.py` | the commit is never made durable | 1 | killed | 2026-12-22 `d67d353ee74a` |
| R-postgres | crash_recovery | `src/sose/persistence/postgres_writes.py` | record changes are never written | 1 | killed | 2026-12-22 `d67d353ee74a` |
| I-conflict | idempotent_retry | `src/sose/persistence/memory_uow_stores.py` | a conflicting definition overwrites the stored one | 6 | killed | 2026-12-22 `d67d353ee74a` |
| I-identical | idempotent_retry | `src/sose/persistence/memory_uow_stores.py` | an identical retried definition is refused | 6 | killed | 2026-12-22 `d67d353ee74a` |
| I-terminal | idempotent_retry | `src/sose/persistence/memory_uow_stores.py` | a completed request can be reopened | 6 | killed | 2026-12-22 `d67d353ee74a` |
| O-memory | ordering | `src/sose/persistence/memory_reads.py` | demands are read in storage order, not sequence order | 1 | killed | 2026-12-22 `d67d353ee74a` |
| O-sqlite | ordering | `src/sose/persistence/sqlite.py` | the snapshot stores the event log reversed | 1 | killed | 2026-12-22 `d67d353ee74a` |
| O-sqlite_incremental | ordering | `src/sose/persistence/sqlite_incremental.py` | record positions are written negated (reversed order) | 1 | killed | 2026-12-22 `d67d353ee74a` |
| O-jsonl | ordering | `src/sose/persistence/jsonl_journal.py` | record positions are journaled negated (reversed order) | 1 | killed | 2026-12-22 `d67d353ee74a` |
| O-duckdb | ordering | `src/sose/persistence/duckdb.py` | record positions are written negated (reversed order) | 1 | killed | 2026-12-22 `d67d353ee74a` |
| O-postgres | ordering | `src/sose/persistence/postgres_writes.py` | event-log positions are written negated (reversed order) | 1 | killed | 2026-12-22 `d67d353ee74a` |
| S-owner | isolation | `src/sose/persistence/memory_uow_core.py` | a committed tick is written for every owner | 6 | killed | 2026-12-22 `d67d353ee74a` |
| S-namespace-sqlite_incremental | isolation | `src/sose/persistence/sqlite_incremental.py` | every namespace shares one record table | 1 | killed | 2026-12-22 `d67d353ee74a` |
| S-namespace-postgres | isolation | `src/sose/persistence/postgres.py` | every namespace shares one record table | 1 | killed | 2026-12-22 `d67d353ee74a` |
| C-postgres | concurrent_writers | `src/sose/persistence/postgres_writes.py` | each commit rewrites every record of its snapshot, not only its own | 1 | killed | 2026-12-22 `d67d353ee74a` |
| M-sqlite | migration | `src/sose/persistence/sqlite_migrations.py` | the v1 to v2 migration does nothing | 1 | killed | 2026-12-22 `d67d353ee74a` |
| M-sqlite_incremental | migration | `src/sose/persistence/sqlite_incremental_schema.py` | the v1 migration step is skipped | 1 | killed | 2026-12-22 `d67d353ee74a` |
| M-postgres | migration | `src/sose/persistence/postgres_schema.py` | the v1 migration step is skipped | 1 | killed | 2026-12-22 `d67d353ee74a` |
| E-sqlite | export_byte_identity | `src/sose/persistence/sqlite.py` | reopening drops the preemptive grant history | 1 | killed | 2026-12-22 `d67d353ee74a` |
| E-sqlite_incremental | export_byte_identity | `src/sose/persistence/sqlite_incremental.py` | reopening drops the preemptive grant history | 1 | killed | 2026-12-22 `d67d353ee74a` |
| E-jsonl | export_byte_identity | `src/sose/persistence/jsonl_journal.py` | replay drops the preemptive grant history | 1 | killed | 2026-12-22 `d67d353ee74a` |
| E-duckdb | export_byte_identity | `src/sose/persistence/duckdb.py` | reopening drops the preemptive grant history | 1 | killed | 2026-12-22 `d67d353ee74a` |
| E-postgres | export_byte_identity | `src/sose/persistence/postgres.py` | reopening drops the preemptive grant history | 1 | killed | 2026-12-22 `d67d353ee74a` |
| E-order-sqlite | export_byte_identity | `src/sose/persistence/sqlite.py` | the snapshot stores the event log reversed; the export's state-entry ordinals change | 1 | killed | 2026-12-22 `d67d353ee74a` |
| E-order-sqlite_incremental | export_byte_identity | `src/sose/persistence/sqlite_incremental.py` | record positions are written negated (reversed order); the export's state-entry ordinals change | 1 | killed | 2026-12-22 `d67d353ee74a` |
| E-order-jsonl | export_byte_identity | `src/sose/persistence/jsonl_journal.py` | record positions are journaled negated (reversed order); the export's state-entry ordinals change | 1 | killed | 2026-12-22 `d67d353ee74a` |
| E-order-duckdb | export_byte_identity | `src/sose/persistence/duckdb.py` | record positions are written negated (reversed order); the export's state-entry ordinals change | 1 | killed | 2026-12-22 `d67d353ee74a` |
| E-order-postgres | export_byte_identity | `src/sose/persistence/postgres_writes.py` | event-log positions are written negated (reversed order); the export's state-entry ordinals change | 1 | killed | 2026-12-22 `d67d353ee74a` |
| A-ducklake | atomic_commit | `src/sose/persistence/ducklake.py` | each record change is committed on its own | 1 | killed | 2026-12-22 `52d82bfe0b86` |
| R-ducklake | crash_recovery | `src/sose/persistence/ducklake.py` | record changes are never written | 1 | killed | 2026-12-22 `52d82bfe0b86` |
| I-ducklake | idempotent_retry | `src/sose/persistence/ducklake.py` | store definitions are never written, so a reopened handle accepts a conflicting definition | 1 | killed | 2026-12-22 `52d82bfe0b86` |
| O-ducklake | ordering | `src/sose/persistence/ducklake.py` | record positions are written negated (reversed order) | 1 | killed | 2026-12-22 `52d82bfe0b86` |
| S-ducklake | isolation | `src/sose/persistence/ducklake.py` | owner-scoped positions and committed ticks are written under one shared key | 1 | killed | 2026-12-22 `52d82bfe0b86` |
| E-ducklake | export_byte_identity | `src/sose/persistence/ducklake.py` | the preemptive grant history is never written; the reopened export refuses the run | 1 | killed | 2026-12-22 `52d82bfe0b86` |
| C-clickhouse | concurrent_writers | `src/sose/persistence/clickhouse.py` | snapshot ids are a per-handle commit counter, so concurrent writers' snapshots share ids and mix | 1 | killed | 2026-12-22 `52d82bfe0b86` |

## Known limitations

None recorded.

<!-- END GENERATED -->
