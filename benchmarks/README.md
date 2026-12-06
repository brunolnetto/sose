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

## Composition and recovery workloads

- Composition recovery benchmarks (`test_composition_recovery_backlog.py`,
  `test_composition_recovery_trigger.py`, workloads in
  `_composition_recovery_workloads.py`) cover the PC6 recovery runner by
  organization. The backlog is consumed boundary deliveries: half still pending a
  recoverable Command, a quarter certified, a quarter owned by an unrelated
  intent, written newest first. They time `_pending_effects()` as the backlog grows and the
  runner's own-correlation filter as other organizations' backlog is added (the
  result must equal the one from a store holding the owner alone). They also time
  the trigger lifecycle (registration guard, job-scoped writer claim, activation,
  charging, completion) as the completed-trigger history grows, and replaying a
  completed occurrence. The same file times `charge_committed_work` after a worker
  died with nothing enrolled, with ACKs enrolled, with certified effects or with
  publications enrolled, as the backlog grows. A last case times one
  organization's trigger beside others and asserts their job state and writer
  epochs are untouched. Organizations run one after another, so this measures
  interference through shared durable state, not parallelism. The bounded work
  loop and resource intents need the PostgreSQL intent coordinator (#634), so they
  are not timed locally: the runner here stops its pass after charging.
- Organization observation benchmarks (`test_composition_organization_observation.py`)
  time `observe_organization_events`, admission included, as the organization's own
  event history grows and as foreign organizations write the same entity types
  into the same store. The evidence must equal the one from a store holding the
  organization alone.
- Each of these benchmarks records its adapter, mode, cardinalities and timed region in
  `extra_info`. pytest-benchmark adds the commit SHA (`commit_info`) and the
  interpreter and machine (`machine_info`) to the same JSON report.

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
