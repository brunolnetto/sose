# TRD-0008 — Canonical export: contract models and producers

- **Status:** Accepted
- **Owner:** SOSE maintainers
- **Created:** 2026-12-05
- **Last updated:** 2026-12-06 (#753)
- **Satisfies PRD(s):** none (tracking issue #749)
- **Related ADRs:** [ADR-0013](../../architecture/decisions/adr-0013-canonical-export-contract.md), [ADR-0005](../../architecture/decisions/adr-0005-canonical-experiment-data-product.md), [ADR-0011](../../architecture/decisions/adr-0011-deprecation-policy.md)
- **Normative contract:** [canonical-export-contract.md](../../architecture/canonical-export-contract.md)
- **Implementation PRs:** #806 (contract and fixtures), #750 PR 2 (typed models),
  #751 (`entity` and `state_entry` producer), #752 (`resource_interval` and
  `job_trigger` producer), #753 (dataset bindings manifest)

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
  `validate_dataset_file` and builds the `Manifest`. #752 appended its builders
  (section 3.4).
- `writer.py`: files are written under a temporary name and renamed; datasets
  first, `manifest.json` last. If the partition has a manifest, an export with the
  same batches is a no-op (`written=False`) and anything else raises
  `ExportConflictError`; an existing dataset file with other bytes also raises.

### 3.4 The `resource_interval` and `job_trigger` producer (#752)

Two more builders in `DATASET_BUILDERS`. Both read only persisted records; neither
writes or reconstructs anything.

**What the runtime persists.** The durable resource queue
(`sose.core.resources.DurableResourceManager`) keeps current state, not history: a
`ResourceDemand` while a request waits, a `ResourceReservation` from the grant until
the effective release deletes it, and a `ResourceReleaseIntent` between the
release's first commit and that deletion (restart recovery finishes an interrupted
release). An organization-attested job stamps its `job_id` as `owner_id` on all
three; a standalone job stamps nothing (the codec omits `None`, so canonical bytes
are unchanged).

**`resource_interval.<resource>`** (`resource_datasets.py`), one dataset per
resource on which the run has a row, row key `run_id, reservation_id`:

| Column | Role | Value |
|---|---|---|
| `reservation_id` | identity | the reservation's id; for a waiting request, the id its grant will carry (`deterministic_id("resource-reservation", resource, request_id)`, as `commit_grant` computes it), so a row keeps its key from wait to grant |
| `request_id`, `owner_id`, `sequence` | authoritative | copied from the demand or reservation |
| `capacity` | authoritative | `ResourceDefinition.capacity`; the store-wide capacity, shared with every owner |
| `priority`, `requested_at` | authoritative, nullable | from the demand; null once granted, because the reservation does not keep them |
| `acquired_at` | authoritative, nullable | the grant; null while waiting |
| `release_requested_at` | authoritative, nullable | `ResourceReleaseIntent.requested_at`, an intent only |
| `phase` | derived | `waiting` (demand) or `occupying` (reservation, with or without an intent) |
| `interval_start` | projected, nullable | `acquired_at` of an occupying row; null while waiting |
| `interval_end` | projected, nullable | the effective release; always null in v1 (below) |

Semantic rules (issue #752, section 11), each with a test in
`tests/unit/sose/sinks/test_canonical_export_resources.py`:

- **Owner.** A record is the run's only when its `owner_id` is the job's. Records of
  another owner or of none are never exported for this run; adding them to the store
  leaves the run's files byte-identical. Two runs in one store get disjoint rows.
- **Wait is not service.** Wait is `[requested_at, grant)`, occupancy (service on the
  resource) is `[interval_start, interval_end)`. A waiting row has no
  `interval_start`, so a queue is never occupancy.
- **Intent is not release.** A release intent fills `release_requested_at` and
  changes no other cell; the row stays `occupying` with `interval_end` null. An
  intent whose reservation is already gone names a finished release and has no row.
- **No double counting.** The row key is the deterministic reservation id: a
  retried `ensure_requested`, a rebuilt backend and a restarted process write no
  new record, so the export adds no row. A demand and a reservation for one request
  would repeat a key and fail the export. The same cut with a different queue is an
  `ExportConflictError`, never a second copy.
- **Utilization is not exported.** Occupancy rows of all owners of a resource can be
  checked against `capacity` (the test does), but the export computes no ratio.

**`job_trigger`** (`job_datasets.py`), run-scoped, present (possibly empty) at every
cut: one row per `SimulationJobState.completed_batch_triggers` record, columns as
in the v1 fixture, all authoritative. `run_trigger` returns the existing record for
a completed `trigger_id`, so a retry adds no row. The job writes the records under
its own `job_id`, the run's owner.

**Gaps: named by the contract or #752, not persisted today, so not exported.**

1. Effective release time: the reservation is deleted with no record, so
   `interval_end` is null and released reservations have no row. Closed occupancy
   intervals need a durable release record (follow-up).
2. Request time and priority of a granted request: `commit_grant` deletes the demand
   and the reservation does not copy them, so the wait duration of a granted request
   is not derivable.
3. Owner of a standalone job's queue: only attested jobs stamp `owner_id`. Stamping
   every job would change persisted bytes of canonical runs (#702 guard), so it needs
   its own decision.
4. Preemptive resources (`PreemptiveResourceDemand`, `...Reservation`,
   `ResourcePreemptionResult`) carry no owner, so no run can claim them; preemption is
   not exported.
5. The PostgreSQL temporal resource ledger (physical pools) persists booking history
   with owners, stop times and outage recovery, but it is opt-in, organization-scoped
   and admitted separately; it is not read here.
6. Jobs: a trigger's scheduled or wall-clock time, failed or active triggers (only
   `last_error` and the active ids of the job state), and ticks run with `run_tick`
   outside a trigger have no per-trigger record. The job checkpoint itself is the
   manifest's `run` and `cut`.

### 3.5 The dataset bindings manifest (#753)

[dataset-bindings-manifest.md](../../architecture/dataset-bindings-manifest.md) is the
normative description; this section says where it lives.

- `src/sose/export/semantics.py`: `SEMANTICS`, keyed by `(kind, schema major)`, gives
  each canonical column a `semantic_id`, `value_kind`, `meaning` and `fidelity`
  (`exact`, `assumed`, `proxy`, `missing`) with a note when not exact; `GAPS` lists
  the quantities of section 3.4 that have no column. It declares no type, role or
  nullability. `compatible()` refuses a value kind the column type cannot hold, an
  `exact` binding on a `projected` column, and a `missing` binding on a non-nullable
  column.
- `src/sose/export/bindings.py`: `build_bindings` derives the document from a
  `Manifest` (copying each column's declaration) and from the domain's
  `export_attributes`; `AttributeColumn` gains optional `meaning` and `value_kind`,
  which never change export files. `check_bindings` validates every dataset file,
  rebuilds the document and fails at the first differing field, and requires
  `missing` columns to be null in every row.
- `src/sose/sinks/canonical_export/bindings.py`: `write_bindings`,
  `partition_bindings`, `check_published_bindings`. The document is written outside
  the partition, so export bytes are unchanged. CLI: `sose export --bindings FILE`
  and `sose check-bindings --bindings FILE --export PARTITION`.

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
- #752: `tests/unit/sose/sinks/test_canonical_export_resources.py` (the section 3.4
  rules over hand-built and live queues: wait versus occupancy, intent versus release,
  owners, retry, rebuild and interrupted-release recovery) and
  `test_canonical_export_job_runs.py` (two attested jobs in one store: per-owner
  triggers and queues with nothing lost or merged, occupancy within capacity, retry
  and restart on SQLite byte-identical; a standalone job; the `job_trigger` schema
  equals the v1 fixture).

- #753: `tests/unit/sose/export/test_dataset_bindings.py` (the committed example
  rebuilt byte for byte from the v1 fixtures; tampered documents, false
  declarations, compatibility rules, registry invariants) and
  `tests/unit/sose/sinks/test_canonical_export_bindings.py` (workload runs of
  `tutorial_job`, `itsm`, `mro` and attested organization runs fully bound; every
  producer column covered by the registry; exports with a removed, renamed or
  retyped column, a projected role, an unknown schema major, values in a `missing`
  column, or tampered or stale files are refused; the CLI).

## 7. Rollout

Additive. The v0 event stream, its sinks and their records are unchanged.

## 8. Open questions

None at acceptance. Parquet, an `event` dataset and a delta mode are possible later
changes, each governed by the contract's section 9.
