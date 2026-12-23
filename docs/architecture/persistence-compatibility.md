# Persistence compatibility: versions, migrations, backup and recovery

Issue #970 (1.0 readiness §3). This page describes what each persistence adapter does
with schema and codec versions when a store is opened, how to back a store up and
restore it, and how to tell that a migration failed and recover from it. Each
statement comes from the adapter code on main, which is named in the text. Which
guarantee each adapter has, and the test that shows it, is in the
[capability and conformance matrix](persistence-capability-matrix.md). The SQLite
snapshot adapter's own migration rules are in [SQLite migrations](sqlite-migrations.md).

## Versions by adapter

| Adapter | Where the version is stored | Schema | Codec version | Migrations on open | Any other version |
|---|---|---|---|---|---|
| `sqlite` (`SQLitePersistence`) | `sose_state.schema_version`, `sose_state.codec_version` | 2 | 2, stored | schema 1 → 2; a codec 1 owner-qualified snapshot is stamped codec 2 | A newer schema or codec is refused. An unowned ≤ 0.8 snapshot is refused with `LegacyUnownedSnapshotError` |
| `sqlite_incremental` | `<namespace>_record_meta.schema_version`; codec and tables in `<namespace>_record_version` | 4 | 2, stored | 1, 2 and 3 → 4 | refused, as is a newer or unknown codec or table version |
| `postgres` | `<namespace>_record_meta.schema_version`; codec and tables in `<namespace>_record_version` | 3 | 2, stored | 1 and 2 → 3 | refused, as is a newer or unknown codec or table version |
| `duckdb` | `sose_record_meta.schema_version`; codec in `sose_record_version` | 2 | 2, stored | 1 → 2 | refused, as is a newer codec or an unknown component |
| `ducklake` | `sose_record_meta.schema_version` and `sose_record_version` in the catalog | 2 | 2, stored | 1 → 2 | refused, as is a newer codec or an unknown component |
| `jsonl` | `schema_version` and `codec_version` on every journal line | 2 | 2, on every schema 2 line | none needed: schema 1 lines are read as codec 2, and new lines are schema 2 | refused, on any line |
| `clickhouse` | none | — | — | none (`CREATE TABLE IF NOT EXISTS`) | not checked: the adapter only writes |
| `memory` | nothing persisted | — | — | — | — |

The record-oriented adapters store each record as tagged JSON from
`sose.persistence.codec`, whose format version is `codec.CODEC_VERSION` (2, the
owner-qualified state of ADR-0009; `sqlite` stores the same number). Every record names its value types (`__sose_type__`, and
`module:Name` for dataclasses and enums). `records_to_state` decodes every record
when a store is opened. An unknown collection, tag or class, or a field the class
does not accept, raises before anything is written. The stored codec version also
catches a change that keeps the names but changes what a field means: the release
that makes it bumps `CODEC_VERSION`, and older releases then refuse the store.

### Version tables (#993)

Each record store has one version table with a row per component: `codec`, and one
row per auxiliary table group. The versions this release knows are in
`sose.persistence.record_versions` (`AUXILIARY_TABLE_VERSIONS`), all currently 1:

| Component | Tables | Version table | Stamped by |
|---|---|---|---|
| `codec` | every record payload | every version table below | the adapter, on open |
| `writer_scope` | `<namespace>_writer_scope` | `<namespace>_record_version` | `sqlite_incremental`, `postgres`, on open |
| `recovery_owner` | `<namespace>_recovery_owner` | `<namespace>_record_version` | `sqlite_incremental`, `postgres`, on open |
| `resource_ledger` | `<namespace>_resource_pool`, `_resource_booking`, `_resource_outage`, `_resource_event` | `<namespace>_record_version` | the PostgreSQL ledger bootstrap (`postgres_resource_ledger_schema.py`) |
| `resource_intents` | `<namespace>_resource_intent_wait`, `_resource_intent_link`, `_resource_org_position` | `<namespace>_record_version` | `IntentResourceCoordinator` (`composition/resource_intents.py`) |
| `domain_store` | `domain_entity`, `domain_mutation` (`domain/sqlite.py`); `<namespace>_entity`, `_mutation` (`domain/postgres.py`) | `domain_version`; `<namespace>_version` | the domain warehouse, on open |

Opening a store reads every row before it writes one. A row newer than this release
supports is refused (`<Adapter> <component> version is newer than this runtime`), and
so is a component this release does not know (`unknown <Adapter> versioned
component`). `PostgresPersistence` checks every row of its namespace, including the
ledger and intent rows, so an adapter opened by an older release refuses a newer
ledger too. A missing row is stamped with the current version, in the same
transaction as the check. Stores written before #993 were written with these formats:
records from before owner qualification are refused by `records_to_state` when the
store is read, whatever the stamp says, and the tables have not changed since #637.

A future change to one of these tables bumps its entry and adds a migration from the
previous version. A new auxiliary table adds an entry: existing stores get the row on
their next open, without a schema bump.

## What opening a store does

- **`sqlite`**: the constructor runs `ensure_schema` and `stamp_owner_qualified_codec`
  inside one `BEGIN IMMEDIATE` transaction and rolls back on any exception
  (`sqlite.py`). SQLite DDL is transactional, so the `ALTER TABLE` of the 1 → 2 step
  rolls back too. If the process dies mid-migration, SQLite rolls back the hot journal
  the next time the database is opened. **The migration is atomic.**
- **`sqlite_incremental`**: `_bootstrap_schema` creates the tables, runs the
  migration steps and checks and stamps the version rows inside one `BEGIN IMMEDIATE`
  transaction, with rollback on error (`sqlite_incremental_schema.py`). The switch to WAL journal mode comes after that
  commit. **The migration is atomic.**
- **`postgres`**: `bootstrap_schema` takes `pg_advisory_xact_lock(hashtext(namespace))`
  and creates and migrates inside one transaction (`postgres_schema.py`). PostgreSQL
  DDL is transactional. **The migration is atomic.** An already current namespace
  is detected without DDL or locks (`committed_schema_is_current`), which also refuses
  a newer version row and sends a namespace with a missing row to the locked path.
  The resource ledger and intent tables are created, and their rows stamped, by their
  own transactions when their owners first use them.
- **`duckdb`, `ducklake`**: for an existing file or catalog, the constructor first
  reads `sose_record_meta` and `sose_record_version` through a read-only connection
  and refuses a schema other than 1 or 2, a newer codec or an unknown component, so a
  pending `.wal` is neither replayed nor checkpointed (`refuse_unsupported_file` and
  `refuse_unsupported_catalog` in `duckdb_schema.py`). It checks again on its
  read-write connection before any DDL, and closes that connection on refusal. Only
  then does it run `CREATE TABLE IF NOT EXISTS` for `sose_record_meta` and
  `sose_record` as separate autocommit statements and stamp a new store. Last, one
  transaction creates `sose_record_version` and stamps a missing codec row and schema 2:
  this is the 1 → 2 migration (`duckdb_versions.py`, #993); it writes no row when the
  codec row is there. A refused file keeps its tables and its bytes (#994; until then
  the refusal came after the table creation, and a refused file that lacked
  `sose_record` gained an empty one). `ducklake` also runs `INSTALL ducklake` on every
  open.
- **`jsonl`**: the constructor replays the whole journal before any write and refuses
  a line with a `schema_version` other than 1 or 2, or a schema 2 line whose
  `codec_version` is not 2. A torn last line is ignored. The next commit
  truncates it before appending (`_end_torn_tail`).
- **`sose migrate-owners`** (unowned ≤ 0.8 SQLite snapshots, ADR-0009): this is
  offline, and the source is never edited. The tool reads the source under an
  exclusive lock and fails if any writer holds it. It checks the semantic digest in
  memory. Then it writes a byte copy of the source to `<source>.pre-owner-migration`,
  writes a new database at `--output`, and reopens that database to run the runtime
  diagnostics (`owner_migration.py`). See *Recovering* for the state each failure
  leaves.

The release upgrade gate (`scripts/check_release_upgrade.py`, run by `release.yml`)
opens stores written by a released wheel. The previous minor's wheel writes a mid-flight
tutorial job, and this release reopens the store and finishes the job. It runs for two
adapters:

- **`sqlite`** (`--adapter sqlite`, the default): a database file. An unowned ≤ 0.8
  file goes through `sose migrate-owners` first.
- **`postgres`** (`--adapter postgres`, #995): a fresh namespace, `upgrade_<hex>`, on
  the server named by `SOSE_UPGRADE_POSTGRES_DSN`. In `release.yml` this is a
  `postgres:19` service container. The namespace's tables are dropped when the check
  ends, whether it passes or fails. There is no owner migration for PostgreSQL: the
  record adapters refuse unowned records.

There is no downgrade. After a migration, the previous release refuses the store as
newer than it supports. The only way back is a backup taken before the first open
with the new release.

## Codec class paths

The codec restores a dataclass or enum by importing its stored `module:Name`
(`codec._resolve`). So moving or renaming a persisted class is a persistence change,
not only an API change ([v0.8.0](../releases/v0.8.0.md)), and ADR-0011 point 5
excludes these identifiers from deprecation. When a persisted class moves, its
`__module__` stays pinned to the old module, and the old module keeps re-exporting the
class. The pin is either a `for _moved in (...): _moved.__module__ = "<old>"` loop after
a split or the `@persisted_module("<old>")` decorator. These paths are kept
permanently. Two examples are `sose.organizational.od2_actor:OrganizationalActor` and
`sose.organizational.od4_intake:ManagementWork`, which outlived their modules
([v0.11.0](../releases/v0.11.0.md)).
`tests/unit/sose/persistence/test_codec_class_path_pins.py` finds every pin in
`src/sose`. It checks that each class still encodes under its old path and that the
old path resolves to it, and it fails if a pin recorded in the test is dropped. It
cannot detect a persisted class that is moved *without* a pin. That would need an
inventory of every persisted class path.

## Backup and restore

Take a backup before the first open with a new SOSE release. Opening a store migrates
it. So does any CLI command that opens the store, such as `sose doctor`, `sose inspect`
or `sose storage`, because they open it through the adapter registry
(`registry.create`).
For every adapter, the simplest consistent backup is a copy made after every SOSE
process using the store has stopped.

| Adapter | What to copy | Consistent copy while running | Restore |
|---|---|---|---|
| `sqlite` | the database file. The adapter keeps SQLite's default rollback journal: a `<file>-journal` left by a crash belongs with the file | SQLite's online backup (`sqlite3 <file> ".backup <copy>"`, `Connection.backup`) or `VACUUM INTO` | with every handle closed, replace the file and remove any stale `-journal` |
| `sqlite_incremental` | the database file **and** `<file>-wal` and `<file>-shm`: the adapter requires WAL mode, and committed transactions can be only in the `-wal` file until a checkpoint | SQLite's online backup or `VACUUM INTO` | with every handle closed, replace the file and delete the old `-wal` and `-shm`. One file holds every namespace. No tool restores a single namespace |
| `postgres` | every table named `<namespace>_…`: `_record_meta`, `_record`, `_record_version` and the tables in *Version tables*, in the schema the connection's `search_path` resolves (the adapter uses unqualified names) | `pg_dump` (one snapshot for the whole dump) with one `--table` per table. A wildcard such as `--table='sose_*'` also matches namespaces that start with the same prefix, such as `sose_eu`. Identifiers are quoted, so mixed-case namespaces need quoting in the pattern | stop every worker. Drop the namespace's tables, or use an empty database. Restore with `psql` or `pg_restore`. Writer epochs and scopes come back with the backup's values |
| `duckdb` | the database file and `<file>.wal` | none in the adapter: it holds one connection. Stop the process | replace both files with the process stopped |
| `ducklake` | the catalog file **and** the whole `data_path` directory, taken together | none in the adapter. Stop the process | replace both together. A catalog from one moment with data files from another is not a valid store |
| `jsonl` | the journal file | a plain copy: the file is append-only with one `fsync` per transaction, and replay ignores a torn last line. A copy taken during an append holds every transaction that was complete | replace the file with the writer stopped |
| `clickhouse` | — | — | SOSE cannot be restored from ClickHouse. The adapter writes snapshots and never reads them back (`restart_reconstructible` is False). Its backup is ClickHouse's own concern |
| `memory` | — | — | nothing outlives the process |

## Detecting a failed or refused open

Every check below runs in the constructor, before durable state is used. A refused
open changes nothing: `test_persistence_adapter_conformance.py::test_a_future_schema_is_refused_without_mutation`
stamps a future schema version on a real store of every durable adapter and checks
that the refusal leaves its tables, row counts and file bytes (for `postgres`, the
version row) unchanged.

| Message (exception) | Adapter | Meaning |
|---|---|---|
| `SQLitePersistence database schema is newer than this runtime` / `codec is newer` (`RuntimeError`) | `sqlite` | a newer release wrote the file |
| `no SQLitePersistence migration path from schema N` (`RuntimeError`) | `sqlite` | an unknown old schema |
| `LegacyUnownedSnapshotError` | `sqlite` | an unowned ≤ 0.8 snapshot. Run `sose migrate-owners` |
| `unsupported <Adapter> schema version: N` (`RuntimeError`) | `sqlite_incremental`, `postgres`, `duckdb`, `ducklake`, `jsonl` | a version newer than the current one, or unknown |
| `<Adapter> <component> version is newer than this runtime` / `unknown <Adapter> versioned component` (`RuntimeError`) | record adapters, domain warehouses | a newer release wrote the codec or an auxiliary table |
| `unsupported JSONLJournalPersistence codec version: N` (`RuntimeError`) | `jsonl` | a schema 2 line with another codec |
| `unsupported legacy unowned runtime records` / `unknown durable record collections` (`ValueError`) | record-oriented adapters | records from an unowned release, or from a newer one |
| `unknown SOSE persistence tag`, `ModuleNotFoundError`, `AttributeError`, or `TypeError` from a dataclass constructor | all | a record that this release's codec cannot decode |
| `corrupt JSONL journal at line N` (`RuntimeError`) | `jsonl` | a malformed line that is not the last |
| `database is locked` (`sqlite3.OperationalError`) | SQLite adapters | another writer held the lock for the whole 30 s timeout |

To read a version without SOSE migrating anything, query the table directly:
`SELECT schema_version, codec_version FROM sose_state` (`sqlite`), or
`SELECT schema_version FROM <namespace>_record_meta` (`sqlite_incremental`, `postgres`)
or `sose_record_meta` (`duckdb`, `ducklake`), and `SELECT component, version FROM
<namespace>_record_version` or `sose_record_version`. `SQLitePersistence.schema_info()` reports
both versions of an open handle. Once a store is open,
`sose.api.collect_runtime_diagnostics(persistence, owner_id=...)` (and
`Engine.diagnostics()`) report runtime consistency issues with stable codes. `sose doctor`
reports job-level issues.

## Recovering

- **A migration raised** (`sqlite`, `sqlite_incremental`, `postgres`): the transaction
  rolled back and the store is as it was. Fix the cause (a lock, disk space,
  permissions) and open it again, or keep running the previous release.
- **The store is newer than this release**: run the release that wrote it or a later
  one. Do not edit the version column: the payloads may use a format this release
  cannot read.
- **An unowned ≤ 0.8 SQLite snapshot**: `sose migrate-owners --sqlite <file> --output
  <new file> --owner <owner>`. The source is never modified. What a failure leaves
  depends on where it happens:
  - argument checks, the exclusive read, or the semantic digest check: nothing is
    written, neither the copy nor the output;
  - writing the output (`_write_target`), or reopening it for verification
    (`_verify_target`), for example on a full disk: the `.pre-owner-migration` copy and
    a partial output both stay;
  - failed runtime diagnostics: the output is deleted, and the `.pre-owner-migration`
    copy stays.

  Before you retry, delete any partial output: the tool refuses to overwrite an
  existing output. The `.pre-owner-migration` copy is overwritten on the next run.
  Unowned records in a record-oriented adapter have no migration tool. They can
  only be refused.
- **A record does not decode**: usually a persisted class moved without keeping its
  path (see *Codec class paths*), or the data comes from a newer release. Run the
  release that wrote it. Records are not rewritten in place.
- **A migration succeeded but the new release misbehaves**: there is no downgrade.
  Restore the backup taken before the upgrade, then run the previous release.
