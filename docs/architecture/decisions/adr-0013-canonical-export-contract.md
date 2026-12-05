# ADR-0013 — Versioned canonical export contract with logical identities

- **Status:** Accepted
- **Date:** 2026-12-05
- **Decision owners:** SOSE maintainers
- **Related PRD(s):** none
- **Related TRD(s):** [TRD-0008](../../technical/requirements/trd-0008-canonical-export-contract.md)
- **Related issues:** #750 (this decision), #749 (export bridge), #751, #752, #753, #704
- **Supersedes:** none
- **Superseded by:** none

## Context

ADR-0005 makes the framework the owner of the canonical experiment data product. The
only export path today is the analytical event outbox (`SinkOutbox`,
`AnalyticalBatch`, the JSONL, Databricks and Snowflake sinks). It is durable and
retry-safe, but it is not a dataset contract:

- `batch_id` includes the sink name, and batch boundaries depend on when the outbox
  flushed. It identifies a delivery, not content.
- Event offsets are positions in the whole store's event log. In a shared store they
  depend on how jobs interleaved.
- The sinks drop `owner_id`, carry no schema version, and encode `payload` in the
  SOSE codec format.
- Entity attributes, state timestamps, reservation intervals and job runs are not
  materialized as datasets.

The producers of #749 (#751, #752) and the downstream catalog (#753) need one
contract before they write code. Without it each producer would invent its own
identity, naming and versioning, and a catalog could not bind to the output.

## Decision

Adopt the contract in
[`docs/architecture/canonical-export-contract.md`](../canonical-export-contract.md)
as v1 of the canonical export. Its mandatory parts are:

1. **Envelope.** Each export of one run at one cut has a `manifest.json` with
   `contract`, `contract_version`, `export_id`, the run (`run_id`, `job_id`,
   `owner_id`, `domain_name`, `config_revision`, config and workload hashes,
   organization attestation), the cut (`next_tick`, `logical_time`, source event
   offsets as provenance), and one entry per dataset with its schema, row count and
   content hash. It has no wall-clock field.
2. **Logical identities.** `run_id`, `export_id`, `dataset_id` and `batch_id` are
   `deterministic_id` values over store namespace, job, domain, dataset name, schema major and
   `next_tick`. They never use event offsets, flush timing, attempts, sink names,
   paths or wall-clock time. `dataset_id` is stable across cuts.
3. **Idempotency.** A batch is a full snapshot of one dataset at one cut and is
   published idempotently by `batch_id`. The same `batch_id` with a different
   content hash is an error, never an overwrite or a second copy.
4. **Column roles.** Every column is `identity`, `authoritative`, `derived`,
   `projected` or `operational`. Derived and projected columns state their
   derivation. An authoritative value and a projection of it are separate columns.
5. **Evolution.** `MAJOR.MINOR` versions. A minor only adds datasets or nullable
   columns. Everything else is a major and a new `dataset_id`. Removals follow
   ADR-0011: mark deprecated with `since` and `removed_in`, remove no earlier than the
   next SOSE minor, in a new major. Identity recipe kinds are never renamed.
6. **No external coupling.** The export needs no external catalog, database or
   credential. It is not authoritative and is never read back into a simulation.
7. **Workload cursor.** `sose.workload_cursor` and every other `sose.`-prefixed
   entity type are runtime bookkeeping and are not exported (TRD-0007 deferred this
   question here).

8. **Settled at acceptance.** The serialization is JSON Lines; the layout is
   Hive-style `run_id=/next_tick=`; the store namespace joins `run_id`; producers
   export on demand (optionally at job end), as full snapshots; domains declare
   attribute column types, undeclared ones are inferred and mixed types fail; v1 has
   no `event` dataset; TRD-0008 is the technical specification. The contract's
   [Decisions](../canonical-export-contract.md#decisions) section records each one.

The existing event stream is unchanged; it is named the v0 event stream, and its gaps
are separate follow-ups.

## Decision drivers

- Retry and restart must not duplicate or lose datasets (#749).
- Equal runs must produce equal datasets and hashes (ADR-0005 verification).
- Producers #751 and #752 must be able to work in parallel on one contract.
- A downstream catalog must bind to datasets without reimplementing SOSE semantics.
- The runtime must not depend on an external catalog.

## Consequences

### Positive

- Producers share one identity scheme, one manifest and one versioning rule.
- A consumer can tell an authoritative attribute from a derived timestamp or a
  projected interval by reading the schema.
- Identities can be recomputed and checked from the manifest alone.

### Negative / trade-offs

- Full snapshots per cut cost O(rows) per export. A delta mode may be needed later.
- `run_id` collides for two stores that use the same job ID and domain. The config
  hash makes the conflict visible but does not prevent it.
- The event stream and the dataset export are two channels with different identity
  rules until the v0 gaps are closed.

### Constraints introduced

- Every exported column declares a role, a type, nullability and a source.
- Entity producers must select a run's entities by owner-qualified evidence.
- No wall-clock field in manifests or rows.
- Fixtures of every published contract major stay in the repository.

## Alternatives considered

### Extend `AnalyticalBatch` into the dataset contract

It is the existing durable path. Rejected because its identity is per sink and per
flush, and its offsets are store-wide. Making it a content identity would change the
existing sinks' records and tables.

### Write directly into the catalog's tables

It would remove one step for the consumer. Rejected by #749: it couples the runtime to
an external database and credentials, and moves semantic ownership out of SOSE.

### Deltas keyed by event offset

Smaller exports. Rejected for v1 because offsets are not reproducible across shared
stores and a delta stream needs a consumer-side merge to be idempotent.

## Compatibility and migration

Additive. No producer, sink, persisted record or public API changes. The existing
JSONL, Databricks and Snowflake records keep their bytes and tables. New code that
emits v1 must follow the contract and pass the fixture checks.

## Verification

- `tests/unit/sose/sinks/test_canonical_export_contract.py` recomputes the fixture
  identities and content hashes, checks roles, types, sorting and the absence of
  wall-clock fields, states the minor-compatibility rule as code, and checks that
  `existing-analytical-batch.json` is what `JSONLAnalyticalSink` writes today.
- PR 2 of #750 adds typed models and validation in `src/sose/export/` that enforce
  the same rules (`tests/unit/sose/export/test_export_contract_models.py`).
- #751 and #752 add a test that re-exporting the same cut after a restart produces
  byte-identical files.

## References

- `docs/architecture/canonical-export-contract.md`
- `docs/architecture/examples/canonical-export/`
- ADR-0005, ADR-0011, ADR-0012, TRD-0007
- `docs/architecture/analytical-sinks.md`, `docs/architecture/metric-catalog-derivation.md`
- `src/sose/sinks/outbox.py`, `src/sose/sinks/model.py`, `src/sose/core/identity.py`

## Notes

After status becomes **Accepted**, substantive changes to the recorded decision require a new ADR that supersedes this one. Lifecycle metadata such as `Status`, `Superseded by`, and reciprocal supersession links may still be updated.
