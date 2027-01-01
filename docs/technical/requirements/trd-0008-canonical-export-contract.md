# TRD-0008 — Canonical export: contract models and producers

- **Status:** Accepted
- **Owner:** SOSE maintainers
- **Created:** 2026-12-05
- **Last updated:** 2026-12-06 (#838)
- **Satisfies PRD(s):** none (tracking issue #749)
- **Related ADRs:** [ADR-0013](../../architecture/decisions/adr-0013-canonical-export-contract.md), [ADR-0005](../../architecture/decisions/adr-0005-canonical-experiment-data-product.md), [ADR-0011](../../architecture/decisions/adr-0011-deprecation-policy.md), [ADR-0019](../../architecture/decisions/adr-0019-standalone-job-resource-owner.md) (accepted, #838 gap 3)
- **Normative contract:** [canonical-export-contract.md](../../architecture/canonical-export-contract.md)
- **Implementation PRs:** #806 (contract and fixtures), #750 PR 2 (typed models),
  #751 (`entity` and `state_entry` producer), #752 (`resource_interval` and
  `job_trigger` producer), #753 (dataset bindings manifest), #838 (resource
  occupancy history and `resource_occupancy`, contract 1.1)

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
  attribute (decision 6), and `RESERVED_ENTITY_COLUMNS`. Its `emit` is `"always"`
  (default) or `"when_observed"` (#1041): such a column must be nullable and is
  emitted only when an exported entity of its type carries the attribute, or at
  every cut when the domain's `configured_columns(config, workload)` names it (#1067;
  `emitted_when_configured`, `DomainDefinition.export_attributes_for`). The
  attribute column set is run-dependent under one `schema_version`; the bindings'
  `schema_sha256` identifies the exact set (contract sections 5 and 9).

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
  declaration order (a `when_observed` declaration only when an entity of the type
  carries the attribute, even as `null`, or when the run's configuration turns it on), then inferred ones sorted by name; an inferred column is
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
three. A standalone job stamps nothing by default (the codec omits `None`, so
canonical bytes are unchanged), unless it opted in with `stamp_resource_owner`
at initialization (ADR-0019).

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

**Gaps named by the contract or #752, and their decisions (#838).** Each gap ends
either persisted and exported under a decision that keeps the #702 canonical bytes
unchanged, or rejected with its rationale.

1. **Effective release time: persisted and exported (section 3.6).** The release
   closes a `ResourceOccupancy` record in the transaction that deletes the
   reservation. `resource_occupancy.released_at` and `interval_end` carry it.
   `resource_interval` keeps its v1 declaration: `interval_end` stays null there.
2. **Request time and priority of a granted request: persisted and exported
   (section 3.6).** The grant copies them from the demand it deletes into the
   occupancy record. The wait of a granted request is `[requested_at, acquired_at)`
   of its `resource_occupancy` row. `resource_interval` keeps its v1 declaration.
3. **Owner of a standalone job's queue: persisted and exported on opt-in
   ([ADR-0019](../../architecture/decisions/adr-0019-standalone-job-resource-owner.md),
   Accepted).** Stamping every job would change the persisted bytes of canonical
   runs (#702), so the default does not change: a standalone job stamps no owner
   and exports no resource dataset. `SimulationJob(stamp_resource_owner=True)`
   fixes the opt-in at `initialize` in `SimulationJobState.stamp_resource_owner`
   (the codec omits it when `False`). Such a job stamps its `job_id` on its
   demands, reservations and release intents, records `ResourceOccupancy` history
   and exports `resource_interval` and `resource_occupancy` like an attested job.
   The flag is immutable: a runner whose flag differs from the checkpoint is
   refused on every read of it, so `apply_config` and `update_config` cannot change
   it. Unstamped records are never attributed to a job.
4. **Preemptive resources: persisted and exported (section 3.7, #909).** Before
   #909 they were deferred, not rejected:
   `PreemptiveResourceDemand`, `...Reservation`, `...ReleaseIntent` and
   `ResourcePreemptionResult` carry no owner. Persisting their history needs owner
   stamping on four record families, codec-omitted when `None` like #496, and a
   preemption timeline (preempted, resumed, released) that the occupancy record
   does not model. Plan for a follow-up issue:
   - stamp `owner_id` on preemptive records of attested jobs;
   - record a per-grant history with preemption intervals;
   - export it as a new `resource_preemption` dataset kind, a contract minor.

   The `sose.resource.preemption` gap stays in `GAPS`.
5. **PostgreSQL temporal resource ledger: rejected as a source of
   `resource_interval` or `resource_occupancy`.** The ledger exists only on
   PostgreSQL, is opt-in and organization-scoped, and books physical pools that
   are admitted separately. The queue datasets must export the same rows on
   memory, SQLite and PostgreSQL, so they cannot depend on it. Mixing pool bookings
   with queue grants would also count one occupancy in two models. If the ledger
   is exported, it gets its own organization-scoped dataset kind, under its own
   issue.
6. **Jobs: each part decided.**
   - *Wall-clock time:* rejected. ADR-0013 forbids wall-clock fields in rows, and
     a wall-clock time differs between a run and its retry or restart.
   - *Scheduled time:* not persisted separately. Both scheduling paths
     (`SimulationJob.run_scheduled_trigger` and `AttestedComponentJob`) derive the
     `trigger_id` from the slot time, so the exported `trigger_id` already
     determines it. A parsed column would be a nullable column added to
     `job_trigger` in a later minor. The `sose.job.trigger_scheduled_at` gap keeps
     its labelled `logical_time` proxy.
   - *Failed triggers:* rejected. A failure is an attempt, and identities exclude
     attempts (ADR-0013 decision 2). A trigger that failed and then completed on
     retry must export the same bytes as one that never failed. The failure stays
     in operational state (`status`, `last_error`).
   - *Active triggers:* rejected as never observable. The producer refuses a job
     with an active trigger or batch (section 3.3), so no exported cut holds one.
     Its completion writes the `job_trigger` record.
   - *Ticks run with `run_tick` outside a trigger:* rejected as a per-tick record.
     Recording every tick would add a record to every canonical run (#702). The
     count is derivable: such ticks are the parts of `[0, next_tick)` that no
     `job_trigger` row's `[start_tick, end_tick)` covers.

   The `sose.job.failed_trigger` gap stays in `GAPS` with these rationales.

The job checkpoint itself is the manifest's `run` and `cut`.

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

### 3.6 The resource occupancy history and `resource_occupancy` (#838)

**Persistence.** `sose.core.runtime.ResourceOccupancy` is a new record family,
`resource_occupancies`, keyed by `occupancy_id`. It is written by
`sose.core.resource_history`:

- `record_grant` runs inside `DurableResourceManager.commit_grant`, the same
  transaction that deletes the demand and saves the reservation. It opens the
  occupancy with `requested_at` and `priority` from the demand.
- `record_release` runs inside the effective release, the transaction that deletes
  the reservation and its intent. It closes the occupancy with `released_at`, the
  intent's `requested_at`. A live release commits at that logical time, and
  restart recovery finishing an interrupted release keeps it, so a crash never
  moves the release.
- A reservation granted before the history existed is recorded at its release,
  with `requested_at` and `priority` null.
- The unit of work accepts a record once, and accepts closing it once. Nothing
  rewrites or deletes it.

`occupancy_id` is `deterministic_id("resource-occupancy", reservation_id,
grant_ordinal)`. A request id that is requested again after its release reuses
its reservation id. It is then a new grant with the next ordinal.

A retried `ensure_requested`, a rebuilt backend and a restarted process write no
new grant: `commit_grant` returns the existing reservation.

**Only owner-stamped records get a history.** An unstamped queue writes nothing,
so the collection stays empty for every canonical run. The #702 guard digests only
non-empty collections, so its baseline is unchanged. The generic record store
carries the family on SQLite and PostgreSQL with no migration.

**`resource_occupancy.<resource>`** (`occupancy_datasets.py`) has one dataset per
resource on which the run has a recorded grant, with row key
`run_id, occupancy_id`. Each row is one grant of the run, `occupying` at the cut
or `released`.

| Column | Role | Value |
|---|---|---|
| `occupancy_id` | identity | the grant's identity (above) |
| `reservation_id`, `grant_ordinal`, `request_id`, `owner_id`, `sequence` | authoritative | copied from the record |
| `capacity` | authoritative | `ResourceDefinition.capacity`, store-wide |
| `priority`, `requested_at` | authoritative, nullable | from the demand at the grant; null only for a grant recorded before the history |
| `acquired_at` | authoritative | the grant |
| `released_at` | authoritative, nullable | the effective release; null while held at the cut |
| `phase` | derived | `occupying` or `released` |
| `interval_start` | projected | `acquired_at` |
| `interval_end` | projected, nullable | `released_at` |

The export checks the history against the queue at the cut. An open occupancy
must name a reservation the run holds, and no reservation may have two open
occupancies. Otherwise the export fails.

Adding a dataset kind is a contract minor (section 9), so `CONTRACT_VERSION` is
`1.1`. Contract 1.0 manifests and the v1 fixtures stay valid, and
`resource_interval` and `job_trigger` keep their declarations and bytes.


### 3.7 The preemptive grant history and `resource_preemption` (#909)

**Persistence.** `PreemptiveResourceDemand`, `PreemptiveResourceReservation`,
`PreemptiveResourceReleaseIntent` and `ResourcePreemptionResult` take an optional
`owner_id`, omitted by the codec when `None`. A job stamps it on the same rule as
the common queue: organization-attested, or the ADR-0019 opt-in. `sose.core.runtime.
PreemptiveOccupancy` is a new record family, `preemptive_occupancies`, keyed by
`occupancy_id = deterministic_id("preemptive-resource-occupancy", reservation_id,
grant_ordinal)`. It is written by `sose.core.preemption_history`:

- `record_grant` runs in the transaction that commits a normal grant, and in the
  preemption's transaction for the successor's grant. It opens the occupancy with
  the demand's `requested_at`, `priority` and `preempt`.
- `record_preemption` runs in the preemption's transaction, the one that deletes the
  displaced reservation. It ends the displaced grant with `end_reason="preempted"`
  at the result's `preempted_at`, and names the result, the preempting request and
  that request's owner.
- `record_release` runs in the effective release's transaction. It ends the grant
  with `end_reason="released"` at the release intent's `requested_at`, also when
  restart recovery finishes the release.
- The preemptive owner and its history arrived together, so every stamped grant has
  an open record. Ending a stamped reservation whose record is missing or already
  ended is refused as a disagreement between history and queue.
- The unit of work accepts a record once and its end once; nothing rewrites it.

The durable queue does not re-queue a preempted request. A domain that resumes it
requests it again; with the same request id, that is a new grant of the same
reservation identity, with the next ordinal. Its `acquired_at` is the resume time.

Only owner-stamped grants have a history. An unstamped queue writes nothing, and its
records carry no `owner_id` bytes, so the #702 baseline is unchanged.

**`resource_preemption.<resource>`** (`preemption_datasets.py`) has one dataset per
preemptive resource on which the run has a recorded grant, row key
`run_id, occupancy_id`:

| Column | Role | Value |
|---|---|---|
| `occupancy_id` | identity | the grant's identity (above) |
| `reservation_id`, `grant_ordinal`, `request_id`, `owner_id`, `sequence`, `priority`, `preempt` | authoritative | copied from the record |
| `capacity` | authoritative | `PreemptiveResourceDefinition.capacity`, store-wide |
| `requested_at` | authoritative | from the demand at the grant |
| `acquired_at` | authoritative | the grant; for a resumed request, the resume time |
| `ended_at`, `end_reason`, `preemption_result_id` | authoritative, nullable | how and when the grant ended; null while held |
| `preempted_by_request_id` | derived, nullable | the preempting request, only when the run owns it |
| `preempted_by_other_owner` | derived, nullable | true when another owner preempted the grant; null if not preempted |
| `resumes_occupancy_id` | derived, nullable | the previous grant of the same reservation, when it ended preempted |
| `phase` | derived | `occupying`, `released` or `preempted` |
| `interval_start`, `interval_end` | projected | `acquired_at`, `ended_at` |

Another owner is never named: the run's export carries only the run's records,
and a grant preempted by another owner shows `preempted_by_other_owner` instead of
that owner's request. One indirect signal remains. The reservation identity is
derived from the resource and the request id only, so if two owners use the same
request id on one shared preemptive resource, the second owner's first grant can
carry `grant_ordinal` 2 with no row 1 in its export. That shows the identity was
used before, not by whom. Owners that share a preemptive resource should use
owner-qualified request ids. The export checks the history against the preemptive queue at
the cut. An open occupancy must name a reservation the run holds, and no reservation
may have two open occupancies.

Adding a dataset kind is a contract minor (section 9), so `CONTRACT_VERSION` is
`1.2`. Earlier manifests stay valid, and earlier kinds keep their declarations and
bytes. The semantic gap `sose.resource.preemption` is closed.

### 3.8 Posting entries and `posting_entry` (#1033)

`posting_entry_datasets` (`src/sose/sinks/canonical_export/posting_datasets.py`) reads
the `posting_ledger` capability (`posting_entries()`). It decodes and re-validates each
`PostingRecord` (ADR-0017) and keeps the entries whose source effect has the run's owner.
It writes one row per line. The row key is `run_id, entry_id, line`.

| Column | Role | Source |
|---|---|---|
| `entry_id`, `line` | identity | the entry and its line number |
| `posting_id` | derived | `deterministic_id('accounting-posting', entry_id, line)` |
| `chart_id`, `chart_version`, `rule_id`, `content_hash` | authoritative | the stored entry |
| `account`, `side`, `amount_minor` | authoritative | the line; `amount_minor` is a positive integer in minor units |
| `currency`, `owner_id`, `component_id`, `domain`, `entity_type`, `entity_id`, `event`, `source_event_id`, `occurred_at`, `period`, `value_status` | authoritative | the source effect |
| `currency_exponent` | authoritative | the minor-unit exponent of `currency` in the entry's chart (`ExportSource.charts`, same id and major); a missing chart or currency is refused |
| `effect_id` | derived | the ADR-0017 effect identity |

No column is nullable. An unavailable amount is never posted (ADR-0017), so it has no
row. The rows are not netted: a reversal is its own entry. Postings are a projection,
and the export computes no balance or metric. When a source event in the log was
written by another owner, the export is refused.

The dataset is emitted only when the run has an entry. Stores without the capability,
and runs without postings, export the bytes they exported before. Their manifests stay
at contract `1.2`. `contract_version_of` gives `1.3` only to an export that carries
`posting_entry`.

## 4. Data model and ownership

Two persisted record families are added: `resource_occupancies` (#838, section 3.6)
and `preemptive_occupancies` (#909, section 3.7). Both are written only for
owner-stamped grants. The four preemptive records (demand, reservation, release
intent, preemption result) gain an optional `owner_id`, omitted by the codec when
`None`, so unstamped records keep their bytes. The export is derived, non-authoritative output.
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

- #838: `tests/unit/sose/sinks/test_canonical_export_occupancy.py` covers:
  - closed occupancy and the wait of a granted request;
  - retry, rebuild, restart and interrupted-release recovery, byte-identical and
    equal to a live release, on memory, SQLite and PostgreSQL;
  - the same rows on every backend;
  - an unstamped queue persists nothing;
  - owners are never collapsed;
  - a request id requested again after its release is a new grant;
  - the history must agree with the queue, and the record and unit-of-work rules.

  `test_canonical_export_job_runs.py` checks that every grant of two attested jobs
  is exported once, under its owner. `test_canonical_export_bindings.py` binds the
  new kind. Gap 3 (ADR-0019): `tests/unit/sose/jobs/test_standalone_resource_owner.py`
  (default checkpoint bytes and an unstamped queue; an opted-in job exports both
  kinds under its owner; unstamped records of a shared store are not attributed; a
  differently configured runner is refused; config changes keep the flag; retry,
  restart and rebuild byte-identical on memory, SQLite and PostgreSQL).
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
