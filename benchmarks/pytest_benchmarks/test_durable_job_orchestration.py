"""Durable jobs side by side, interrupted and taken over (#729).

- Shared store: a job catalog puts N jobs in one SQLite file, one Engine Store
  namespace each (``build_job_catalog_from_config``). The benchmarks time building
  the catalog, one job's tick beside N - 1 others and one tick of every job. The
  jobs run one after another in one process: this measures interference through
  the shared file, not parallelism.
- Interruption and recovery: a worker dies (a ``BaseException``, so the runner
  records no failure) before the advance, right after the advance committed the
  simulation position, or during reconcile. The setup kills it and, on SQLite,
  reopens the store, as a restarted process would; the timed region is the
  recovery ``run_tick(recover=True)`` by a fresh runner. A batch trigger killed
  halfway is recovered the same way with ``run_trigger(recover=True)``.
- Leases: ``PersistentJobRunner`` claims a job-scoped writer lease before each
  tick. The benchmarks time a leased tick against a plain one, and the takeover of
  a dead worker's tick by another worker, whose lease must fence the dead one out.

Every recovered job must end equal, entity for entity and event for event, to a
job that never crashed (restart equivalence). All of this runs on the in-memory
and SQLite incremental adapters with the SimPy backend; each benchmark records its
adapter, cardinalities and timed region in ``extra_info``.
"""
from __future__ import annotations

import os
from itertools import count
from pathlib import Path

import pytest

from sose.backends.simpy import SimPyBackend
from sose.examples.catalog import builtin_catalog
from sose.jobs.catalog import build_job_catalog_from_config
from sose.jobs.config import SOSECatalogConfig
from sose.jobs.persistent import PersistentJobRunner
from sose.jobs.runner import SimulationJob
from sose.persistence.codec import dumps
from sose.persistence.memory import MemoryPersistence
from sose.persistence.ownership import FencedEnginePersistence
from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence, StaleWriterError

QUICK = os.getenv("SOSE_BENCHMARK_MODE", "full") == "quick"
MODE = "quick" if QUICK else "full"
ROUNDS = 3 if QUICK else 7
JOBS = [1, 4] if QUICK else [1, 4, 16]
BATCH_TICKS = [4] if QUICK else [4, 16]
PRIOR_TICKS = 2 if QUICK else 5
ADAPTERS = ("memory", "sqlite-incremental")
CRASH_POINTS = ("before-advance", "after-advance-commit", "in-reconcile")
DOMAIN = "tutorial_job"
DEFINITION = builtin_catalog().get(DOMAIN)
WORKLOAD = {
    "arrival": {"kind": "poisson", "rate": 6.0},
    "horizon": {"max_cases": 1_000_000},
}
JOB_ID = "benchmark-durable-job"


def _backend(origin):
    return SimPyBackend(origin=origin)


class WorkerDied(BaseException):
    """A worker process dies: no ``except Exception`` handler records a failure."""


class CrashingJob(SimulationJob):
    """The real runner, killed at ``crash_at`` on its ``crash_on_tick``-th tick."""

    def __init__(self, *, crash_at: str, crash_on_tick: int = 1, **options) -> None:
        super().__init__(**options)
        self.crash_at = crash_at
        self.ticks_left = crash_on_tick

    def _execute_tick_phase(self, **kwargs):
        self.ticks_left -= 1
        if self.ticks_left == 0 and self.crash_at == "before-advance":
            raise WorkerDied(self.crash_at)
        return super()._execute_tick_phase(**kwargs)

    def _save_tick_if_owned(self, *, effective_trigger_id, state):
        # The first save after ``engine.advance_tick()`` committed the position.
        if self.ticks_left == 0 and self.crash_at == "after-advance-commit" \
                and state.phase == "reconcile":
            raise WorkerDied(self.crash_at)
        super()._save_tick_if_owned(effective_trigger_id=effective_trigger_id, state=state)

    def _run_reconcile_tick(self, **kwargs):
        if self.ticks_left == 0 and self.crash_at == "in-reconcile":
            raise WorkerDied(self.crash_at)
        super()._run_reconcile_tick(**kwargs)


class Store:
    """One adapter's store, which can be reopened as a restarted process would."""

    def __init__(self, adapter: str, directory: Path) -> None:
        self.adapter = adapter
        self.path = directory / "engine.sqlite3"
        directory.mkdir(parents=True, exist_ok=True)
        self.persistence = MemoryPersistence() if adapter == "memory" else self._open()

    def _open(self):
        return SQLiteIncrementalPersistence(self.path)

    def restart(self):
        if self.adapter != "memory":
            self.persistence.close()
            self.persistence = self._open()
        return self.persistence

    def close(self) -> None:
        if self.adapter != "memory":
            self.persistence.close()


def _job(persistence, cls=SimulationJob, **options) -> SimulationJob:
    return cls(job_id=JOB_ID, definition=DEFINITION, persistence=persistence,
               backend_factory=options.pop("backend_factory", _backend),
               max_ticks_per_trigger=max(BATCH_TICKS), **options)


def _initialized(persistence, ticks: int = PRIOR_TICKS) -> SimulationJob:
    job = _job(persistence)
    job.initialize({}, workload=WORKLOAD)
    for tick in range(ticks):
        job.run_tick(trigger_id=f"prior-{tick}")
    return job


def fingerprint(persistence, job_id: str = JOB_ID) -> tuple:
    position = persistence.simulation_position(owner_id=job_id)
    return (
        position.logical_tick, position.logical_time,
        sorted(dumps(item) for item in persistence.entities()),
        sorted(dumps(item) for item in persistence.events()),
    )


def owner_neutral(persistence, job_id: str) -> tuple:
    """A job's simulation without the identities derived from its job id.

    Every event in the namespace must belong to the job: nothing leaks between
    namespaces of the shared file.
    """
    events = persistence.events()
    assert {event.owner_id for event in events} == {job_id}
    return (
        sorted((e.entity_type, e.state, e.version, dumps(e.attributes))
               for e in persistence.entities()),
        sorted((e.entity_type, e.name, e.occurred_at.isoformat(), dumps(e.payload), e.tick)
               for e in events),
    )


def _record(benchmark, **values) -> None:
    benchmark.extra_info.update({"benchmark_mode": MODE, **values})


def _assert_idle(state, *, next_tick: int, trigger_id: str) -> None:
    assert state.status == "ready" and state.phase == "idle"
    assert state.active_trigger_id is None and state.active_batch_trigger_id is None
    assert state.next_tick == next_tick and state.last_error is None
    assert state.last_completed_trigger_id == trigger_id


# ----------------------------------------------------------------- shared store

def _catalog_config(directory: Path, jobs: int) -> SOSECatalogConfig:
    return SOSECatalogConfig.model_validate({
        "engine_store": {"adapter": "sqlite_incremental",
                         "options": {"path": str(directory / "catalog.sqlite3")}},
        "jobs": [{"id": f"job-{index:03d}", "domain": {"name": DOMAIN, "workload": WORKLOAD},
                  "engine_namespace": f"job_{index:03d}"} for index in range(jobs)],
    })


@pytest.mark.parametrize("jobs", JOBS, ids=lambda size: f"{size}-jobs")
def test_catalog_initialization(benchmark, tmp_path, jobs):
    """Time building and initializing a catalog of ``jobs`` jobs in one new SQLite file."""
    rounds = count()
    built = []

    def setup():
        for catalog in built:
            catalog.close()
        built.clear()
        directory = tmp_path / f"round-{next(rounds)}"
        directory.mkdir()
        return (_catalog_config(directory, jobs),), {"base_dir": directory}

    def build(config, *, base_dir):
        built.append(build_job_catalog_from_config(config, base_dir=base_dir))
        return built[-1]

    catalog = benchmark.pedantic(build, setup=setup, rounds=ROUNDS, iterations=1)
    calls = next(rounds)
    assert calls >= 1
    assert len(catalog.ids()) == jobs
    paths = {job.persistence.path for job in catalog.jobs()}
    namespaces = {job.persistence.namespace for job in catalog.jobs()}
    assert len(paths) == 1 and len(namespaces) == jobs
    for job in catalog.jobs():
        state = job.state()
        assert state.initialized and state.next_tick == 0 and state.status == "ready"
    catalog.close()
    _record(benchmark, persistence_adapter="sqlite-incremental", layout="namespace-per-job",
            jobs=jobs, rounds=calls, timed_region="jobs.catalog.build_job_catalog_from_config")


@pytest.mark.parametrize("jobs", JOBS, ids=lambda size: f"{size}-jobs")
@pytest.mark.parametrize("target", ("one-job", "every-job"))
def test_catalog_tick(benchmark, tmp_path, jobs, target):
    """Time one tick of the first job, or one tick of every job, in a shared file.

    Every job ran ``PRIOR_TICKS`` ticks first. ``one-job`` must leave the other
    jobs' checkpoints and positions untouched. ``every-job`` advances all of them:
    with the same configuration and seed, each namespace must hold the same
    simulation (up to the identities derived from the job id) and only events of
    its own job.
    """
    catalog = build_job_catalog_from_config(_catalog_config(tmp_path, jobs), base_dir=tmp_path)
    members = catalog.jobs()
    for job in members:
        for tick in range(PRIOR_TICKS):
            job.run_tick(trigger_id=f"prior-{tick}")
    first, others = members[0], members[1:]
    before = {job.job_id: (job.state(), fingerprint(job.persistence, job.job_id))
              for job in others}
    calls = count()

    def one_job():
        first.run_tick(trigger_id=f"tick-{next(calls)}")

    def every_job():
        trigger_id = f"tick-{next(calls)}"
        for job in members:
            job.run_tick(trigger_id=trigger_id)

    benchmark.pedantic(one_job if target == "one-job" else every_job,
                       rounds=ROUNDS, iterations=1)
    ticks = next(calls)
    assert ticks >= 1
    _assert_idle(first.state(), next_tick=PRIOR_TICKS + ticks, trigger_id=f"tick-{ticks - 1}")
    if target == "one-job":
        assert {job.job_id: (job.state(), fingerprint(job.persistence, job.job_id))
                for job in others} == before
    else:
        expected = owner_neutral(first.persistence, first.job_id)
        for job in others:
            _assert_idle(job.state(), next_tick=PRIOR_TICKS + ticks,
                         trigger_id=f"tick-{ticks - 1}")
            assert owner_neutral(job.persistence, job.job_id) == expected
    catalog.close()
    _record(benchmark, persistence_adapter="sqlite-incremental", layout="namespace-per-job",
            jobs=jobs, target=target, prior_ticks=PRIOR_TICKS, rounds=ticks,
            ticks_per_round=1 if target == "one-job" else jobs,
            timed_region="SimulationJob.run_tick" + (" for every job" if target != "one-job"
                                                     else ""))


# ------------------------------------------------------ interruption and recovery

def _reference(adapter: str, directory: Path, run) -> tuple:
    """The simulation the same triggers reach when no worker dies."""
    store = Store(adapter, directory)
    job = _initialized(store.persistence)
    run(job)
    result = fingerprint(store.persistence)
    store.close()
    return result


def _assert_interrupted(persistence, crash_at: str, trigger_id: str, before_tick: int) -> None:
    state = persistence.job_state(JOB_ID)
    assert state.status == "running" and state.active_trigger_id == trigger_id
    position = persistence.simulation_position(owner_id=JOB_ID).logical_tick
    assert state.phase == ("reconcile" if crash_at == "in-reconcile" else "advance")
    assert position == before_tick + (0 if crash_at == "before-advance" else 1)


@pytest.mark.parametrize("adapter", ADAPTERS)
@pytest.mark.parametrize("crash_at", CRASH_POINTS)
def test_recover_interrupted_tick(benchmark, tmp_path, adapter, crash_at):
    """Time a fresh runner's ``run_tick(recover=True)`` of a tick whose worker died.

    The setup runs the tick with a worker that dies at ``crash_at``, checks the
    durable evidence it left (status running, its trigger active, the phase and the
    position), then restarts the store and builds a fresh runner.
    """
    store = Store(adapter, tmp_path / "recovered")
    _initialized(store.persistence)
    calls = []

    def setup():
        trigger_id = f"tick-{len(calls)}"
        before_tick = store.persistence.job_state(JOB_ID).next_tick
        dying = _job(store.persistence, CrashingJob, crash_at=crash_at)
        with pytest.raises(WorkerDied):
            dying.run_tick(trigger_id=trigger_id)
        _assert_interrupted(store.persistence, crash_at, trigger_id, before_tick)
        calls.append(trigger_id)
        return (_job(store.restart()),), {}

    def recover(job):
        return job.run_tick(trigger_id=calls[-1], recover=True)

    result = benchmark.pedantic(recover, setup=setup, rounds=ROUNDS, iterations=1)
    assert calls
    ticks = PRIOR_TICKS + len(calls)
    assert result.logical_tick == ticks and result.trigger_id == calls[-1]
    _assert_idle(store.persistence.job_state(JOB_ID), next_tick=ticks, trigger_id=calls[-1])
    recovered = fingerprint(store.persistence)
    store.close()

    def run(job):
        for trigger_id in calls:
            job.run_tick(trigger_id=trigger_id)

    assert recovered == _reference(adapter, tmp_path / "reference", run)
    _record(benchmark, persistence_adapter=adapter, workload="workload", domain=DOMAIN,
            crash_at=crash_at, prior_ticks=PRIOR_TICKS, rounds=len(calls),
            restart="reopen store" if adapter != "memory" else "fresh runner",
            timed_region="SimulationJob.run_tick(recover=True)")


@pytest.mark.parametrize("adapter", ADAPTERS)
@pytest.mark.parametrize("batch", BATCH_TICKS, ids=lambda size: f"{size}-ticks")
def test_recover_interrupted_batch(benchmark, tmp_path, adapter, batch):
    """Time ``run_trigger(recover=True)`` of a batch whose worker died halfway.

    The worker dies right after child ``batch // 2 + 1`` committed its advance.
    Recovery finishes that child's reconcile and runs the remaining children.
    """
    store = Store(adapter, tmp_path / "recovered")
    _initialized(store.persistence)
    done = batch // 2
    calls = []

    def setup():
        trigger_id = f"batch-{len(calls)}"
        start = store.persistence.job_state(JOB_ID).next_tick
        dying = _job(store.persistence, CrashingJob, crash_at="after-advance-commit",
                     crash_on_tick=done + 1)
        with pytest.raises(WorkerDied):
            dying.run_trigger(trigger_id=trigger_id, ticks=batch)
        state = store.persistence.job_state(JOB_ID)
        assert state.active_batch_trigger_id == trigger_id
        assert state.active_batch_completed_ticks == done
        assert state.active_trigger_id == f"{trigger_id}:tick:{done + 1}"
        calls.append((trigger_id, start))
        return (_job(store.restart()),), {}

    def recover(job):
        return job.run_trigger(trigger_id=calls[-1][0], recover=True)

    result = benchmark.pedantic(recover, setup=setup, rounds=ROUNDS, iterations=1)
    assert calls
    trigger_id, start = calls[-1]
    assert (result.trigger_id, result.completed_ticks) == (trigger_id, batch)
    assert (result.start_tick, result.end_tick) == (start, start + batch)
    state = store.persistence.job_state(JOB_ID)
    assert state.status == "ready" and state.active_batch_trigger_id is None
    assert state.next_tick == PRIOR_TICKS + batch * len(calls)
    assert [item.trigger_id for item in state.completed_batch_triggers] == [
        item for item, _ in calls]
    recovered = fingerprint(store.persistence)
    store.close()

    def run(job):
        for item, _ in calls:
            job.run_trigger(trigger_id=item, ticks=batch)

    assert recovered == _reference(adapter, tmp_path / "reference", run)
    _record(benchmark, persistence_adapter=adapter, workload="workload", domain=DOMAIN,
            batch_ticks=batch, completed_before_crash=done, crash_at="after-advance-commit",
            rounds=len(calls), timed_region="SimulationJob.run_trigger(recover=True)")


# ------------------------------------------------------------------------ leases

class LeaseRecordingRunner(PersistentJobRunner):
    """``PersistentJobRunner`` that keeps the last lease it claimed."""

    def _claim(self):
        self.lease = super()._claim()
        return self.lease


@pytest.mark.parametrize("runner", ("plain", "leased"))
def test_leased_tick(benchmark, tmp_path, runner):
    """Time one tick run directly or through ``PersistentJobRunner``.

    The leased tick claims the job-scoped writer lease (epoch read and claim) and
    runs through a fenced view; each call must advance the epoch by one.
    """
    with SQLiteIncrementalPersistence(tmp_path / "engine.sqlite3") as persistence:
        job = _initialized(persistence)
        leased = PersistentJobRunner(job, owner_id="worker")
        epoch = persistence.scoped_writer_epoch(JOB_ID)
        calls = count()

        def tick():
            trigger_id = f"tick-{next(calls)}"
            if runner == "plain":
                return job.run_tick(trigger_id=trigger_id)
            return leased.run_tick(trigger_id=trigger_id)

        result = benchmark.pedantic(tick, rounds=ROUNDS, iterations=1)
        ticks = next(calls)
        assert ticks >= 1
        _assert_idle(job.state(), next_tick=PRIOR_TICKS + ticks, trigger_id=f"tick-{ticks - 1}")
        if runner == "leased":
            assert result.owner_id == "worker" and result.epoch == epoch + ticks
            assert persistence.scoped_writer_epoch(JOB_ID) == epoch + ticks
        else:
            assert persistence.scoped_writer_epoch(JOB_ID) == epoch
    _record(benchmark, persistence_adapter="sqlite-incremental", runner=runner,
            prior_ticks=PRIOR_TICKS, rounds=ticks,
            timed_region=("PersistentJobRunner.run_tick" if runner == "leased"
                          else "SimulationJob.run_tick"))


def test_lease_takeover_recovery(benchmark, tmp_path):
    """Time another worker taking over and recovering a dead worker's tick.

    The dead worker held the job's lease and died after its claim, before the
    advance. The setup reopens the store; the timed region is the new worker's
    ``PersistentJobRunner.run_tick(recover=True)``: a new lease, then the recovery.
    The dead worker's lease must be fenced out afterwards.
    """
    store = Store("sqlite-incremental", tmp_path / "recovered")
    _initialized(store.persistence)
    armed = []

    def dying_backend(origin):
        if armed:
            raise WorkerDied("backend never came up")
        return _backend(origin)

    calls = []

    def setup():
        index = len(calls)
        dead = LeaseRecordingRunner(
            _job(store.persistence, backend_factory=dying_backend), owner_id=f"worker-{index}")
        armed.append(True)
        with pytest.raises(WorkerDied):
            dead.run_tick(trigger_id=f"tick-{index}")
        armed.clear()
        assert store.persistence.job_state(JOB_ID).active_trigger_id == f"tick-{index}"
        calls.append((f"tick-{index}", dead.lease))
        taker = LeaseRecordingRunner(_job(store.restart()), owner_id=f"worker-{index + 1}")
        return (taker,), {}

    def take_over(taker):
        return taker.run_tick(trigger_id=calls[-1][0], recover=True)

    result = benchmark.pedantic(take_over, setup=setup, rounds=ROUNDS, iterations=1)
    assert calls
    trigger_id, dead_lease = calls[-1]
    assert result.epoch == dead_lease.epoch + 1 == store.persistence.scoped_writer_epoch(JOB_ID)
    assert result.result.logical_tick == PRIOR_TICKS + len(calls)
    _assert_idle(store.persistence.job_state(JOB_ID), next_tick=PRIOR_TICKS + len(calls),
                 trigger_id=trigger_id)
    stale = FencedEnginePersistence(store.persistence, dead_lease)
    with pytest.raises(StaleWriterError), stale.transaction():
        pass
    recovered = fingerprint(store.persistence)
    store.close()

    def run(job):
        for item, _ in calls:
            job.run_tick(trigger_id=item)

    assert recovered == _reference("sqlite-incremental", tmp_path / "reference", run)
    _record(benchmark, persistence_adapter="sqlite-incremental", crash_at="before-advance",
            prior_ticks=PRIOR_TICKS, rounds=len(calls),
            timed_region="PersistentJobRunner.run_tick(recover=True) by a new owner")
