# Runtime performance benchmarks

Performance measurements are pytest-benchmark tests, separate from semantic
conformance and correctness gates. The benchmark workflow executes the
`benchmarks/pytest_benchmarks` suite and uploads one JSON report.

## Why timing is not a correctness gate

Shared CI runners vary by host generation, contention, virtualization, and
background load. Fixed wall-clock thresholds turn infrastructure noise into
false regressions. Pull requests run reduced workloads to validate execution;
the weekly/manual workflow runs full cardinalities. Compare distributions and
trends from equivalent environments, not absolute numbers across machines.

## Workloads

The suite retains the former runtime baseline scenarios:

- memory scheduled batches;
- SQLite snapshot, SQLite incremental, JSONL journal, and DuckDB scheduled
  batches;
- persistent adapter close/reopen and scheduled-work recovery;
- diagnostics collection;
- resource contention and priority-store selection.

The diagnostics microbenchmarks independently vary scheduled-work cardinality,
event-history cardinality, and command-index cardinality. Each end-to-end
workload constructs its state inside the measured callable, so setup remains
part of the end-to-end cost.

## Running

```bash
SOSE_BENCHMARK_MODE=quick uv run pytest -o addopts= benchmarks/pytest_benchmarks \
  --benchmark-only --benchmark-json=/tmp/sose-benchmarks.json
```

Set `SOSE_BENCHMARK_MODE=full` (or omit it) for full sizes. The JSON report
contains pytest-benchmark timing distributions and environment metadata:
`commit_info` (commit SHA, dirty flag), `machine_info` (interpreter, CPU, platform),
and `machine_info.sose`, added by `benchmarks/pytest_benchmarks/conftest.py`. That
block holds the benchmark mode (which selects the cardinalities), the SOSE version,
whether the opt-in PostgreSQL cases ran, the SQLite library version and the
installed backend package versions. Compare two reports only when their workload
(commit and mode) and `machine_info` match.

## No performance targets

SOSE publishes no performance target, SLA or throughput guarantee. Every benchmark
runs on shared GitHub-hosted runners (`benchmark smoke` in CI, and the weekly or
manual `Runtime benchmarks` workflow), which are not controlled runners. Numbers in
these documents, including the #842 before/after table, are indications from one
named environment. A target would first need a controlled, pinned runner, and a
decision recorded in the [1.0 readiness criteria](../architecture/version-1-readiness.md#6-performance-characterization).

## Performance findings triage (#842)

The #610 benchmark families (#719, #720, #728) surfaced eight findings. Each one is
fixed below with before/after numbers from the benchmark that found it, or accepted
with a rationale and a follow-up plan. No fix changes a persisted byte: the #702
canonical guard (`tests/unit/sose/examples/test_canonical_byte_identity.py`) passes
unchanged, and so do the durability, fencing, ownership and snapshot tests.

The numbers are **indications, not a baseline**. They are pytest-benchmark medians
from one 4-core Intel Xeon @ 2.30 GHz VM (Python 3.13), with PostgreSQL on the same
host, all measured in one session. "Before" is `origin/main` at `d36124fa`; "after"
is this branch. Commands (full mode):

```bash
uv run pytest -o addopts= benchmarks/pytest_benchmarks/test_engine_scheduled_execution.py \
  -k schedule_backlog_scaling --benchmark-only --benchmark-json=f1.json
uv run pytest -o addopts= benchmarks/pytest_benchmarks/test_composition_recovery_backlog.py \
  benchmarks/pytest_benchmarks/test_composition_recovery_trigger.py --benchmark-only \
  --benchmark-json=f234.json
SOSE_BENCHMARK_POSTGRES_DSN=postgresql://... uv run pytest -o addopts= \
  benchmarks/pytest_benchmarks/test_persistence_cache_and_recovery.py \
  benchmarks/pytest_benchmarks/test_persistence_postgres.py --benchmark-only \
  --benchmark-json=f5678.json
```

| # | Finding | Decision | Before → after (median) | Guard |
|---|---------|----------|-------------------------|-------|
| 1 | `DurableScheduler.schedule()` is O(pending) | **Fixed** | `schedule_backlog_scaling` 10k pending: 131.5 → 1.0 ms detached, 133.8 → 0.8 ms attached; 1k: 7.9 → 0.11 ms | `tests/unit/sose/core/test_durable_scheduler_sequence.py` |
| 2 | Restart charging costs backlog × enrolled actions | **Fixed** | `restart_charging_by_interrupted_phase`, 1k deliveries: ack-enrolled 58.7 → 0.39 ms, effect-certified 59.0 → 0.50 ms, publication-enrolled 75.0 → 0.39 ms | `tests/unit/sose/composition/test_recovery_charging_index.py` |
| 3 | Per-organization pending scan has no correlation index | **Fixed (cost per record); residual accepted** | `owned_pending_scan_with_foreign_organizations` 16 foreign: 25.1 → 2.3 ms; `pending_effect_scan_by_backlog` 1k: 76.8 → 4.3 ms (memory), 63.5 → 4.4 ms (SQLite incremental) | `tests/unit/sose/persistence/test_boundary_records_immutable.py` |
| 4 | `completed_batch_triggers` grows without bound | **Accepted** (read cost mitigated) | `trigger_lifecycle_by_history` replay at 100 completed: 2.6 → 0.27 ms; new occurrence at 100: 12.7 → 13.9 ms (unchanged, noise) | `tests/unit/sose/persistence/test_boundary_records_immutable.py` |
| 5 | Only SQLite incremental has a read cache | **Fixed for SQLite snapshot; accepted for DuckDB and JSONL** | `read_cache_state` warm, SQLite snapshot: 1k 16.0 → 0.019 ms, 10k 214.0 → 0.023 ms; reopen 1k 46.0 → 13.3 ms; invalidated unchanged (12.6 → 12.5 ms at 1k, it must reload) | `tests/unit/sose/persistence/test_sqlite_snapshot_read_cache.py` |
| 6 | JSONL point reads replay the whole journal | **Accepted** | `history_growth` point read at 1k history: 7.3 → 7.3 ms | — |
| 7 | PostgreSQL point reads refresh the full state | **Accepted** | `public_read[point-10000]` median 0.16 ms before (cached); the mean of 21.3 ms is one cold 148 ms reload after the seeding commit | — |
| 8 | PostgreSQL disjoint writers contend | **Investigated; accepted** | `concurrent_disjoint_writers` 1 → 8 workers: 26 → 260 ms before; this branch does not touch that path (two A/B pairs overlap: 8 workers 230–295 ms on `main`, 218–311 ms here) | — |

### What changed

1. **Scheduler sequences.** The next sequence is still `max(this owner's pending
   sequence) + 1` from the writing unit of work. It is not a counter: a persisted
   counter would add a collection to every canonical run, and a monotonic sequence
   would stop reusing the numbers of drained work. Either one changes the bytes the
   #702 guard digests (it hashes every non-empty `_State` collection, including
   `scheduled_work`). `UnitOfWork.max_scheduled_sequence(owner_id=...)` reads the
   records in place. Before, `scheduled_work()` deep-copied and sorted every pending
   item. Units of work without the method fall back to the scan. The read is still
   linear in pending work, but cheap: about 1 ms at 10k.
2. **Charging.** `charge_committed_work` groups the unit of work's deliveries by
   message once per charge, so it no longer rescans them for each enrolled
   publication, ACK and certified effect. The counts and every refusal are
   unchanged.
3. **Boundary records, Commands, job states.** Boundary messages, deliveries and
   consumptions are frozen dataclasses of scalars. Unit-of-work reads now return the
   stored objects without a deep copy, as the resource reads already did (#610).
   Command reads copy only `payload`. Job-state reads and saves copy only
   `bootstrap_state` and share the frozen completed-trigger history. A structural
   test fails first if a mutable field is ever added to any of these records.
4. **SQLite snapshot read cache.** Reads and transactions check `PRAGMA
   data_version`. SQLite changes it whenever another connection, in any process,
   commits, and never for this connection's own commits. The version is read before
   the state, so a commit that races the load costs one more reload, never a stale
   read. The cache is tied to the state object it loaded, so any other assignment
   (a rollback, a restored snapshot) is a miss. After its own commit the adapter
   keeps the version it read under the write lock. The schema is unchanged.

### Accepted findings and follow-ups

- **3, residual.** The owner's scan still visits every consumed delivery in the
  store; it no longer copies them. Filtering by correlation before the consumption
  and Command checks would stop the owner from detecting a corrupt foreign delivery,
  which the scan does today. A real index needs the correlation on the delivery (or
  a message join) in the SQL adapters, which is a schema change. Follow-up: a
  correlation-scoped `boundary_deliveries` read, with the integrity check kept for
  the whole store in a separate audit.
- **4.** The history is the idempotency record of every completed trigger (a
  replayed trigger is recognized by it), and #752 exports it as `job_trigger`.
  Bounding it would let an old trigger run twice, and would change the digested
  `job_states` bytes of canonical runs. Reads no longer copy it, so a replay is now
  flat in history. A new occurrence still encodes the whole job state on each save.
  Follow-up: an ADR for a retention policy (for example a compacted watermark of
  completed `scheduled_for` slots for recurring triggers). It should be opt-in, so
  canonical bytes stay frozen, and it needs an export story for #752. Alternatively,
  store each completed trigger as its own record, which needs a #702 baseline
  decision.
- **5, DuckDB.** DuckDB has no equivalent of `data_version`, and the adapter has no
  revision row. Follow-up: add a `revision` column to `sose_record_meta` with a
  schema-version bump and migration, and check it before reloading, the way
  `SQLiteIncrementalPersistence` does.
- **5 and 6, JSONL.** An incremental replay must prove that the journal prefix it
  already applied is unchanged. File size, inode and modification time are
  heuristics, not proof, and the torn-tail tolerance must not advance the offset
  past a partial line. Follow-up: remember the offset and the bytes of the last
  complete entry (its `transaction` number is monotonic). Replay only the suffix
  when those bytes are still at that offset; otherwise replay everything. Test it
  with the existing torn-tail cases.
- **7.** Warm PostgreSQL point reads already use the namespace `revision`. The cost
  is the full reload after any commit, because foreign commits bump the revision,
  and after its own commit a writer forces a refresh, since a concurrent disjoint
  writer may have committed records outside its snapshot. Follow-up: a per-record
  revision column and a "changed since" query, read with the revision in one
  REPEATABLE READ snapshot. That is a schema migration.
- **8, investigation.** A probe ran the same workload, 20 single-entity commits per
  worker on its own entity, with threads and with processes. Indicative round
  times: threads 36 / 65 / 137 / 315 ms for 1 / 2 / 4 / 8 workers; processes 44 /
  44 / 63 / 128 ms. The benchmark uses a thread pool, and every commit's full Python
  reload and decode holds the GIL. That explains the linear growth it reports. On
  the database side, the serialization point is the singleton
  `UPDATE <meta> SET revision = revision + 1`. Its row lock is held until commit
  (including the commit flush), so disjoint writers commit one at a time. With 8
  processes, about 38 ms of each worker's 128 ms went to that statement. The
  per-owner and writer-epoch advisory locks are per owner and shared, so they do
  not contend. Follow-ups: (a) a process-based variant of the benchmark, so that
  database contention is measured apart from the GIL; (b) replace the singleton
  revision with per-scope revisions, summed in the reader's snapshot. A sequence
  or `max(id)` is **not** a safe replacement, because sequence values are
  allocated before commit and become visible out of order, which would let a
  reader cache a state that misses a commit; (c) the incremental refresh of
  finding 7, which also removes the full reload from every write transaction.
