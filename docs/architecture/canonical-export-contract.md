# Canonical export contract (v1)

- **Status:** Proposed, with [ADR-0013](decisions/adr-0013-canonical-export-contract.md)
- **Date:** 2026-12-05
- **Issue:** #750 (first child of #749, phase 1 of #704)
- **Related:** ADR-0005 (canonical experiment data product), ADR-0011 (deprecation
  policy), ADR-0012 and TRD-0007 (workload mode),
  [analytical-sinks.md](analytical-sinks.md),
  [metric-catalog-derivation.md](metric-catalog-derivation.md)
- **Fixtures:** [`examples/canonical-export/`](examples/canonical-export/)

This document defines the versioned contract for exporting SOSE's canonical data
product as datasets. The producers (#751 entities and state timestamps, #752
resources and jobs) and the dataset manifest for downstream catalogs (#753) build on
it. This change adds no producer code and changes no existing sink.

Each field below is marked **existing** (the code has it today, with the source named)
or **new** (this contract introduces it). Undecided points are listed in
[Open questions](#open-questions).

## 1. What exists today

The only export path is the analytical event outbox.

| Code | What it does |
|---|---|
| `SinkOutbox.prepare()` (`src/sose/sinks/outbox.py`) | Takes every event after the sink checkpoint from `persistence.events()` and builds one `AnalyticalBatch`. |
| `AnalyticalBatch` (`src/sose/sinks/model.py`) | `batch_id`, `job_id`, `domain_name`, `config_revision`, `logical_tick` (the job's `next_tick`), `logical_time`, `from_event_offset`, `to_event_offset`, `events`. |
| `batch_id` | `deterministic_id("analytical-batch", job_id, sink_name, from_offset, to_offset, last_event_id)`. |
| `SinkDelivery` | Durable delivery record, `delivery_id = deterministic_id("sink-delivery", sink_name, batch_id)`. Deleted on ack. |
| `SinkCheckpoint` | One event-log offset per `job_id + sink_name`. Advances only after a successful publish. |
| `JSONLAnalyticalSink` | Appends one canonical JSON line per batch; skips a `batch_id` it already holds. |
| Databricks and Snowflake sinks | `sose_events` (merged by `event_id`) and `sose_batches` (merged by `batch_id`, written last). |

`existing-analytical-batch.json` is a record exactly as `JSONLAnalyticalSink` writes
it today. A test rebuilds the batch and checks that the sink writes the same record.

What the outbox guarantees, and what it does not:

- A retry reuses the durable pending delivery, so a retried batch keeps its
  `batch_id` across process restarts. Sinks skip a `batch_id` they already hold.
  Retry does not duplicate.
- `batch_id` includes the sink name, and the batch boundaries depend on when the
  outbox flushed. Two runs with the same inputs can therefore cut different batches.
  `batch_id` is a delivery identity, not a content identity. The content identity of
  an event is its `event_id`.
- Offsets are positions in `persistence.events()`, which is the whole store's event
  log and is not filtered by owner. In a store shared by several jobs, a batch for
  job A can contain events of job B, and the offsets depend on how the jobs
  interleaved.
- The JSONL and warehouse sinks drop `DomainEvent.owner_id`.
- `payload` is a string in SOSE codec format (`{"__sose_type__": "dict", ...}`).
  A consumer must reimplement the codec to read it.
- The record has no schema version.
- Events are not datasets. Entity attributes, state timestamps, reservation
  intervals and job runs are not materialized anywhere (#749).

This contract does not change the event stream. It names it the **v0 event stream**
and lists its gaps as follow-ups in [section 11](#11-the-v0-event-stream).

## 2. Terms

- **Run:** the history of one simulation job, identified by its owner. Today the
  owner of a `SimulationJob` is its `job_id` (see `OrganizationJobAttestation`).
  Every event the job writes carries it as `owner_id`, and the job's event IDs are
  derived from it.
- **Cut:** a committed tick boundary of the run, named by the job's `next_tick`.
  A cut contains everything the job committed in ticks `< next_tick`.
- **Export:** the set of datasets for one run at one cut, described by one manifest.
- **Dataset:** one logical table of a run, for example the entities of one entity
  type. Its identity is stable across cuts.
- **Batch:** the content of one dataset at one cut. It is the unit of publication and
  retry.
- **Row:** one record in a batch, identified by the dataset's `row_key`.

## 3. Envelope (manifest)

Each export has one `manifest.json`. All fields are **new** unless a source is named.

| Field | Meaning | Source |
|---|---|---|
| `contract` | Always `"sose.canonical_export"`. | new |
| `contract_version` | `"MAJOR.MINOR"` of this envelope. v1 is `"1.0"`. | new |
| `export_id` | Identity of this export (section 4). | new |
| `run.run_id` | Identity of the run (section 4). | new |
| `run.job_id` | Job identity. | existing: `SimulationJobState.job_id` |
| `run.owner_id` | Owner that wrote the run's events. Equal to `job_id` today. | existing: `DomainEvent.owner_id` |
| `run.domain_name` | Domain that owns the semantics. | existing: `SimulationJobState.domain_name` |
| `run.config_revision` | Configuration revision at the cut. | existing: `SimulationJobState.config_revision` |
| `run.config_sha256` | SHA-256 of the UTF-8 bytes of `config_json` at the cut. | new hash of existing `SimulationJobState.config_json` |
| `run.workload_sha256` | SHA-256 of `workload_json`, or `null` for a canonical-mode job. | new hash of existing `SimulationJobState.workload_json` |
| `run.organization` | `null`, or the job's attestation: `organization_id`, `component_id`, `definition_fingerprint`, `config_epoch`. | existing: `OrganizationJobAttestation` |
| `cut.next_tick` | The cut. | existing: `SimulationJobState.next_tick` |
| `cut.logical_time` | Logical clock at the cut. | existing: `SimulationJobState.logical_time` |
| `cut.source_event_offsets` | `{"from", "to"}` range of the authoritative event log that the export read. Provenance only. | existing concept: sink offsets |
| `producer` | `name` and `version` of the SOSE release that wrote the export. Operational. | new |
| `datasets[]` | One entry per dataset, below. | new |

Each `datasets[]` entry:

| Field | Meaning |
|---|---|
| `dataset_id` | Stable identity of the dataset (section 4). |
| `batch_id` | Identity of this dataset at this cut (section 4). |
| `name` | `<kind>.<entity_type>` for entity-scoped kinds, `<kind>` for run-scoped kinds. |
| `kind` | Dataset kind (section 6). |
| `entity_type` | Domain entity type, or `null` for run-scoped kinds. |
| `schema_version` | `"MAJOR.MINOR"` of this dataset's schema. |
| `row_key` | Ordered list of identity columns. Unique per batch. |
| `columns[]` | `name`, `type`, `nullable`, `role`, `source`, and `derivation` where required (section 5). |
| `row_count` | Number of rows in the file. |
| `content_sha256` | SHA-256 of the file bytes. |
| `path` | File path relative to the manifest, `<name>.jsonl`. |

The manifest has no wall-clock field (no `exported_at`). Two exports of equal runs
at the same cut have equal dataset files and equal hashes. Only `producer.version`
may differ, and it is operational.

## 4. Identity

All identities use `deterministic_id` (`src/sose/core/identity.py`): a UUIDv5 over
type-tagged, length-prefixed parts.

| Identity | Recipe |
|---|---|
| `run_id` | `deterministic_id("sose.export.run", job_id, domain_name)` |
| `export_id` | `deterministic_id("sose.export", run_id, contract_major, next_tick)` |
| `dataset_id` | `deterministic_id("sose.export.dataset", run_id, dataset_name, schema_major)` |
| `batch_id` | `deterministic_id("sose.export.batch", dataset_id, next_tick)` |
| row | the values of the dataset's `row_key` columns |

Majors are integers. Rules:

1. Identity parts are logical: job, domain, dataset name, schema major, tick. They
   never include event-log offsets, flush timing, attempt counts, sink names, file
   paths, hostnames, process IDs or wall-clock time.
2. Event-log offsets are provenance, not identity. They depend on the shared store's
   interleaving (section 1).
3. `dataset_id` does not change between cuts, so a catalog registers a dataset once.
   It changes on a schema major, so a breaking change is a new dataset.
4. Row keys use SOSE's existing deterministic IDs: `Entity.id`, `DomainEvent.event_id`,
   `ResourceReservation.reservation_id`, `CompletedJobTrigger.trigger_id`.
5. The recipe kinds above are never renamed (ADR-0011, item 5). Changing a recipe is a
   contract major.

## 5. Column roles

Every column declares exactly one role.

| Role | Meaning | Example |
|---|---|---|
| `identity` | Part of a key, or the run reference. | `run_id`, `entity_id`, `entry_ordinal` |
| `authoritative` | A value SOSE persisted as committed state or a committed record. Copied without change. | `Entity.state`, an entity attribute such as `arrived_at`, `CompletedJobTrigger.start_tick` |
| `derived` | Computed from authoritative records by a declared, deterministic rule. | `entered_at`: `occurred_at` of the transition event into a state |
| `projected` | An interval or measure that SOSE did not record as such. It is assembled from several records and may rest on an intent rather than an effect. | a reservation interval whose end is a release intent |
| `operational` | Metadata about the export itself. Never a business fact. | `batch_id` |

Rules:

- `derived` and `projected` columns must have a `derivation` text. An identity column
  computed by a rule (such as `entry_ordinal`) also states it.
- `source` names where the value comes from: `entity.state`, `entity.attributes`,
  `event.occurred_at`, `job.completed_batch_triggers`, `export.batch`, and so on.
- A timestamp is not automatically `derived`. A case's `arrived_at` is stored on the
  entity when the case is created (TRD-0007), so it is `authoritative`. A state entry
  time read from the event log is `derived`.
- An authoritative attribute and a projection of it are two columns, never one.
- Every row carries `run_id` (identity) and `batch_id` (operational). No other
  operational columns are allowed in rows.
- Entity datasets reserve the column names `run_id`, `batch_id`, `entity_id`,
  `entity_type`, `state`, `version`, `attribute_revision`, `created_at` and
  `updated_at`. Each other exported entity attribute is one column with the
  attribute's name. A producer fails on a collision; it never renames silently.

## 6. Dataset kinds in v1

v1 fixes the envelope, identities, roles and format. The column lists of each kind
belong to the producing issue. The fixtures show one example of each kind the
producers will add.

| Kind | Scope | Row key | Producer | Fixture |
|---|---|---|---|---|
| `entity` | one entity type | `run_id, entity_id` | #751 | `entity.tutorial_workload_job.jsonl` |
| `state_entry` | one entity type | `run_id, entity_id, state, entry_ordinal` | #751 | `state_entry.tutorial_workload_job.jsonl` |
| `resource_interval` | one resource | `run_id, reservation_id` | #752 | none yet |
| `job_trigger` | run | `run_id, trigger_id` | #752 | `job_trigger.jsonl` |

Notes:

- `entity` is a snapshot of the committed entities of the run at the cut.
  Entities have no `owner_id` field. The producer selects the run's entities by
  owner-qualified evidence (for example the `owner_id` of their events), never by
  "every entity in the store".
- `state_entry` has one row per `entity.state_transition` event into a state.
  `entry_ordinal` keeps re-entries (a reopened incident enters `in_progress` twice).
  The initial state has no transition event, so it has no row.
- `resource_interval` bounds are `projected`. A release intent
  (`ResourceReleaseIntent.requested_at`) is not an effective release unless an
  authoritative record says so. Overlapping reservations are separate rows and are
  never summed in the export.
- `job_trigger` copies `SimulationJobState.completed_batch_triggers`. These are
  authoritative job records, not domain facts.
- A domain may add an extension column to an `entity` dataset only as an entity
  attribute. It may not change the meaning of a canonical column (ADR-0005).

## 7. Layout and format

**Proposal, to be confirmed with the consumer** (see open questions).

```text
<sink root>/sose_export/v1/run_id=<run_id>/next_tick=<next_tick>/
    manifest.json
    entity.<entity_type>.jsonl
    state_entry.<entity_type>.jsonl
    job_trigger.jsonl
```

- Dataset files are JSON Lines in UTF-8: one object per row, keys sorted, separators
  `,` and `:`, no ASCII escaping, `\n` after every row. This is the encoding
  `JSONLAnalyticalSink` already uses.
- Rows are sorted by `row_key`.
- `manifest.json` is written last and acts as the commit marker. A reader ignores a
  partition with no manifest.
- The `run_id=` and `next_tick=` directories are Hive-style partitions. DuckDB and
  Spark read them directly; any JSON reader can read a single file.
- Paths in the manifest are relative. The layout uses no absolute path, credential,
  or external catalog. A downstream catalog (#753) registers datasets from the
  manifests; SOSE does not write to it.

Value encoding:

| Type | JSON encoding |
|---|---|
| `string` | string |
| `integer` | integer |
| `number` | number; `NaN` and infinities are not allowed |
| `boolean` | `true` / `false` |
| `timestamp` | `datetime.isoformat()` of a timezone-aware logical time, offset kept (`2026-01-05T00:12:31.402117+00:00`) |
| `json` | a JSON object or array, never a codec string |

Every timestamp is SOSE logical time. None comes from the wall clock.

## 8. Idempotency and retry

1. A batch is published idempotently by `batch_id`. If the target already holds the
   `batch_id` with the same `content_sha256`, publishing is a no-op.
2. If the target holds the `batch_id` with a different hash, the publish fails. That
   means two different contents claim one logical cut, which is a determinism bug. It
   is never resolved by overwriting or by appending a second copy.
3. A batch is a full snapshot of its dataset at the cut, not a delta. A consumer
   replaces the partition of `(dataset_id, next_tick)`, or keeps one partition per
   cut. Reloading a cut never adds rows.
4. Identities do not depend on attempts, so a restart that re-exports the same cut
   produces the same `export_id`, `batch_id`s and files.
5. Export runs after the tick is committed. A failed export never rolls back the tick.
   Durable retry should reuse the outbox pattern (a pending record keyed by
   `export_id`, acknowledged after publish). That is an implementation choice for the
   producers, not part of this contract.

## 9. Schema evolution

Versions are `"MAJOR.MINOR"`, on the envelope (`contract_version`) and on each
dataset (`schema_version`).

A **minor** version may only:

- add a dataset;
- add a nullable column to a dataset.

Anything else is a **major** version: removing or renaming a dataset or column,
changing a column's `type`, `role`, `nullable`, `source` or meaning, changing a
`row_key`, or changing an identity recipe.

The verifiable rule: for every dataset of the previous version, the new schema has a
dataset with the same name and major, the same `row_key`, and every old column with
an identical declaration. Every added column is nullable.
`minor_compatible()` in `tests/unit/sose/sinks/test_canonical_export_contract.py`
states this rule as code. The follow-up typed models (#750 PR 2) move it next to the
models and check it against the frozen `v1/` fixtures.

Deprecation (ADR-0011):

- A column or dataset to be removed is first marked in the manifest with
  `"deprecated": {"since": "<sose release>", "removed_in": "<sose release>",
  "instead": "<replacement>"}`. That is a minor change.
- Removal happens no earlier than the next SOSE minor release after `since`, and it
  is a contract major. Fixtures of every published major stay in the repository.
- Identity recipe kinds are never renamed (ADR-0011, item 5).

## 10. Guardrails

- The export is not authoritative. Operational persistence stays the source of truth
  (ADR-0005). Nothing reads exported datasets back into a simulation.
- Events are not reinterpreted as final metrics. Every computed column states its
  derivation; metric formulas stay in the downstream catalog.
- Owner and run provenance are never dropped: every row has `run_id`, and the
  manifest has `job_id`, `owner_id`, `domain_name` and the config hashes.
- Logical facts are ordered by tick and logical time, then by a deterministic key.
  Never by wall-clock time, export time or file order.
- Retry never duplicates a dataset or batch (section 8).
- The SOSE runtime takes no dependency on an external catalog, database or
  credential to produce an export.

## 11. The v0 event stream

The existing outbox and its sinks stay as they are. Each gap from section 1 is a
separate follow-up:

1. Add `owner_id` to the JSONL record and the warehouse `sose_events` table
   (additive). Today the sinks drop owner provenance.
2. Add a `schema_version` to the record and table.
3. Export `payload` as plain JSON rather than a codec string.
4. Document that consumers key events by `event_id` and filter by owner; `batch_id`
   and offsets are delivery details.

## 12. Workload cursor (TRD-0007)

`sose.workload_cursor` is not exported. It is simulator bookkeeping (README kernel
invariant 9): it takes no transition while the job runs and emits no event, so it is absent
from the event stream. Entity datasets exclude every entity type whose name starts
with `sose.`, a prefix reserved for runtime-internal types.

What a consumer needs from workload mode is already elsewhere: the arrival is the
case's first `entity.state_transition`; `arrived_at` and `workload_index` are
authoritative case attributes; and `run.workload_sha256` identifies the spec.

## Open questions

These are left for the maintainer and the consumer (`meta_metrics`) to decide before
ADR-0013 is accepted.

1. **Serialization.** JSON Lines is proposed because the reference sink already uses
   it and it needs no extra dependency. Parquet would give typed columns and smaller
   files but needs `pyarrow` (an optional extra). Which does the consumer want, or
   both?
2. **Layout.** Is the Hive-style `run_id=/next_tick=` layout what the consumer's
   loader expects?
3. **Run scope.** `run_id` uses `job_id` and `domain_name`. Two stores with the same
   job ID and domain get the same `run_id`; the config hash makes a conflict visible
   but does not prevent it. Should the persistence namespace join the run identity?
4. **Cut cadence.** Export at every completed trigger, at job end, or on demand?
5. **Snapshot cost.** Full snapshots per cut are simple and idempotent, but they grow
   with the number of entities. Is a delta mode needed for large workload runs?
6. **Attribute typing.** Entity attributes are untyped (`dict[str, Any]`). Who
   declares their column types: the domain definition, or inference with a failure
   on mixed types? (#751)
7. **Event dataset.** Should v1 also define an owner-filtered `event` dataset, or does
   the v0 event stream stay the only event channel?
8. **Process.** The documentation policy asks for a TRD for a new compatibility
   contract. Is this document enough as the technical specification for #749, or
   should it become a TRD?

## Fixtures

`examples/canonical-export/v1/` holds one example export: a `tutorial_job` workload
run with two cases at cut `next_tick = 3`. The values are hand-written, not produced
by a run. The export-level identities and content hashes are real, and
`tests/unit/sose/sinks/test_canonical_export_contract.py` recomputes them.

`examples/canonical-export/existing-analytical-batch.json` is the v0 event stream
record, generated by the current `JSONLAnalyticalSink`.
