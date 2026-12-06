# TRD-0008 — Canonical export: contract models and producers

- **Status:** Accepted
- **Owner:** SOSE maintainers
- **Created:** 2026-12-05
- **Last updated:** 2026-12-06
- **Satisfies PRD(s):** none (tracking issue #749)
- **Related ADRs:** [ADR-0013](../../architecture/decisions/adr-0013-canonical-export-contract.md), [ADR-0005](../../architecture/decisions/adr-0005-canonical-experiment-data-product.md), [ADR-0011](../../architecture/decisions/adr-0011-deprecation-policy.md)
- **Normative contract:** [canonical-export-contract.md](../../architecture/canonical-export-contract.md)
- **Implementation PRs:** #806 (contract and fixtures), #750 PR 2 (typed models),
  #751 (`entity` and `state_entry` producer)

This TRD is the technical specification for the export bridge (#749). The contract
document is normative for the envelope, identities, roles, layout, idempotency and
evolution; this TRD does not restate those rules. It says where they live in code,
what the producers must do, and how conformance is verified.

## 1. Technical context

- The only export path today is the analytical event outbox (`src/sose/sinks/`),
  the **v0 event stream**. It is unchanged by #749.
- `deterministic_id` (`src/sose/core/identity.py`) gives the logical identities.
- Operational persistence stays authoritative (ADR-0005). An export is never read
  back into a simulation.

## 2. Requirements mapping

| Requirement (from the contract) | Design response | Verification |
|---|---|---|
| Envelope and identities (sections 3, 4) | `sose.export.Manifest`, `Run`, `Cut`, `DatasetEntry`; `sose.export.identity` recipes | `parse_manifest` recomputes every identity; mutation tests |
| Column roles (section 5) | `Column` refuses unknown roles/types, a missing source, and a derivation on the wrong role | unit matrix |
| Dataset kinds (section 6) | `DatasetSchema` checks kind, scope, name, `run_id`/`batch_id` roles and `row_key` | unit matrix |
| Layout and encoding (section 7) | `encode_row` / `encode_rows`: sorted keys, compact, UTF-8, no NaN | `validate_dataset_file` re-encodes and compares bytes |
| Idempotency (section 8) | identities exclude attempts, offsets and paths | producers' restart test (#751, #752) |
| Evolution (section 9) | `sose.export.minor_compatible` | allowed and breaking-change matrix |
| Decisions 1–8 | see section 3 | see section 6 |

## 3. Design

### 3.1 Package

`src/sose/export/` holds only pure models and checks. It reads no persistence and
writes no file:

- `identity.py`: `store_namespace(persistence)`, `run_id`, `export_id`,
  `dataset_id`, `batch_id`.
- `schema.py`: `Column`, `DatasetSchema`, `minor_compatible`, `ExportContractError`.
- `manifest.py`: `Run`, `Cut`, `DatasetEntry`, `Manifest`, `parse_manifest`,
  `validate_dataset_file`, `encode_row(s)`; `Manifest.to_dict()` / `to_json()`
  write `manifest.json` (two-space indent, UTF-8, final newline).
- `attributes.py`: `AttributeColumn`, a domain's declared column type of one entity
  attribute (decision 6), and `RESERVED_ENTITY_COLUMNS`.

Every model validates on construction, so a producer cannot build a manifest that
breaks the contract.

### 3.2 Producers (#751, #752)

A producer:

1. reads one job's committed state at its current cut (decision 4: on demand, or at
   job end when configured), selecting the run's records by owner, never "everything
   in the store";
2. builds full snapshot rows (decision 5) sorted by `row_key`;
3. types entity attribute columns from the domain's declaration, otherwise by
   inference, and fails on mixed types (decision 6);
4. builds a `Manifest` with `run.store_namespace` from `store_namespace(persistence)`
   (decision 3);
5. writes the dataset files, then `manifest.json` last, under
   `sose_export/v1/run_id=<run_id>/next_tick=<next_tick>/` (decisions 1, 2).

Producers add no `event` dataset (decision 7).

### 3.3 The `entity` and `state_entry` producer (#751)

`src/sose/sinks/canonical_export/` implements section 3.2 for both kinds:

- `export_job(job, root, *, namespace=None)` exports a `SimulationJob`;
  `export_run(persistence, entities, *, job_id, root, ...)` is the same over any
  store. The CLI runs it as `sose export --config sose.toml --output DIR
  [--store-namespace NS]`. Export is on demand only; there is no job-end hook yet.
- `run.py` refuses a job that is not resting between triggers (`phase != "idle"`, or
  an active trigger or batch), since `next_tick` then names no committed cut. The
  run's evidence is the `entity.state_transition` events whose `owner_id` is the
  job's; `sose.`-prefixed entity types are skipped. An entity is exported when such
  an event names it, read through the job's domain persistence (so a domain
  warehouse is honoured). An entity that the run never transitioned (a seeded
  reference entity still in its initial state) has no owner evidence and is not
  exported. An entity that another owner also transitioned is refused: it cannot be
  attributed to one run. `cut.source_event_offsets` is the log range holding the
  owner's transitions, `{0, 0}` when there are none.
- `entity_datasets.py`: `entity.<type>` has `run_id`, `entity_id`, `state`,
  `version`, `created_at`, `updated_at`, the attribute columns and `batch_id`.
  Attribute columns come first from `DomainDefinition.export_attributes` in
  declaration order, then inferred ones sorted by name; an inferred column is
  nullable when an entity lacks the attribute or holds `null`. Values are copied,
  never coerced: a mismatch, mixed types, an all-null undeclared attribute or a
  collision with a reserved name fails the export. `state_entry.<type>` has one row
  per owner transition, `entry_ordinal` counted per entity and target state in
  (tick, event log) order, with the column set of the v1 fixture.
- `producer.py`: `DATASET_BUILDERS` is the list of dataset builders. A builder
  takes an `ExportSource` (store, job state, the run's records, declared columns)
  and returns `BuiltDataset`s (schema and rows without `run_id`/`batch_id`). The
  producer adds those two values, sorts by `row_key`, checks every file with
  `validate_dataset_file` and builds the `Manifest`. #752 appends its builders here.
- `writer.py`: files are written under a temporary name and renamed; datasets
  first, `manifest.json` last. If the partition has a manifest, an export with the
  same batches is a no-op (`written=False`) and anything else raises
  `ExportConflictError`; an existing dataset file with other bytes also raises.

## 4. Data model and ownership

No persisted record changes. The export is derived, non-authoritative output.
`sose.`-prefixed entity types are never exported.

## 5. Determinism

Two exports of equal runs at the same cut produce equal files and hashes. Only
`producer.version` may differ. No identity or row uses wall-clock time.

## 6. Testing and conformance

- `tests/unit/sose/export/test_export_contract_models.py`: the models refuse every
  contract violation and accept the v1 fixtures.
- `tests/unit/sose/sinks/test_canonical_export_contract.py`: the fixtures recompute
  from `deterministic_id` independently of the models, and the v0 record is what
  `JSONLAnalyticalSink` writes.
- #751 and #752 each add a restart test: re-exporting the same cut is byte-identical.
- #751: `tests/unit/sose/sinks/test_canonical_export_producer.py` (selection,
  typing, ordinals, refusals), `test_canonical_export_writer.py` (layout and
  idempotency) and `test_canonical_export_jobs.py` (workload runs of `tutorial_job`,
  `itsm` and `mro`, a canonical job, restart on SQLite, two jobs in one store, a
  domain warehouse, the CLI); `tests/unit/sose/export/test_export_attribute_columns.py`.

## 7. Rollout

Additive. The v0 event stream, its sinks and their records are unchanged.

## 8. Open questions

None at acceptance. Parquet, an `event` dataset and a delta mode are possible later
changes, each governed by the contract's section 9.
