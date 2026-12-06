# SOSE benchmarks

All executable performance benchmarks are pytest tests using
[pytest-benchmark](https://pytest-benchmark.readthedocs.io/). There are no
standalone timing scripts or parallel timing/reporting implementations.

## Run locally

Install development dependencies and run the isolated benchmark suite:

```bash
uv sync --group dev
SOSE_BENCHMARK_MODE=quick uv run pytest -o addopts= benchmarks/pytest_benchmarks \
  --benchmark-only --benchmark-json=/tmp/sose-benchmarks.json
```

Omit `SOSE_BENCHMARK_MODE=quick` for the full cardinalities. The explicit
`-o addopts=` disables the repository's automatic PostgreSQL fixture plugin:
these benchmark workloads use in-memory and local-file adapters and must not
start Docker or require a PostgreSQL service.

## Workload boundaries

- End-to-end runtime workloads include their full setup and teardown in each
  measured invocation, matching the former runtime baseline.
- Persistence scaling seeds durable entities once, closes and reopens the
  adapter, then measures one-record transactions. Setup is excluded.
- Command-existence benchmarks seed once and measure either the batch API or
  the legacy per-ID fallback. The two paths are checked for equivalent results
  before timing.
- Dispatch, tick, scheduler and temporal-backend benchmarks
  (`test_engine_dispatch.py`, `test_engine_ticks.py`, `test_durable_scheduler.py`,
  `test_temporal_backend.py`, `test_engine_scheduled_execution.py`) use the
  in-memory adapter and the SimPy backend, seed entities and scheduled work
  before timing and record both in `extra_info`. They measure direct dispatch
  (by entity count, chart size, entity attributes and command payload), live
  and stale scheduled dispatch behind a pending backlog, tick batches, durable
  schedule/cancel/due/lookup, SimPy schedule/cancel/step/run_until and backend
  rebuild. The end-to-end case rebuilds the backend from durable work in
  `pedantic(setup=...)` and times only `run_until()` draining it.
- Diagnostics cardinality tests continue to vary scheduled work, event history,
  and command-index size independently.
- Resource lifecycle benchmarks (`test_resource_lifecycle.py`) seed durable
  holders and waiters once, then measure lookups, an immediate grant and release, a
  release that hands the resource to the next waiter, and a backend rebuild. Seeding
  is excluded from timing. Each request still scans the durable reservations, so
  seeding grows quadratically. Since the committed reads stopped deep-copying the
  immutable resource records, 1,000 holders seed in about a second on memory; on
  SQLite incremental a 1,000-size case takes tens of seconds, in full mode only.
- Resource withdraw and recovery benchmarks (`test_resource_withdraw_and_recovery.py`)
  write the durable holders, waiters and release intents directly, with the
  identities the manager derives, and restore per-round state with
  `pedantic(setup=...)` outside the timing. They measure withdrawing a pending or a
  granted request, finalizing interrupted releases during a rebuild, and a release
  right after a rebuild.
- Resource contention benchmarks (`test_resource_contention.py`) time a whole
  workload: N requests arrive at once and are served in hold periods until the queue
  drains. Profiles: one hot resource, evenly distributed, low/high capacity, mixed
  priorities. Operational counts go to each benchmark's `extra_info` in the JSON
  report and are asserted against the profile: throughput, queue wait p50/p95/max,
  max queue length, utilization, transactions per request and waiters awakened per
  release. Throughput is taken from the last round. A second case times one request
  as the number of resource definitions grows.

Quick mode is used for pull requests and reduces workload sizes and rounds.
Full mode is used for scheduled and manual runs. PostgreSQL is intentionally
excluded from local durable-adapter comparisons because its network/service
conditions require a separately controlled environment.

## Interpreting results

The JSON artifact is the single report format. Compare runs from equivalent
machines and software environments; do not treat shared GitHub-hosted runner
timings as latency SLAs or add brittle wall-clock pass/fail thresholds.
