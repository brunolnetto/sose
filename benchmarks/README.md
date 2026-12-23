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
  are not timed locally: the runner here stops its pass after charging. The
  PostgreSQL files below time them.
- PostgreSQL recovery benchmarks (`test_composition_work_loop_postgres.py`,
  `test_composition_resource_intents_postgres.py`) are opt-in: they run only when
  `SOSE_BENCHMARK_POSTGRES_DSN` is set, include the round trips to that database and
  are not compared with the local adapters. Each round or test uses its own namespaces,
  dropped afterwards. They reuse the same backlog builder; the pending journal Command
  is mapped to one clerk pool of capacity one per organization. Domain execution is
  replaced by its durable outcome (the journal written `posted`, then the real
  `BusinessEffectService.complete`); the rest of the pass is the real code. They time
  `_pending_effects()` with the checks of the local scan, one bounded pass
  (`_run_bounded`, 16-action budget) by backlog, a restarted worker's occurrence after
  its predecessor died with an effect admitted or certified but not released, and one
  organization's occurrence beside others with in-flight and deferred admissions. A
  second pass of the same occurrence must execute nothing; the restarted occurrence and
  the owner beside others must end equal to the uninterrupted or alone run, the others
  untouched. The coordinator file times admission and release as the completed history
  grows, a deferral behind another organization's booking and a retry before
  `ready_at` (the attempt count must not move), and `reconcile_certified` beside other
  organizations' links.
- Organization observation benchmarks (`test_composition_organization_observation.py`)
  time `observe_organization_events`, admission included, as the organization's own
  event history grows and as foreign organizations write the same entity types
  into the same store. The evidence must equal the one from a store holding the
  organization alone.
- Each of these benchmarks records its adapter, mode, cardinalities and timed region in
  `extra_info`. pytest-benchmark adds the commit SHA (`commit_info`) and the
  interpreter and machine (`machine_info`) to the same JSON report;
  `pytest_benchmarks/conftest.py` adds the benchmark mode, SOSE version, SQLite
  library and backend package versions under `machine_info.sose`.

## Workload boundaries

- End-to-end runtime workloads include their full setup and teardown in each
  measured invocation, matching the former runtime baseline.
- Domain Warehouse benchmarks (`test_domain_warehouse.py`) run the same deterministic
  workloads on the memory, SQLite and PostgreSQL warehouses; the PostgreSQL cases are
  skipped unless `SOSE_BENCHMARK_POSTGRES_DSN` is set, and include its round trips. The
  Engine side of the delivery backlog is always the memory adapter. Warehouse state is
  seeded through `apply` with the mutation identities the Engine derives, outside the
  timing. They time one `apply` per outcome (first application, next version, identical
  replay, superseded older version, identity conflict, version conflict), a point read
  and an enumeration straight from the warehouse or through the read-your-writes view as
  the pending backlog grows, and `DomainMutationOutbox.flush()` over a fresh mixed
  backlog (new, next-version, replayed-after-crash, superseded). Every result, rejection
  and final entity version is asserted; a conflict or a superseded version must leave
  the entity untouched.
- Persistence scaling seeds durable entities once, closes and reopens the
  adapter, then measures one-record transactions. Setup is excluded.
- Write batching and public reads (`test_persistence_batching_and_reads.py`) write
  the same entities into a fresh store per round (opened outside the timing),
  either in one transaction or one transaction each, and time a point or a
  collection read outside a read snapshot. Reads are checked to return detached
  copies; the allocation peak of one untimed read goes to `extra_info`.
- Cache states and recovery (`test_persistence_cache_and_recovery.py`) open a
  reader and an independent writer on the same file and time one point read when
  nothing changed, right after the writer committed, or in a freshly reopened
  instance. A second case keeps 100 live entities and grows the committed history
  behind them, then times a reopen, a point read or one more commit; the JSONL
  journal replays that history, the SQLite and DuckDB stores do not.
- PostgreSQL (`test_persistence_postgres.py`) is opt-in: it runs only when
  `SOSE_BENCHMARK_POSTGRES_DSN` is set and is skipped otherwise. It repeats the
  single-entity commit and the point/collection reads, and times N connections
  committing to disjoint entities at once. Each test uses its own namespace and
  drops it afterwards. Its numbers include the network round trips.
- Command-existence benchmarks seed once and measure either the batch API or
  the legacy per-ID fallback. The two paths are checked for equivalent results
  before timing.
- Durable job benchmarks (`test_durable_job_ticks.py`,
  `test_durable_job_orchestration.py`) run `SimulationJob` with the SimPy backend on
  the memory and SQLite incremental adapters. The workloads are tutorial_job in
  workload mode (Poisson arrivals, about six cases per tick) and
  warehouse_fulfillment with a domain warehouse, both with an in-process analytical
  sink. The benchmarks time runtime initialization: `build_job_from_config` on new
  stores, `initialize` alone, and reopening a job that already ran. They time the
  same ticks run as `run_tick` calls, as one `run_trigger` batch or as one-tick
  triggers, from a fresh store each round; the three must reach the same durable
  simulation. They time each phase of `run_tick` alone (retry flush, claim, advance,
  reconcile, checkpoint, warehouse flush and sink flush), with the rest of the tick
  untimed; the stepped job must equal one run by `run_tick`. They also time a
  one-tick trigger, new or replayed, as the completed-trigger history grows. A
  catalog puts N jobs in one SQLite file, one namespace each, and the benchmarks
  time one job's tick beside the others and one tick of every job. The other jobs
  must keep their state, and each namespace holds only its own job's events. Other
  cases kill a worker with a `BaseException`, so no failure is recorded: before the
  advance, right after the advance committed, or in reconcile. The setup reopens the
  store and the timed region is `run_tick(recover=True)`, or `run_trigger(recover=True)`
  for a batch that died halfway. The recovered job must equal one that never crashed.
  `PersistentJobRunner` cases compare a leased tick with a plain one and time a
  takeover; the new lease must fence the dead worker out. `test_durable_job_postgres.py`
  repeats the lease, takeover and catalog cases on PostgreSQL. It is opt-in, with
  `SOSE_BENCHMARK_POSTGRES_DSN`.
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
- Diagnostics observability benchmarks (`test_runtime_diagnostics_observability.py`)
  seed outside the timing and time one `collect_runtime_diagnostics` call as each
  record family grows: resources, stores, containers, preemptive resources,
  scenario state and sink deliveries. They also run every family on each local
  adapter, and fix the cardinality while a share of the records is degraded
  (missing definition, missing command or failed sink delivery). Other cases vary
  the observed owner's share among nine foreign owners, and compare
  `count_events` (`OwnerEventCount`) with a scan of `events()`. They run
  diagnostics with and without the optional capabilities and inside an open
  snapshot, and time opening a `read_snapshot()` as unrelated entities grow.
  Counts, issue codes, owner scoping and branch-equivalent results are asserted,
  and so is the durable state, which must be unchanged after the calls.
  Memory is the only adapter that can hold a missing definition: every unit of
  work refuses one, so the degraded case injects it into the memory state.
- Durable Store and Container benchmarks (`test_durable_store_operations.py`,
  `test_durable_container_operations.py`) write the durable records directly, with
  the identities and sequences the managers derive, and rebuild the backend outside
  the timing. They time one put or get per FIFO, priority or filter store as the live
  items or the consumed history grow, one container level operation as its completed
  history grows, the handoff to the oldest of N waiting getters or blocked putters, a
  container put that wakes N getters at once, a rebuild with pending waiters, the
  crash replay of N pending puts and gets, and idempotent `ensure_put` /
  `ensure_selection` replays. Serving order, conservation of items and levels, and
  idempotence are asserted against the calls actually made. Every commit re-reads the
  whole durable state, so the crash replay and the fan-out grow quadratically and run
  three rounds.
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
- Monte Carlo, initialization and long-horizon experiments
  (`test_monte_carlo_replications.py`, `test_startup_and_model_initialization.py`,
  `test_long_horizon.py`) use `tutorial_job` in workload mode on its own store per
  run. The Monte Carlo cases time one replication, R replications in series, and the
  same replications on a pool of W spawned processes that is started and warmed
  outside the timing; the pool start is timed on its own. Each seed must give the
  same outcome alone, in a batch, in any worker and in any completion order, and
  distinct seeds distinct runs. The mean arrival count and the cancel fraction must
  be within 4 standard errors of their declared values (`RATE × TICKS`, 0.1). The
  startup cases time a fresh interpreter importing SOSE, configuration parsing, the
  domain catalog, and, for every domain, `initialize` and the runtime the runner
  rebuilds at every tick. The long-horizon cases time H ticks with and without an
  analytical sink (the same engine state either way), the next tick after H, and a
  resume from an H-tick SQLite checkpoint, which plus one tick must equal an
  uninterrupted run. No adapter compacts its history, so there is no compaction to
  time. The 168-tick cases take seconds per round, in full mode only.
- Scenario and probabilistic transition benchmarks
  (`test_scenarios_and_probabilistic_transitions.py`) time `draw_uniform` with the
  counter and the legacy RNG, `ScenarioEngine.evaluate` of one tick as the
  registered scenarios or the active activations grow (and its replay), effect
  resolution (`attribute`, `transition_weight_multiplier`), graph `distribution`
  plus `sample_draw` with constant, contextual and scenario-weighted policies,
  `Engine.choose_transition` on a guarded StateChart, `dispatch_probabilistic` with
  an event-triggered scenario, and `advance_tick` as the scenario decision history
  grows. Engines that a call changes are rebuilt per round with
  `pedantic(setup=...)`. Every call is checked: same decisions for the fixed seed,
  only guard-enabled and legal events and targets, and the expected scenario effects.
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
- Analytical sink outbox benchmarks (`test_sink_outbox.py`) use an in-process stub
  sink, idempotent by `batch_id`, on the memory and SQLite incremental adapters.
  Events, checkpoints and pending deliveries are seeded outside the timing, or per
  round in `pedantic(setup=...)`. They time `prepare` as the event history grows,
  with the checkpoint near the end or at zero, and `deliver` by batch size and
  payload width. `flush` is timed for N sinks of one job and beside other jobs'
  pending deliveries. They also time a failed delivery, a retry after three
  failures, and the recovery `flush` after a crash between the sink publish and
  the checkpoint commit. A workload runs ticks of appends and `flush_sinks`-style
  flushes with healthy, fan-out, failing and lost-ACK sinks. It asserts that every
  event reaches each sink once, in contiguous batches. Delivered, retried, failed
  and replayed counts and transactions go to `extra_info`.
  `test_sink_adapters.py` keeps real adapters apart from those numbers: the JSONL
  reference sink as its file grows, and statement building for Snowflake and
  Databricks through a fake connection. No network is timed there; the statement
  count per batch is asserted. The opt-in PostgreSQL outbox `flush` runs only with
  `SOSE_BENCHMARK_POSTGRES_DSN`.

Every benchmark writes its adapter and cardinalities to `extra_info`; the JSON report
also records the commit SHA (`commit_info`), the Python runtime and the machine
(`machine_info`).

Quick mode is used for pull requests and reduces workload sizes and rounds.
Full mode is used for scheduled and manual runs. PostgreSQL is intentionally
excluded from local durable-adapter comparisons because its network/service
conditions require a separately controlled environment; run its opt-in file
there with `SOSE_BENCHMARK_POSTGRES_DSN`.

## Interpreting results

The JSON artifact is the single report format. Compare runs from equivalent
machines and software environments; do not treat shared GitHub-hosted runner
timings as latency SLAs or add brittle wall-clock pass/fail thresholds.
