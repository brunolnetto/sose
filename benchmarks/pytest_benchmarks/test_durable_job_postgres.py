"""Durable jobs on PostgreSQL: leases, takeover and a shared database (#729), opt-in.

PostgreSQL is a network service, so these benchmarks stay out of the local
adapter comparisons of ``test_durable_job_ticks.py`` and
``test_durable_job_orchestration.py``. They run only when
``SOSE_BENCHMARK_POSTGRES_DSN`` names a database in a controlled environment, and
their numbers include the round trips to it. Every test works in its own table
namespaces, created outside the timing and dropped afterwards.

- A tick run directly against one run through ``PersistentJobRunner``, whose
  job-scoped lease PostgreSQL holds in its own table.
- A worker that died after claiming its tick, taken over by another worker on a
  new connection: the new lease must fence the dead one out and the job must end
  equal to one that never crashed.
- A catalog of N jobs in one database, one namespace each: one job's tick beside
  the others, and one tick of every job, run one after another.
"""
from __future__ import annotations

import os
from itertools import count
from uuid import uuid4

import pytest

DSN = os.getenv("SOSE_BENCHMARK_POSTGRES_DSN", "")
if not DSN:
    pytest.skip("opt-in: set SOSE_BENCHMARK_POSTGRES_DSN to a controlled PostgreSQL",
                allow_module_level=True)

import psycopg
from psycopg import sql

from sose.backends.simpy import SimPyBackend
from sose.examples.catalog import builtin_catalog
from sose.jobs.catalog import build_job_catalog_from_config
from sose.jobs.config import SOSECatalogConfig
from sose.jobs.persistent import PersistentJobRunner
from sose.jobs.runner import SimulationJob
from sose.persistence.codec import dumps
from sose.persistence.ownership import FencedEnginePersistence
from sose.persistence.postgres import PostgresPersistence
from sose.persistence.postgres_leases import StaleWriterError

QUICK = os.getenv("SOSE_BENCHMARK_MODE", "full") == "quick"
MODE = "quick" if QUICK else "full"
ROUNDS = 3 if QUICK else 7
JOBS = [1, 4] if QUICK else [1, 4, 16]
PRIOR_TICKS = 2 if QUICK else 5
ADAPTER = "postgres"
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


class Namespaces:
    """Throwaway table namespaces sharing one prefix, dropped together."""

    def __init__(self) -> None:
        self.prefix = f"bj_{uuid4().hex[:10]}"
        self.opened: list[PostgresPersistence] = []

    def open(self, suffix: str = "main") -> PostgresPersistence:
        persistence = PostgresPersistence(DSN, namespace=f"{self.prefix}_{suffix}")
        self.opened.append(persistence)
        return persistence

    def drop(self) -> None:
        for persistence in self.opened:
            persistence.close()
        with psycopg.connect(DSN, autocommit=True) as connection:
            tables = connection.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname = current_schema() "
                "AND tablename LIKE %s", (f"{self.prefix}\\_%",),
            ).fetchall()
            for (table,) in tables:
                connection.execute(sql.SQL("DROP TABLE IF EXISTS {} CASCADE").format(
                    sql.Identifier(table)))


@pytest.fixture
def namespaces():
    spaces = Namespaces()
    try:
        yield spaces
    finally:
        spaces.drop()


def _job(persistence, backend_factory=_backend) -> SimulationJob:
    return SimulationJob(job_id=JOB_ID, definition=DEFINITION, persistence=persistence,
                         backend_factory=backend_factory)


def _initialized(persistence) -> SimulationJob:
    job = _job(persistence)
    job.initialize({}, workload=WORKLOAD)
    for tick in range(PRIOR_TICKS):
        job.run_tick(trigger_id=f"prior-{tick}")
    return job


def fingerprint(persistence) -> tuple:
    position = persistence.simulation_position(owner_id=JOB_ID)
    return (
        position.logical_tick, position.logical_time,
        sorted(dumps(item) for item in persistence.entities()),
        sorted(dumps(item) for item in persistence.events()),
    )


def _record(benchmark, **values) -> None:
    benchmark.extra_info.update({"benchmark_mode": MODE, "persistence_adapter": ADAPTER,
                                 **values})


def _assert_idle(state, *, next_tick: int, trigger_id: str) -> None:
    assert state.status == "ready" and state.phase == "idle"
    assert state.active_trigger_id is None and state.active_batch_trigger_id is None
    assert state.next_tick == next_tick and state.last_error is None
    assert state.last_completed_trigger_id == trigger_id


@pytest.mark.parametrize("runner", ("plain", "leased"))
def test_postgres_leased_tick(benchmark, namespaces, runner):
    """Time one tick run directly or through ``PersistentJobRunner`` on PostgreSQL."""
    persistence = namespaces.open()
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
    expected_epoch = epoch + (ticks if runner == "leased" else 0)
    assert persistence.scoped_writer_epoch(JOB_ID) == expected_epoch
    if runner == "leased":
        assert result.owner_id == "worker" and result.epoch == expected_epoch
    _record(benchmark, runner=runner, prior_ticks=PRIOR_TICKS, rounds=ticks,
            timed_region=("PersistentJobRunner.run_tick" if runner == "leased"
                          else "SimulationJob.run_tick"))


class LeaseRecordingRunner(PersistentJobRunner):
    """``PersistentJobRunner`` that keeps the last lease it claimed."""

    def _claim(self):
        self.lease = super()._claim()
        return self.lease


def test_postgres_lease_takeover_recovery(benchmark, namespaces):
    """Time a new worker's leased ``run_tick(recover=True)`` of a dead worker's tick.

    The dead worker claimed the tick and died before the advance. The new worker
    opens its own connection in the setup.
    """
    store = [namespaces.open()]
    _initialized(store[0])
    armed = []

    def dying_backend(origin):
        if armed:
            raise WorkerDied("backend never came up")
        return _backend(origin)

    calls = []

    def setup():
        index = len(calls)
        dead = LeaseRecordingRunner(_job(store[-1], dying_backend), owner_id=f"worker-{index}")
        armed.append(True)
        with pytest.raises(WorkerDied):
            dead.run_tick(trigger_id=f"tick-{index}")
        armed.clear()
        assert store[-1].job_state(JOB_ID).active_trigger_id == f"tick-{index}"
        calls.append((f"tick-{index}", dead.lease))
        store.append(namespaces.open())  # the new worker's own connection
        return (LeaseRecordingRunner(_job(store[-1]), owner_id=f"worker-{index + 1}"),), {}

    def take_over(taker):
        return taker.run_tick(trigger_id=calls[-1][0], recover=True)

    result = benchmark.pedantic(take_over, setup=setup, rounds=ROUNDS, iterations=1)
    assert calls
    trigger_id, dead_lease = calls[-1]
    persistence = store[-1]
    assert result.epoch == dead_lease.epoch + 1 == persistence.scoped_writer_epoch(JOB_ID)
    _assert_idle(persistence.job_state(JOB_ID), next_tick=PRIOR_TICKS + len(calls),
                 trigger_id=trigger_id)
    stale = FencedEnginePersistence(persistence, dead_lease)
    with pytest.raises(StaleWriterError), stale.transaction():
        pass
    reference = namespaces.open("reference")
    job = _initialized(reference)
    for item, _ in calls:
        job.run_tick(trigger_id=item)
    assert fingerprint(persistence) == fingerprint(reference)
    _record(benchmark, crash_at="before-advance", prior_ticks=PRIOR_TICKS, rounds=len(calls),
            timed_region="PersistentJobRunner.run_tick(recover=True) by a new owner")


@pytest.mark.parametrize("jobs", JOBS, ids=lambda size: f"{size}-jobs")
@pytest.mark.parametrize("target", ("one-job", "every-job"))
def test_postgres_catalog_tick(benchmark, namespaces, tmp_path, jobs, target):
    """Time one job's tick, or every job's, in a catalog sharing one database."""
    config = SOSECatalogConfig.model_validate({
        "engine_store": {"adapter": "postgres", "options": {"dsn": DSN}},
        "jobs": [{"id": f"job-{index:03d}", "domain": {"name": DOMAIN, "workload": WORKLOAD},
                  "engine_namespace": f"{namespaces.prefix}_{index:03d}"}
                 for index in range(jobs)],
    })
    catalog = build_job_catalog_from_config(config, base_dir=tmp_path)
    try:
        members = catalog.jobs()
        for job in members:
            for tick in range(PRIOR_TICKS):
                job.run_tick(trigger_id=f"prior-{tick}")
        first, others = members[0], members[1:]
        before = {job.job_id: job.state() for job in others}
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
        last = f"tick-{ticks - 1}"
        _assert_idle(first.state(), next_tick=PRIOR_TICKS + ticks, trigger_id=last)
        for job in others:
            if target == "one-job":
                assert job.state() == before[job.job_id]
            else:
                _assert_idle(job.state(), next_tick=PRIOR_TICKS + ticks, trigger_id=last)
            assert {event.owner_id for event in job.persistence.events()} == {job.job_id}
    finally:
        catalog.close()
    _record(benchmark, layout="namespace-per-job", jobs=jobs, target=target,
            prior_ticks=PRIOR_TICKS, rounds=ticks,
            ticks_per_round=1 if target == "one-job" else jobs,
            timed_region="SimulationJob.run_tick" + (" for every job" if target != "one-job"
                                                     else ""))
