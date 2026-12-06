# Fleet dataset export: schemas, partitioning and manifest (v1)

- **Status:** Implemented for Fleet workload runs (#772). Writes the run's canonical
  export, the telemetry, the corrupted variants and the validation diagnostics, and a
  `fleet_manifest.json` of contract 1.1 that pins every file by its SHA-256.
- **Issue:** #777 (child of #760, under the #758 umbrella)
- **Code:** `src/sose/examples/fleet_management/` (`export.py`: build, atomic publish,
  read and verify; `export_records.py`: what is read from the run; `export_files.py`:
  record files and partitioning; `export_schemas.py`: versioned schemas;
  `anomaly_validation.py`: anomaly marks as validator flags and allowances;
  `dataset.py`: the manifest, contract 1.1)
- **Builds on:** the [dataset contract](dataset.md) (#770), the
  [canonical export contract](../../architecture/canonical-export-contract.md)
  ([ADR-0013](../../architecture/decisions/adr-0013-canonical-export-contract.md)),
  the [telemetry](telemetry.md) (#774), the [validator](validation.md) (#775) and the
  [declared anomalies](anomalies.md) (#776)
- **Tests:** `tests/unit/sose/examples/fleet_management/test_fleet_export_contract.py`
  (schemas, partitioning, manifest 1.1, anomaly flags),
  `tests/integration/sose/examples/fleet_management/test_fleet_export.py` (a two-tenant
  run with every anomaly kind: layout, verification, validation, reproducibility,
  idempotency, interruptions),
  `tests/integration/sose/examples/fleet_management/test_fleet_export_adapters.py`
  (memory, SQLite and PostgreSQL give the same bytes; a larger profile)

The export materializes one Fleet dataset from a committed workload run. It reuses
the canonical export for everything the canonical export already defines and adds
only what it has no kind for. It does not ingest, transform or analyze anything: no
Medallion layer, no metric, no connection to an analytical tool.

## 1. Usage

```python
from sose.examples.fleet_management.export import export_fleet_dataset, shard_job_id

config = {"population": {...}, "anomalies": {"duplication": 0.05, "delay": 0.1}}
job = SimulationJob(job_id=shard_job_id(config), definition=definition, ...)
job.initialize(config, workload={...})
...                                         # run the triggers
result = export_fleet_dataset(job, root)    # FleetExportResult(manifest, path, written)
```

- **The job is shard 0 of its dataset.** The dataset contract fixes the job identity
  (`job_id = fleet_job_id(fleet_dataset_id, 0)`, `dataset.md` section 4), so the run
  is created with `shard_job_id(config)`; any other id is refused.
- **Anomalies are part of the run's configuration.** `FleetDomainConfig.anomalies`
  (kind to rate, as `FleetDatasetConfig.anomalies`) is carried into the dataset
  configuration, so the tenants the run records carry the dataset identity the
  manifest recomputes. The run itself never reads it: anomalies are applied to copies
  at export. The configuration JSON omits the field while it is empty, so the
  configuration of every existing job is byte-identical.
- Options: `policy` (the `TelemetryPolicy` of the exported telemetry, default: every
  sample delivered once), `part_rows` (section 4, default `250000`), `namespace` (for
  a store without one, export contract decision 3) and `require_valid` (section 6).
- `build_fleet_export(job, ...)` builds every byte in memory and writes nothing;
  `write_fleet_export(root, export)` publishes it; `read_fleet_dataset(directory)`
  parses and verifies a published dataset.

## 2. Format

JSON Lines with the canonical row encoding (`sose.export.encode_rows`: sorted keys,
compact separators, UTF-8, no NaN, one row per line, final newline). Parquet is not
used: no Parquet library (`pyarrow`) is a dependency of SOSE, and the canonical export
contract fixes JSON Lines, so one encoding serves every file. A consumer that wants a
columnar copy converts the files; the hashes pin the JSON Lines bytes.

## 3. Layout

```text
<root>/sose_fleet/v1/fleet_dataset_id=<fleet_dataset_id>/
    fleet_manifest.json                                   written last
    sose_export/v1/run_id=<run_id>/next_tick=<next_tick>/  the run's canonical export
        manifest.json
        entity.<type>.jsonl, state_entry.<type>.jsonl, job_trigger.jsonl
    records/<table>/variant=<variant>/part-00000.jsonl     record tables, by tenant
```

`<variant>` is `reference` for the clean data, or the name of a corrupted variant:
one per enabled profile (named by its kind) and `combined` (every profile at once),
as `anomaly_variants.config_variants` produces them.

## 4. Datasets and schemas

### 4.1 Canonical datasets: entities, histories and transactions

The run's canonical export is built by the canonical producer (`build_export`),
unchanged, with two Fleet inputs:

- **Declared attribute columns** (`export_schemas.EXPORT_ATTRIBUTES`, ADR-0013
  decision 6) for the attributes the producer cannot infer from values, so each
  dataset has one schema whatever the run holds:

  | Entity type | Attribute | Type | Nullable |
  |---|---|---|---|
  | `fleet_assignment` | `valid_from` | timestamp | no |
  | `fleet_assignment` | `valid_to`, `transferred_from` | timestamp, string | yes |
  | `fleet_trip` | `departed_at`, `arrived_at` | timestamp | yes |
  | `fleet_trip_request` | `tenant_id`, `vehicle_id`, `trip_id`, `arrived_at` | string, timestamp | yes |
  | `fleet_fuel_transaction`, `fleet_toll_transaction` | `occurred_at` | timestamp | no |
  | `fleet_fuel_transaction`, `fleet_toll_transaction` | `vehicle_id`, `supersedes`, `amount_minor` | string, integer | yes |
  | `fleet_fuel_transaction` | `recorded_at` | timestamp | no |
  | `fleet_fuel_transaction` | `driver_id`, `volume_ml` | string, integer | yes |
  | `fleet_toll_transaction` | `posted_at` | timestamp | no |

  Every other attribute is inferred (export contract, section 5). The definition's
  `export_attributes` declare the same columns, so `export_job` on a Fleet job works too.
- **Records no transition names** (`export_records.entity_builder`). The canonical
  producer selects an entity when a transition of the run's owner names it. Tenants,
  fleets, drivers and maintenance associations (recorded by the job's seed or by a
  reaction) and fuel and toll transactions (immutable, no lifecycle) have none, so the
  Fleet builder adds their `entity.<type>` datasets. It selects them by the dataset's
  own tenants, whose identities recompute from `fleet_dataset_id`: a record of another
  dataset in the same store is never exported.

So the canonical export holds `entity.<type>` and `state_entry.<type>` for vehicles,
assignments, trips, trip requests and MRO work orders (their histories), `entity.<type>`
for tenants, fleets, drivers, maintenance associations and transactions, and
`job_trigger`. Their schemas, roles and versions are the canonical export contract's.

### 4.2 Record tables

Rows that are not entity snapshots: the canonical export v1 has no kind for them, and
adding one would be a minor of the canonical contract that changes every canonical
manifest. A record table reuses the canonical `Column` (type, nullable, role, source,
derivation) and is described in the manifest like a canonical dataset (`name`,
`schema_version`, `row_key`, `columns`). Every table is version `1.0`
(`RECORD_SCHEMA_VERSION`); its `row_key` (the `identity` columns) starts with the
partition key `tenant_id`, and rows are unique and sorted by it.

| Table | Variants | Row key | Other columns |
|---|---|---|---|
| `telemetry_observation` | `reference` | `tenant_id`, `vehicle_id`, `channel`, `ordinal`, `delivery` | `observation_id`, `observed_at`, `ingested_at`, `value`, `trip_id` (derived), `assignment_id` (derived), `counter_epoch`, `flags` |
| `telemetry_observation` | each variant | the reference key and `copy` | the reference columns and `anomalies` |
| `fleet_fuel_transaction` | each variant | `tenant_id`, `id`, `copy` | `entity_type`, `source`, `external_id`, `kind`, `occurred_at`, `currency`, `amount_minor`, `vehicle_id`, `supersedes`, `created_at`, `anomalies`, `recorded_at`, `card_ref`, `station`, `fuel_type`, `volume_ml`, `driver_id` |
| `fleet_toll_transaction` | each variant | `tenant_id`, `id`, `copy` | as fuel, with `posted_at`, `tag_ref`, `toll_point` instead of the fuel fields |
| `anomaly_ledger` | each variant | `tenant_id`, `anomaly_id` | `profile_id`, `kind`, `rule`, `record_type`, `record_key`, `original_record_id`, `status`, `suppressed_by`, `details` |
| `validation_diagnostic` | `reference` and each variant | `tenant_id`, `position` | `rule`, `subject_type`, `subject_id`, `detail`, `verdict`, `flags` |

- **Telemetry** (#774) is the run's telemetry over `[start_at, logical_time)`, generated
  with the run engine's own random source (`telemetry.md`, section 9) and the export's
  `policy`; the row is `TelemetryObservation.as_row()`. It is not persisted, so the
  export is where it is materialized.
- **Variant rows** (#776) have the shape of their reference row (a transaction row is
  `anomaly_records.transaction_row`: identity, attributes and `created_at`) plus the
  marks column `anomalies`. `copy` is `0` for the first variant row with its key, `1`
  for a redelivery (a `duplication` keeps the record's identity and `delivery`).
  Reference transactions are the canonical `entity.fleet_*_transaction` datasets.
- **Ledger** rows are `AnomalyEntry.as_row()`: an absent record has no variant row,
  only its ledger entry.
- **Diagnostics** are `Diagnostic.as_row()` with the partition's `tenant_id` and the
  diagnostic's `position` in its report's deterministic order.

A minor schema version may only add a nullable column; anything else is a new major
(export contract, section 9).

## 5. Partitioning

Record tables are partitioned by tenant. Rows sorted by row key are cut into parts
`part-NNNNN.jsonl`: a part takes whole tenants, in tenant order, until the next tenant
would pass `part_rows` rows; a tenant larger than `part_rows` is split over consecutive
parts. Each part's manifest entry lists its `tenants`, so a reader prunes by tenant.

- **Why tenant:** every Fleet record belongs to exactly one tenant and references only
  its tenant's records (specification, FLEET-R1), and the tenant is the validator's
  partition (#775).
- **Why packed, not one directory per tenant:** at 300 tenants (`reference_300`) one
  file per tenant and table would be thousands of small files per variant; packing
  keeps files large and bounded.
- **Why not by date:** v1 horizons are one to seven days and telemetry is already in
  event order within a vehicle and channel; a date split would multiply files without
  pruning anything a tenant split does not.

The canonical export keeps its own layout (one file per dataset of the run); every
Fleet entity row carries `tenant_id`.

## 6. Manifest (contract 1.1) and validation

`fleet_manifest.json` is the [dataset contract](dataset.md)'s manifest (section 5:
`seed`, `schema_version`, `generator`, `config`, `config_sha256`, `anomalies`,
`producer`, `exports`, `counts`) with the minor `1.1` fields:

| Field | Content |
|---|---|
| `records` | one entry per record table: its schema (`name`, `schema_version`, `row_key`, `columns`), `variant`, `partition_by` (`["tenant_id"]`), `row_count` and `files` (`path`, `tenants`, `row_count`, `content_sha256`) |
| `telemetry` | the exported telemetry `policy`, its `fingerprint` (`telemetry.fingerprint`) and the `window` |
| `anomaly_manifest` | `anomaly_variants.anomaly_manifest(...)`: the seed, the plan (profiles, rates, scopes, parameters), its fingerprint, the reference digest and, per variant, its rows, SHA-256 and applied and suppressed counts; `null` without anomalies |
| `validation` | per partition set (`reference`, and each variant under `variants`): `ok`, `complete`, `partitions`, `verdicts` (counts), `rules` (counts per rule and verdict) and `diagnostics_sha256`; and the `allowances` used |
| `partitioning` | `key` (`tenant_id`) and `part_rows` |

A manifest without these fields stays `1.0`, as the `dataset-v1` fixture is; a `1.1`
manifest has all of them.

**Validation.** The reference data (the store and the telemetry) is validated tenant
by tenant (`validate_partition`) and must have no violation: a violation is a
generator bug, so the export refuses it unless `require_valid=False`, which records the
failing summary instead. Each variant is validated with its transactions in place of
the stored ones (`anomaly_validation.VariantStore`, read only) and its telemetry as
the batch. The #776 marks are mapped to #775 provenance and allowances:

- every mark of a row becomes the flag `anomaly:<kind>` of the row's subject
  (`telemetry` and `observation_id`, or the transaction's type and `id`);
- `anomaly_validation.ANOMALY_RULES` declares the rules each kind may break. Only
  `duplication` breaks one, FLEET-T5: a redelivered observation repeats its sample
  with the same `delivery`. An ambiguous vehicle reference is `unresolved`, never a
  violation; a reassignment names another vehicle of the tenant; a delay only moves
  ingestion later; a revision is a valid successor record. So every intentional
  anomaly is `flagged` or `unresolved`, and any other broken rule stays a
  `violation`.

## 7. Atomicity, idempotency and reproducibility

- **Atomic.** Every file is written into `.fleet_dataset_id=<id>.partial` next to the
  dataset directory, `fleet_manifest.json` last, and the directory is then renamed into
  place. A reader that finds the dataset directory finds a complete dataset; an
  interrupted export leaves only the `.partial` directory (never named as a dataset),
  which the next export removes and rebuilds. The canonical writer's own rule (dataset
  files first, `manifest.json` last) holds inside it. One writer per dataset is
  assumed; durability across a power loss (fsync) is not claimed.
- **Idempotent.** Exporting again finds the dataset directory, checks that its
  `fleet_manifest.json` is byte-identical to the one it would write and verifies every
  file; it writes nothing. Different content for the same `fleet_dataset_id` (another
  `part_rows` or `policy`) is a conflict, never an overwrite.
- **Reproducible.** Every byte follows from the committed run, its configuration and
  the export options: identities are logical, rows are sorted by key, files are cut by
  row count and nothing reads the wall clock. The same configuration and generator
  version give the same bytes on another run, on memory, SQLite and PostgreSQL
  (exported under the same store namespace), except `producer.version`, which names the
  SOSE release.

## 8. Verification

`read_fleet_dataset(directory)` (and `dataset.verify_fleet_dataset(manifest, read)`)
checks:

1. `fleet_manifest.json` exists, parses and recomputes (`config_sha256`,
   `fleet_dataset_id`, `job_id`, `run_id`, export paths);
2. each canonical export manifest matches `manifest_sha256` and each of its files
   (`validate_dataset_file`), and `counts` equals their row counts;
3. each record file exists, matches `content_sha256` and `row_count`, is canonical JSON
   Lines whose rows fit the schema and list exactly the part's `tenants`; the rows of a
   table are unique and sorted by `row_key` across its parts, and add up to the table's
   `row_count`;
4. each variant's tables add up to its `rows` in `anomaly_manifest`, and each
   validation summary's verdict counts equal its `validation_diagnostic` table.

## 9. Not in v1

- Everything is built in memory before it is written (as the canonical producer does):
  the `reference_300` telemetry (21.6 million samples per channel per day) is out of
  reach of one export. A streaming writer and sharding by tenant group are later work.
- One shard per dataset (`dataset.md`, section 1).
- `fleet_dataset_id` covers the dataset configuration, not the workload specification
  or `tick_step` of the run; the canonical export's `config_sha256` and
  `workload_sha256` pin those (reproducibility and replay: [reproducibility.md](reproducibility.md), #778).
- No ingestion, transformation or analytics.
