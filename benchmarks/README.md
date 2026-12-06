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
- Preemptive resource benchmarks (`test_resource_preemption.py`) cover
  `DurablePreemptiveResourceManager`, the second manager `Engine` wires. Durable
  holders, waiters, preemption history and release intents are written directly
  with the identities the manager derives, outside the timing. They time a grant
  with its callback and release, withdrawing a queued request, the durable
  preemption handshake (demand, acquisition and preemption callbacks, atomic swap
  with its `ResourcePreemptionResult`) beside N holders and N waiters, and a request
  as the preemption history grows. Restart cases seed a fresh store per round and
  time a fresh manager's rebuild over N holders, N waiters, N past preemptions and
  interrupted releases (the freed slots go to the best waiters), and a rebuild
  followed by the preemption of a restored holder. A memory-only workload per
  profile (escalating priorities with and without preemption, mixed priorities,
  half of the requests skewed onto one of four resources) asserts that every
  request ends once, displaced or released, that only a strictly more urgent
  request of the same resource displaces a holder, and that the workload opens
  `4 × requests − 2 × preemptions` transactions; preemptions, queue wait and
  throughput go to `extra_info`. A last case times a request on an idle resource
  beside N holders of a hot one, for both managers. Each benchmark records its
  adapter, mode, cardinalities and timed region in `extra_info`; pytest-benchmark
  adds the commit SHA (`commit_info`) and the runtime and machine (`machine_info`).
  The 1,000-size restart cases take seconds per round in full mode, on both
  adapters: restoring each holder re-reads every durable reservation (the memory
  adapter deep-copies the preemptive records on each read).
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
