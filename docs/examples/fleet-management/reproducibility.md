# Fleet dataset reproducibility, replay and canonical preservation (#778)

Status: implemented as tests. Part of #760 (dataset generation), after #772 to #777.

The Fleet dataset is reproducible end to end: the same configuration, seed and SOSE
version give the same bytes, and a run that is restarted, replayed, crashed and
recovered, or whose ingestion is retried, gives the bytes of the uninterrupted run.
The proof is `tests/integration/sose/examples/fleet_management/test_fleet_reproducibility.py`.
It adds no runtime code: it composes the guarantees the earlier issues test one by one.

## 1. The pipeline and its fingerprint

Each scenario runs the whole pipeline: a Fleet configuration with two tenants and every
#776 anomaly kind, a workload run of 30 triggers (#772), one fuel and one toll record
per finished trip (#767, `tests/support/fleet_export.py`), then `build_fleet_export`
(#777), which derives telemetry (#774), anomaly variants (#776) and validation (#775).
The **fingerprint** of an export is the SHA-256 of every file and of
`fleet_manifest.json`, by relative path. Scenarios compare fingerprints, never counts.

## 2. Scenario matrix

| Scenario | Expected |
|---|---|
| same configuration, run again | same fingerprint, also at the cuts after triggers 10 and 20 |
| the export built twice from one run | same fingerprint |
| a new job object at every trigger boundary (restart) | fingerprint of the continuous run, at triggers 10, 20 and 30 |
| the last trigger run again (replay), then the ingestion repeated | nothing written; same fingerprint |
| a crash inside a tick (trip planned, branch taken, breakdown reported, request served), recovered with `recover=True` | fingerprint of the continuous run |
| a crash in the middle of the transaction ingestion, then the whole ingestion retried | each report recorded once; fingerprint of the continuous run |
| SQLite and PostgreSQL stores closed and reopened at every trigger, replay and retried ingestion | fingerprint of the memory run (exported under the store's namespace, which is part of the run id) |
| another seed | see section 3 |
| a larger profile (4 tenants, 32 vehicles, 300 requests) restarted at every trigger | fingerprint of its continuous run (marked `slow`) |

Building the export mid-run never changes the run: the export only reads the store.

## 3. What another seed changes

The seed is part of the dataset configuration, so of `fleet_dataset_id` and of every
identity derived from it: no file of two seeds has the same hash. Beyond identities,
the stochastic draws differ: arrival instants, trip branches (state entries), telemetry
row counts and anomaly ledgers. What follows from the configuration but not from the
seed is equal: the anomaly kinds, contract and schema versions, generator, producer,
partitioning, telemetry policy, the configuration apart from `seed`, every record
table with its schema, the population counts (tenants, fleets, vehicles, drivers,
assignments), the number of requests (`max_cases`) and the cut (`next_tick`).

## 4. Invariants checked in every scenario

- `check_job`: `check_history` and the workload invariants (routing, outcomes, trip
  ownership, vehicle order);
- the reference validates with no violation, and every anomaly variant has flags but
  no violation (#775, #776);
- `verify_fleet_dataset`: every file exists with its row count and hash, record rows
  are unique and sorted by `row_key`;
- canonical rows are unique by identity (`entity_id`; `entity_id`, `state`,
  `entry_ordinal`; `trigger_id`) and match the manifest counts;
- event ids are unique and there is exactly one recording event per fuel and toll
  record.

## 5. Canonical mode

Fleet is not in the builtin catalog, so the #702 guard
(`tests/unit/sose/examples/test_canonical_byte_identity.py`) does not hold a Fleet
digest; it guards that the catalog domains stay byte-identical, and this work changes
no runtime code. Fleet's own canonical mode (a job without `[domain.workload]` records
only its population, identical with or without workload support) is tested by
`tests/integration/sose/workload/test_fleet_workload.py` (#772).

## 6. Quick and scale runs

The default suite runs the quick scenarios (about 80 s with PostgreSQL). The larger
profile is marked `slow` (`-m slow`). No assertion depends on wall-clock time.
