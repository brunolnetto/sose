# Canonical export contract (v1)

- **Status:** Accepted, with [ADR-0013](decisions/adr-0013-canonical-export-contract.md) and
  [TRD-0008](../technical/requirements/trd-0008-canonical-export-contract.md)
- **Date:** 2026-12-05
- **Issue:** #750 (first child of #749, phase 1 of #704)
- **Related:** ADR-0005 (canonical experiment data product), ADR-0011 (deprecation
  policy), ADR-0012 and TRD-0007 (workload mode),
  [analytical-sinks.md](analytical-sinks.md),
  [metric-catalog-derivation.md](metric-catalog-derivation.md)
- **Fixtures:** [`examples/canonical-export/`](examples/canonical-export/)
- **Typed models:** `src/sose/export/` (#750 PR 2)
- **Producers:** `src/sose/sinks/canonical_export/`: `entity` and `state_entry` (#751),
  `resource_interval` and `job_trigger` (#752), `resource_occupancy` (#838, contract
  1.1), `resource_preemption` (#909, contract 1.2), `posting_entry` (#1033, contract
  1.3); implementation facts are in TRD-0008 sections 3.3, 3.4, 3.6, 3.7 and 3.8
- **Catalog bindings:** [dataset-bindings-manifest.md](dataset-bindings-manifest.md)
  (#753), derived from this manifest

This document defines the versioned contract for exporting SOSE's canonical data
product as datasets. The producers (#751 entities and state timestamps, #752
resources and jobs) and the dataset manifest for downstream catalogs (#753) build on
it. This change adds no producer code and changes no existing sink.

Each field below is marked **existing** (the code has it today, with the source named)
or **new** (this contract introduces it). The points left open by the proposal are
settled in [Decisions](#decisions).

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
| `run.store_namespace` | Logical namespace of the store the run lives in: a PostgreSQL store's `namespace`, otherwise `"sose"` unless the caller sets one. Never a path. | existing: `PostgresPersistence.namespace` |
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

### 3.1 Owner join across exports (#1035)

Exports of two or more runs belong to one admitted organization (#496) when, and
only when, their manifests satisfy all of:

1. every `run.organization` is non-null;
2. every `run.store_namespace` is equal;
3. every `(organization_id, definition_fingerprint, config_epoch)` is equal;
4. the `run.job_id` values are distinct, and so are the `component_id` values.

This is the shared-organization part of the check #964 makes in process
(`sose.unit_economics.ownership`), which reads both attestations from one store; for
it the manifest fields are enough, so no dataset of attested components exists. The
export-side join is weaker than #964 in two places. It does not check each job's
domain role (`order_to_cash` or `sales_pipeline` for revenue, `workforce_recruiting`
for workforce): that is left to the consumer, which reads `run.domain_name`. The
manifest does not carry the attestation's `owner_id` either, so the join cannot check
`owner_id == job_id`. The runtime enforces that equality when a job registers
(`require_truthful_attestation`). Rule 2 stands for "one store": the definition
fingerprint names a definition, not an execution, so two stores running one
definition attest equally. The manifest has no execution identity, so the join takes
a shared namespace as one execution (decision 3). Rule 3 needs the fingerprint, not the name: it hashes the
whole admitted definition (organization id, version, epoch, every component with its
domain and owner), so two organizations that share an `organization_id`, a job left
on a stale epoch and a partly re-attested organization all fail it. A manifest is not
signed, so the join trusts the producer, as the in-process check trusts the store.
`sose.export.shared_organization` implements these rules over parsed manifests; a
downstream model can apply them as an equality join on those columns.

## 4. Identity

All identities use `deterministic_id` (`src/sose/core/identity.py`): a UUIDv5 over
type-tagged, length-prefixed parts.

| Identity | Recipe |
|---|---|
| `run_id` | `deterministic_id("sose.export.run", store_namespace, job_id, domain_name)` |
| `export_id` | `deterministic_id("sose.export", run_id, contract_major, next_tick)` |
| `dataset_id` | `deterministic_id("sose.export.dataset", run_id, dataset_name, schema_major)` |
| `batch_id` | `deterministic_id("sose.export.batch", dataset_id, next_tick)` |
| row | the values of the dataset's `row_key` columns |

Majors are integers. Rules:

1. Identity parts are logical: store namespace, job, domain, dataset name, schema
   major, tick. They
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
- A domain may declare an attribute column `emit="when_observed"` (#1041). The
  column is then in the dataset only when at least one exported entity of the type
  carries the attribute (a `null` value counts); the other entities export `null`.
  Such a declaration must be nullable. An opt-in feature declares its columns this
  way, so a run without the feature exports exactly the bytes it exported before
  the feature existed. The manifest, the bindings and the ODCS contracts describe
  the columns the export has, so they stay derived from it.
- Attribute columns are therefore run-dependent: under one `schema_version`, the
  attribute column set of an `entity` dataset can vary by run and by cut. The
  bindings' `schema_sha256` identifies the exact column set (section 9).

## 6. Dataset kinds in v1

v1 fixes the envelope, identities, roles and format. The column lists of each kind
belong to the producing issue. The fixtures show one example of each kind the
producers will add.

| Kind | Scope | Row key | Producer | Fixture |
|---|---|---|---|---|
| `entity` | one entity type | `run_id, entity_id` | #751 | `entity.tutorial_workload_job.jsonl` |
| `state_entry` | one entity type | `run_id, entity_id, state, entry_ordinal` | #751 | `state_entry.tutorial_workload_job.jsonl` |
| `resource_interval` | one resource | `run_id, reservation_id` | #752 | none (TRD-0008 §3.4 has the columns) |
| `resource_occupancy` | one resource | `run_id, occupancy_id` | #838 (contract 1.1) | none (TRD-0008 §3.6 has the columns) |
| `resource_preemption` | one preemptive resource | `run_id, occupancy_id` | #909 (contract 1.2) | none (TRD-0008 §3.7 has the columns) |
| `job_trigger` | run | `run_id, trigger_id` | #752 | `job_trigger.jsonl` |
| `posting_entry` | run | `run_id, entry_id, line` | #1033 (contract 1.3) | `posting_entry/` |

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
- `resource_interval` (#752) has one row per request of the run on the durable
  resource queue at the cut: a `waiting` row for a `ResourceDemand`, an `occupying`
  row for a `ResourceReservation`. A wait is never occupancy: a waiting row has no
  `interval_start`. Occupancy starts at the grant (`acquired_at`). The queue deletes
  a reservation on its effective release and keeps no release time, so
  `interval_end` is null in v1 and released reservations have no row; a pending
  release intent fills `release_requested_at` and changes nothing else. A record
  belongs to the run only when its `owner_id` is the job's; only
  organization-attested jobs stamp one today, so a standalone job exports no
  `resource_interval` dataset. TRD-0008 section 3.4 lists what the runtime does not
  persist (request time after the grant, effective release time, preemptive
  resources, the physical resource ledger).
- `resource_occupancy` (#838, added in contract 1.1, a minor) has one row per grant
  of the run, from the durable `ResourceOccupancy` history that the grant opens and
  the effective release closes. Rows are `occupying` at the cut or `released`.
  Columns:
  - `requested_at` and `priority`: what the deleted demand held, so the wait of a
    granted request is `[requested_at, acquired_at)`;
  - `released_at`: the effective release, recorded at its intent's logical time,
    also when restart recovery finishes the release;
  - `interval_start` and `interval_end`: projections of `acquired_at` and
    `released_at`.
- `resource_preemption` (#909, added in contract 1.2, a minor) has one row per grant
  of the run on a preemptive resource, from the durable `PreemptiveOccupancy`
  history. Rows are `occupying` at the cut, `released`, or `preempted`:
  - `ended_at` and `end_reason`: the grant ends at its effective release, at the
    release intent's logical time, or at the preemption, at the preemption result's
    `preempted_at`, in the transaction that deleted the reservation;
  - a request requested again after a preemption is a new grant of the same
    reservation identity. It names the preempted grant in `resumes_occupancy_id`,
    and its `acquired_at` is the resume time;
  - `preempted_by_request_id` names the preempting request only when the run owns
    it. Otherwise it is null and `preempted_by_other_owner` is true.

  `resource_interval` is unchanged: its `interval_end` stays null.

  Like `resource_interval`, the history exists only for owner-stamped queues.
  A standalone job has an owner-stamped queue only when it opted in with
  `stamp_resource_owner` at initialization
  ([ADR-0019](decisions/adr-0019-standalone-job-resource-owner.md), Accepted).
- `job_trigger` copies `SimulationJobState.completed_batch_triggers`. These are
  authoritative job records, not domain facts. The dataset is present, possibly
  empty, at every cut.
- `posting_entry` (#1033, added in contract 1.3, a minor) has one row per line of
  each committed posting entry (ADR-0017) of the run, from the `posting_ledger`
  store. Each stored entry is decoded and re-validated first.
  - Membership is owner-qualified: an entry belongs to the run when its source
    effect's `owner_id` is the job's. When the effect's `source_event_id` names an
    event in the log that another owner wrote, the export is refused.
  - A reversal (a refund, a reversing rule) is its own entry, so it has its own
    rows. The export never nets, sums or balances lines.
  - Money is `amount_minor`, a positive integer in minor units, with `currency`
    and `side`. `currency_exponent` is the minor-unit exponent of the currency,
    as the chart that recorded the entry declares it. It is not assumed from
    ISO 4217, because a chart may declare any exponent from 0 to 4. The value in
    currency units is `amount_minor / 10 ** currency_exponent` of the same row.
    Charts are not stored, so the exporter receives them (`export_run(...,
    charts=...)`). A run with an entry whose chart (same id and major) is not
    given, or does not declare the currency, is refused. The ODCS contract names
    both columns (`currencyColumn: currency`, `exponentColumn: currency_exponent`)
    and the `scale`. Open point: the chart itself (accounts and their types) is
    not exported. A consumer that needs account types takes them from the chart,
    outside the export.
  - The entry's chart, rule, `content_hash` and source effect (owner, component,
    domain, entity, event, `source_event_id`, `occurred_at`, `period`,
    `value_status`) repeat on each line. A consumer rebuilds the ledger's balances
    from the rows alone, grouping by owner, component, period, currency, value
    status and account.

  The dataset exists only when the run has an entry. An export declares the lowest
  minor that has every kind it carries, and never less than `1.2`. So an export
  without `posting_entry` keeps its 1.2 manifest and bytes, and its bindings do not
  list `posting_entry` as absent. Section 9 states the version rule.
- A domain may add an extension column to an `entity` dataset only as an entity
  attribute. It may not change the meaning of a canonical column (ADR-0005).

## 7. Layout and format

Decided: JSON Lines in a Hive-style layout (decisions 1 and 2).

```text
<sink root>/sose_export/v1/run_id=<run_id>/next_tick=<next_tick>/
    manifest.json
    entity.<entity_type>.jsonl
    state_entry.<entity_type>.jsonl
    resource_interval.<resource>.jsonl
    resource_occupancy.<resource>.jsonl
    resource_preemption.<resource>.jsonl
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
  or external catalog. A downstream catalog registers datasets from the
  manifests and from the [dataset bindings manifest](dataset-bindings-manifest.md)
  derived from them (#753); SOSE does not write to it.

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

These rules version the contract's own columns. The attribute columns of an
`entity` dataset are run-dependent (section 5): under one `schema_version`, the set
of attribute columns can differ between runs and between cuts of one run, through
inferred attributes and `when_observed` declarations. Such a difference is not a
schema version change, minor or major. The dataset's `schema_sha256` in the
bindings document identifies the exact column set of a batch. A consumer that
needs a fixed column set compares `schema_sha256`, not `schema_version`.
The columns #1041 declared `when_observed` (`warehouse_replenishment.cancelled_at`
and `retry_at`) had not been in a release.
`sose.export.minor_compatible()` states this rule as code, next to the typed models.
`tests/unit/sose/sinks/test_canonical_export_contract.py` keeps an independent copy
over the fixture JSON, and both are checked against the `v1/` fixtures.

Each dataset kind belongs to the contract minor that introduced it: `entity`,
`state_entry`, `resource_interval` and `job_trigger` to 1.0, `resource_occupancy` to
1.1, `resource_preemption` to 1.2 and `posting_entry` to 1.3
(`sose.export.manifest.KIND_CONTRACT_VERSIONS`). Two rules follow:

- A manifest whose `contract_version` is lower than the minor of any kind it
  carries is refused.
- From 1.3 on, an export declares the lowest minor that has every kind it carries,
  and never less than `1.2` (`contract_version_of`). An export without a 1.3 kind
  therefore keeps its 1.2 manifest and bytes. Its bindings do not list a kind newer
  than the export's minor as absent.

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

## Decisions

The proposal left eight questions open. The maintainer settled them when ADR-0013 was
accepted (2026-12-05). Each can be revisited only as the evolution rules of section 9
allow.

1. **Serialization: JSON Lines.** No extra dependency, and the reference sink already
   writes it. Parquet may be added later as an additional serialization of the same
   datasets (a minor change); it does not change identities or hashes of the JSONL
   files.
2. **Layout: Hive-style** `sose_export/v1/run_id=<run_id>/next_tick=<next_tick>/`, as
   in section 7. DuckDB, Spark and Polars read it directly.
3. **Run scope: the store namespace joins the run identity.** `run_id` is
   `deterministic_id("sose.export.run", store_namespace, job_id, domain_name)`, and the
   manifest carries `run.store_namespace`. A PostgreSQL store contributes its
   `namespace`; other stores contribute `"sose"` unless the caller sets one. The
   manifest has no execution identity: `run_id` and `export_id` derive from namespace,
   job, domain and tick only. So any two stores that share a namespace, the default
   `"sose"` included, are read as one execution: their runs collide when they hold the
   same job and domain, and they join as one organization (section 3.1). A producer
   that runs separate executions must give each a distinct namespace. A file path
   never takes part (section 4, rule 1).
4. **Cut cadence: on demand,** with an option to export when the job ends. Producers
   export the job's current cut when asked; they do not export at every trigger.
5. **Snapshot cost: full snapshots only in v1.** A delta mode would be a new contract
   major. The benchmarks of #610 measure the cost first.
6. **Attribute typing: the domain declares it.** A domain may declare the column type
   of each exported entity attribute. An undeclared attribute is inferred from its
   values; mixed types in one column make the export fail, never coerce. (#751)
7. **Event dataset: not in v1.** The v0 event stream stays the only event channel. An
   owner-filtered `event` dataset may be added later as a minor change.
8. **Process: a TRD.** [TRD-0008](../technical/requirements/trd-0008-canonical-export-contract.md)
   is the technical specification for #749; this document stays the normative
   contract it points to.

## Fixtures

`examples/canonical-export/v1/` holds one example export: a `tutorial_job` workload
run with two cases at cut `next_tick = 3`. The values are hand-written, not produced
by a run. The export-level identities and content hashes are real, and
`tests/unit/sose/sinks/test_canonical_export_contract.py` recomputes them.

`examples/canonical-export/posting_entry/` is a contract 1.3 export of a run with
three posting entries: an invoice, its collection and a refund that reverses part of
the revenue. Another owner's entry in the same store is left out. The folder holds
the partition (`manifest.json`, `posting_entry.jsonl`, an empty `job_trigger.jsonl`),
its `bindings.json` and `posting_entry.odcs.yaml`. `tests/support/posting_export.py`
generates the files (`write()`) with the producer version pinned to
`0.0.0-example`, and `tests/unit/sose/sinks/test_canonical_export_postings.py` checks
that the committed bytes match. The chart `example.commerce` and its refund rule are
illustrative.

`examples/canonical-export/existing-analytical-batch.json` is the v0 event stream
record, generated by the current `JSONLAnalyticalSink`.
