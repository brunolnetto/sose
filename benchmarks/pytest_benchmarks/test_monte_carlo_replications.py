"""Monte Carlo replications: independent simulations in series and in processes (#730).

A replication is one durable ``SimulationJob`` of ``tutorial_job`` in workload
mode (Poisson arrivals, a sampled start/cancel decision at admission, scheduled
completions) on its own ``MemoryPersistence``, run for ``TICKS`` one-hour ticks.
Replications differ only by their seed (the domain's ``random_seed``, which the
workload resolves); they share no store, so running them in parallel is the
parallelism of independent runs, never of one run.

Workloads and timed regions:

- one replication (fresh job and store included): the unit cost of a sample;
- R replications in series, in reverse seed order;
- the same R replications on a pre-started pool of W spawned processes, results
  collected in completion order (``imap_unordered``). The pool is started and
  warmed (every worker has imported SOSE) outside the timing;
- the pool start alone: W spawned processes that have each imported SOSE and
  built the domain catalog. This is the fixed cost a parallel run must amortize.

Semantic assertions, on every call the benchmark made:

- seed reproducibility: a replication equals the reference for its seed, in the
  same process and in another process (same counts and the same digest of every
  entity and event);
- replication independence: each seed's outcome is the same alone, in a batch, in
  reverse order, in any worker and in any completion order; distinct seeds give
  distinct trajectories; every seed is returned exactly once;
- convergence, against a tolerance declared here before any run: the mean arrival
  count must be within ``Z_TOLERANCE`` standard errors of ``RATE × TICKS`` (a
  Poisson count) and the pooled cancel fraction within ``Z_TOLERANCE`` standard
  errors of ``P_CANCEL``, the chart's declared weight. The seeds are fixed, so the
  check is deterministic; the standard errors shrink with R.

Each benchmark records its adapter, mode, cardinalities, worker count, CPU count
and timed region in ``extra_info``; pytest-benchmark adds the commit SHA and the
machine. Quick mode is a smoke test; it asserts no timing.
"""
from __future__ import annotations

import hashlib
import math
import multiprocessing
import os
from collections import Counter
from dataclasses import dataclass
from functools import cache

import pytest

from sose.backends.simpy import SimPyBackend
from sose.examples.catalog import builtin_catalog
from sose.examples.tutorial_job.workload import CASE_TYPE
from sose.jobs.runner import SimulationJob
from sose.persistence.codec import dumps
from sose.persistence.memory import MemoryPersistence

QUICK = os.getenv("SOSE_BENCHMARK_MODE", "full") == "quick"
MODE = "quick" if QUICK else "full"
ROUNDS = 1 if QUICK else 3
ADAPTER = "memory"
DOMAIN = "tutorial_job"
JOB_ID = "benchmark-monte-carlo"
TICKS = 6 if QUICK else 24
REPLICATIONS = (4,) if QUICK else (8, 32)
WORKERS = (2,) if QUICK else (1, 2, 4)
BASE_SEED = 730
CPU_COUNT = os.cpu_count() or 1

# Declared before any run. RATE arrivals per hour, one-hour ticks: the arrival
# count of a replication is Poisson(RATE × TICKS). P_CANCEL is the weight of
# "cancel" at admission in TutorialWorkloadJobChart ({"start": 0.9, "cancel": 0.1}).
RATE = 6.0
P_CANCEL = 0.1
Z_TOLERANCE = 4.0
WORKLOAD = {
    "arrival": {"kind": "poisson", "rate": RATE},
    "horizon": {"max_cases": 1_000_000},
}
DECIDED = frozenset({"running", "completed", "cancelled"})


@dataclass(frozen=True, slots=True)
class Outcome:
    seed: int
    arrivals: int
    decided: int
    cancelled: int
    completed: int
    events: int
    digest: str
    pid: int


def _backend(origin):
    return SimPyBackend(origin=origin)


@cache
def _catalog():
    return builtin_catalog()


def replicate(seed: int) -> Outcome:
    """One independent replication on its own store. Picklable for worker processes."""
    persistence = MemoryPersistence()
    job = SimulationJob(
        job_id=JOB_ID, definition=_catalog().get(DOMAIN), persistence=persistence,
        backend_factory=_backend, max_ticks_per_trigger=max(TICKS, 100),
    )
    try:
        job.initialize({"random_seed": seed}, workload=WORKLOAD)
        job.run_trigger(trigger_id="replication", ticks=TICKS)
        entities = persistence.entities()
        events = persistence.events()
    finally:
        job.close()
    states = Counter(entity.state for entity in entities if entity.entity_type == CASE_TYPE)
    digest = hashlib.sha256()
    for line in sorted(dumps(item) for item in (*entities, *events)):
        digest.update(line.encode() if isinstance(line, str) else line)
    return Outcome(
        seed=seed, arrivals=sum(states.values()),
        decided=sum(states[state] for state in DECIDED), cancelled=states["cancelled"],
        completed=states["completed"], events=len(events), digest=digest.hexdigest(),
        pid=os.getpid(),
    )


_BARRIER = []


def _warm(barrier) -> None:
    """Worker initializer: import SOSE and build the catalog."""
    _catalog()
    _BARRIER.append(barrier)


def _rendezvous(_: int) -> int:
    """Block until W tasks wait at once: each one holds a distinct, warm worker."""
    _BARRIER[0].wait(timeout=120)
    return os.getpid()


def _start_pool(workers: int):
    context = multiprocessing.get_context("spawn")
    barrier = context.Barrier(workers)
    pool = context.Pool(processes=workers, initializer=_warm, initargs=(barrier,))
    pids = pool.map(_rendezvous, range(workers), chunksize=1)
    return pool, pids


def _seeds(count: int) -> tuple[int, ...]:
    return tuple(BASE_SEED + index for index in range(count))


@cache
def _reference(seed: int) -> Outcome:
    return replicate(seed)


def _assert_same(outcome: Outcome, reference: Outcome) -> None:
    assert (outcome.seed, outcome.arrivals, outcome.decided, outcome.cancelled,
            outcome.completed, outcome.events, outcome.digest) == (
        reference.seed, reference.arrivals, reference.decided, reference.cancelled,
        reference.completed, reference.events, reference.digest)


def _assert_batch(outcomes, seeds) -> None:
    """Every seed once, each equal to its reference; distinct seeds, distinct runs."""
    assert sorted(outcome.seed for outcome in outcomes) == sorted(seeds)
    for outcome in outcomes:
        _assert_same(outcome, _reference(outcome.seed))
        assert outcome.decided == outcome.arrivals > 0
        # arrive + start/cancel + finish, one event each.
        assert outcome.events == outcome.arrivals + outcome.decided + outcome.completed
    assert len({outcome.digest for outcome in outcomes}) == len(outcomes)


def _convergence(outcomes) -> dict[str, float]:
    count = len(outcomes)
    expected = RATE * TICKS
    mean = sum(outcome.arrivals for outcome in outcomes) / count
    arrivals_se = math.sqrt(expected / count)
    decided = sum(outcome.decided for outcome in outcomes)
    fraction = sum(outcome.cancelled for outcome in outcomes) / decided
    cancel_se = math.sqrt(P_CANCEL * (1 - P_CANCEL) / decided)
    assert abs(mean - expected) <= Z_TOLERANCE * arrivals_se, (mean, expected, arrivals_se)
    assert abs(fraction - P_CANCEL) <= Z_TOLERANCE * cancel_se, (fraction, cancel_se)
    return {
        "mean_arrivals": mean, "expected_arrivals": expected, "arrivals_se": arrivals_se,
        "arrivals_z": (mean - expected) / arrivals_se,
        "cancel_fraction": fraction, "expected_cancel_fraction": P_CANCEL,
        "cancel_se": cancel_se, "cancel_z": (fraction - P_CANCEL) / cancel_se,
        "decided_cases": decided, "z_tolerance": Z_TOLERANCE,
    }


def _record(benchmark, **values) -> None:
    benchmark.extra_info.update({
        "benchmark_mode": MODE, "adapter": ADAPTER, "domain": DOMAIN, "ticks": TICKS,
        "arrival_rate_per_tick": RATE, "cpu_count": CPU_COUNT, **values,
    })


@pytest.fixture(scope="module", params=WORKERS, ids=lambda workers: f"workers-{workers}")
def warm_pool(request):
    pool, pids = _start_pool(request.param)
    try:
        assert len(set(pids)) == request.param
        yield request.param, pool
    finally:
        pool.close()
        pool.join()


def test_single_replication(benchmark):
    seed = BASE_SEED
    calls = []

    def run():
        calls.append(replicate(seed))

    benchmark.pedantic(run, rounds=ROUNDS, iterations=1)
    assert calls
    for outcome in calls:
        _assert_same(outcome, _reference(seed))
    _record(benchmark, replications=1, seed=seed, arrivals=calls[0].arrivals,
            events=calls[0].events, timed_region="one replication: new store, initialize, run")


@pytest.mark.parametrize("replications", REPLICATIONS)
def test_serial_replications(benchmark, replications):
    seeds = _seeds(replications)
    calls = []

    def run():
        calls.append(tuple(replicate(seed) for seed in reversed(seeds)))

    benchmark.pedantic(run, rounds=ROUNDS, iterations=1)
    assert calls
    for outcomes in calls:
        _assert_batch(outcomes, seeds)
    _record(benchmark, replications=replications, workers=0, **_convergence(calls[-1]),
            timed_region="R replications in one process, reverse seed order")


@pytest.mark.parametrize("replications", REPLICATIONS)
def test_parallel_replications(benchmark, warm_pool, replications):
    workers, pool = warm_pool
    seeds = _seeds(replications)
    calls = []

    def run():
        calls.append(tuple(pool.imap_unordered(replicate, seeds, chunksize=1)))

    benchmark.pedantic(run, rounds=ROUNDS, iterations=1)
    assert calls
    for outcomes in calls:
        _assert_batch(outcomes, seeds)
        assert os.getpid() not in {outcome.pid for outcome in outcomes}
        assert len({outcome.pid for outcome in outcomes}) <= workers
    _record(benchmark, replications=replications, workers=workers,
            processes_used=len({outcome.pid for outcome in calls[-1]}),
            **_convergence(calls[-1]),
            timed_region="R replications on a warm spawn pool, completion order")


@pytest.mark.parametrize("workers", WORKERS)
def test_process_pool_startup(benchmark, workers):
    calls = []

    def run():
        pool, pids = _start_pool(workers)
        pool.close()
        pool.join()
        calls.append(pids)

    benchmark.pedantic(run, rounds=ROUNDS, iterations=1)
    assert calls
    for pids in calls:
        assert len(set(pids)) == workers and os.getpid() not in pids
    _record(benchmark, workers=workers, start_method="spawn",
            timed_region="spawn W processes, import SOSE, build the catalog, join")
