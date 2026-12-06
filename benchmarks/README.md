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
- Boundary protocol benchmarks (`test_boundary_protocol.py`) seed a backlog of
  independent pending deliveries directly, with the identities `publish` derives,
  outside the timing. Each round times one protocol call: publishing a new message
  or replaying a durable one, resolving a consumer contract (exact producer key or
  destination-only fallback, as the registry grows), `claim_next` with no selector,
  a destination or a correlation selector, the ACK (`consume`) of a delivery claimed
  in the untimed setup, and the reclaim of an expired lease by a second worker. The
  claim order, the fencing epoch and the idempotent ACK are asserted; a reclaim is
  counted as an attempt, never as a new message. A drain workload times the whole
  lifecycle of N messages on a fresh memory store per worker/destination/correlation
  profile and reports claim misses and transactions per delivery in `extra_info`.
- Boundary causal graph benchmarks (`test_boundary_causal_graph.py`) time a claim
  that skips N causally blocked deliveries (unconsumed or missing typed parent), and
  over chain, tree (branching 4) and fan-out graphs of the same size: publishing a
  leaf under the deepest message, the ancestry walk of an idempotent replay, and
  `audit_causal_history`. They also time a late parent published over N waiting
  children (descendant check) and the rejection of a publication that would close a
  causal cycle of length N. Blocked children are asserted to stay pending; only the
  parents are claimable after a late publication.

Every benchmark writes its adapter and cardinalities to `extra_info`; the JSON report
also records the commit SHA (`commit_info`), the Python runtime and the machine
(`machine_info`).

Quick mode is used for pull requests and reduces workload sizes and rounds.
Full mode is used for scheduled and manual runs. PostgreSQL is intentionally
excluded from local durable-adapter comparisons because its network/service
conditions require a separately controlled environment.

## Interpreting results

The JSON artifact is the single report format. Compare runs from equivalent
machines and software environments; do not treat shared GitHub-hosted runner
timings as latency SLAs or add brittle wall-clock pass/fail thresholds.
