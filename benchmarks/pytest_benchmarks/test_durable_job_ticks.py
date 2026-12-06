"""Durable simulation jobs: initialization, tick and trigger costs (#729).

``SimulationJob`` advances a simulation one durable tick at a time. These
benchmarks time it on the in-memory and the SQLite incremental adapters with the
SimPy backend:

- runtime initialization: ``build_job_from_config`` on a fresh store (storage
  plan, store creation and schema, seeding), ``initialize`` alone on an open store,
  and reopening a store whose job already ran (the idempotent initialize);
- the same number of ticks run as ``run_tick`` calls, as one ``run_trigger``
  batch or as one-tick ``run_trigger`` calls, from a fresh initialized store each
  round; the three must reach the same durable simulation;
- one phase of ``run_tick`` at a time (retry flush, claim, advance, reconcile,
  checkpoint, domain warehouse flush, sink flush), driven by the runner's own phase
  methods in ``run_tick``'s order. The ticks before and after the timed phase run
  outside the timing, and the stepped job must end equal to one run by ``run_tick``;
- a one-tick trigger, new or replayed, as the job's completed-trigger history grows.

Two workloads: tutorial_job in workload mode (Poisson arrivals, about six cases
per tick, with an in-process analytical sink) and warehouse_fulfillment with a
domain warehouse and the same sink. The sink keeps its batches in memory, so no
I/O of a remote or file sink is mixed in. Every benchmark records its adapter,
workload, cardinalities and timed region in ``extra_info``.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import timedelta
from itertools import count
from pathlib import Path

import pytest

from sose.backends.simpy import SimPyBackend
from sose.domain.sqlite import SQLiteDomainWarehouse
from sose.domain.warehouse import MemoryDomainWarehouse
from sose.examples.catalog import builtin_catalog
from sose.jobs.config import SOSEConfig
from sose.jobs.factory import build_job_from_config
from sose.jobs.runner import SimulationJob
from sose.persistence.codec import dumps
from sose.persistence.memory import MemoryPersistence
from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence
from sose.sinks.base import SinkBinding

QUICK = os.getenv("SOSE_BENCHMARK_MODE", "full") == "quick"
MODE = "quick" if QUICK else "full"
ROUNDS = 3 if QUICK else 7
TICKS = [1, 5] if QUICK else [1, 10, 25]
HISTORY = [1, 10] if QUICK else [1, 100, 500]
PRIOR_TICKS = 2 if QUICK else 10
ADAPTERS = ("memory", "sqlite-incremental")
JOB_ID = "benchmark-durable-job"
CATALOG = builtin_catalog()
WORKLOAD = {
    "arrival": {"kind": "poisson", "rate": 6.0},
    "horizon": {"max_cases": 1_000_000},
}
PROFILES = {
    # domain, workload, domain warehouse
    "workload": ("tutorial_job", WORKLOAD, False),
    "warehouse": ("warehouse_fulfillment", None, True),
}
PHASES = (
    "retry-flush", "claim", "advance", "reconcile", "checkpoint", "warehouse", "sink",
)


def _backend(origin):
    return SimPyBackend(origin=origin)


class RecordingSink:
    """An in-process analytical sink, idempotent by ``batch_id``."""

    def __init__(self) -> None:
        self.batches: dict[str, int] = {}

    def publish(self, batch) -> None:
        self.batches.setdefault(batch.batch_id, len(batch.events))


@dataclass
class Harness:
    """One job on one store, plus everything opened for it."""

    job: SimulationJob
    sink: RecordingSink
    closers: list = field(default_factory=list)

    def close(self) -> None:
        for close in self.closers:
            close()


def _open(adapter: str, directory: Path, profile: str, **job_options) -> Harness:
    domain, workload, with_warehouse = PROFILES[profile]
    directory.mkdir(parents=True, exist_ok=True)
    if adapter == "memory":
        persistence = MemoryPersistence()
        warehouse = MemoryDomainWarehouse() if with_warehouse else None
    else:
        persistence = SQLiteIncrementalPersistence(directory / "engine.sqlite3")
        warehouse = SQLiteDomainWarehouse(directory / "domain.sqlite3") if with_warehouse else None
    sink = RecordingSink()
    job = SimulationJob(
        job_id=JOB_ID, definition=CATALOG.get(domain), persistence=persistence,
        backend_factory=_backend, sink_bindings=(SinkBinding("recording", sink),),
        domain_warehouse=warehouse, **job_options,
    )
    job.initialize({}, workload=workload)
    return Harness(job, sink, [job.close])


def fingerprint(harness: Harness) -> tuple:
    """The durable simulation a job reached, independent of how it was triggered."""
    job = harness.job
    position = job.persistence.simulation_position(owner_id=job.job_id)
    stores = [job.persistence] + ([job.domain_warehouse] if job.domain_warehouse else [])
    return (
        position.logical_tick, position.logical_time,
        sorted(dumps(item) for store in stores for item in store.entities()),
        sorted(dumps(item) for item in job.persistence.events()),
        sorted(harness.sink.batches.items()),
    )


def _record(benchmark, **values) -> None:
    benchmark.extra_info.update({"benchmark_mode": MODE, **values})


def _assert_idle(state, *, next_tick: int, trigger_id: str) -> None:
    assert state.status == "ready" and state.phase == "idle"
    assert state.active_trigger_id is None and state.active_batch_trigger_id is None
    assert state.next_tick == next_tick
    assert state.last_completed_trigger_id == trigger_id


# ---------------------------------------------------------------- initialization

def _sose_config(directory: Path, profile: str) -> SOSEConfig:
    domain, workload, with_warehouse = PROFILES[profile]
    payload = {
        "domain": {"name": domain, "parameters": {}, "workload": workload},
        "engine_store": {"adapter": "sqlite_incremental",
                         "options": {"path": str(directory / "engine.sqlite3")}},
        "job": {"id": JOB_ID},
    }
    if with_warehouse:
        payload["domain_store"] = {"adapter": "sqlite",
                                   "options": {"path": str(directory / "domain.sqlite3")}}
    return SOSEConfig.model_validate(payload)


def _assert_fresh(job: SimulationJob, profile: str) -> None:
    state = job.state()
    assert state.initialized and state.status == "ready" and state.phase == "idle"
    assert state.next_tick == 0 and state.run_count == 0
    assert job.persistence.simulation_position(owner_id=job.job_id) is None
    stores = [job.persistence] + ([job.domain_warehouse] if job.domain_warehouse else [])
    if PROFILES[profile][1] is not None:
        # Workload mode stores its seeded spec; cases arrive from the first tick on.
        assert state.workload_json is not None and not job.persistence.entities()
    else:
        assert any(store.entities() for store in stores)  # the seed committed its entities


@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize("path", ("from-config", "initialize", "reopen"))
def test_job_runtime_initialization(benchmark, tmp_path, profile, path):
    """Time bringing a job to its first trigger.

    ``from-config`` builds it from a ``SOSEConfig`` in a fresh directory each round:
    storage plan, SQLite stores and schema, ``SimulationJob`` and ``initialize``
    with the domain seed. ``initialize`` times ``initialize`` alone on a fresh
    in-memory store opened in the setup. ``reopen`` builds it from the same
    configuration over stores where the job already ran ``PRIOR_TICKS`` ticks:
    initialize must return the existing checkpoint and write nothing.
    """
    rounds = count()
    opened: list[SimulationJob] = []
    config = _sose_config(tmp_path / "existing", profile)
    if path == "reopen":
        (tmp_path / "existing").mkdir()
        existing = build_job_from_config(config, base_dir=tmp_path)
        for tick in range(PRIOR_TICKS):
            existing.run_tick(trigger_id=f"prior-{tick}")
        before = existing.state()
        existing.close()

    def setup():
        for job in opened:
            job.close()
        opened.clear()
        directory = tmp_path / f"round-{next(rounds)}"
        directory.mkdir()
        if path == "from-config":
            return (_sose_config(directory, profile),), {"base_dir": directory}
        if path == "reopen":
            return (config,), {"base_dir": tmp_path}
        harness_job = SimulationJob(
            job_id=JOB_ID, definition=CATALOG.get(PROFILES[profile][0]),
            persistence=MemoryPersistence(), backend_factory=_backend,
            domain_warehouse=MemoryDomainWarehouse() if PROFILES[profile][2] else None,
        )
        return (harness_job,), {}

    def target(subject, **kwargs):
        if path == "initialize":
            subject.initialize({}, workload=PROFILES[profile][1])
            opened.append(subject)
            return subject
        job = build_job_from_config(subject, **kwargs)
        opened.append(job)
        return job

    job = benchmark.pedantic(target, setup=setup, rounds=ROUNDS, iterations=1)
    calls = next(rounds)
    assert calls >= 1
    if path == "reopen":
        assert job.state() == before
        assert job.persistence.simulation_position(owner_id=JOB_ID).logical_tick == PRIOR_TICKS
    else:
        _assert_fresh(job, profile)
    for opened_job in opened:
        opened_job.close()
    _record(
        benchmark, persistence_adapter="memory" if path == "initialize" else "sqlite-incremental",
        workload=profile, domain=PROFILES[profile][0], initialization=path, rounds=calls,
        prior_ticks=PRIOR_TICKS if path == "reopen" else 0,
        timed_region=("SimulationJob.initialize" if path == "initialize"
                      else "jobs.factory.build_job_from_config"),
    )


# ------------------------------------------------------- run_tick versus run_trigger

def _run_ticks(job: SimulationJob, style: str, ticks: int) -> None:
    if style == "run_tick":
        for tick in range(ticks):
            job.run_tick(trigger_id=f"tick-{tick}")
    elif style == "run_trigger-batch":
        job.run_trigger(trigger_id="batch", ticks=ticks)
    else:
        for tick in range(ticks):
            job.run_trigger(trigger_id=f"single-{tick}", ticks=1)


_REFERENCE: dict[tuple, tuple] = {}


def _reference(adapter: str, directory: Path, ticks: int) -> tuple:
    """The simulation ``ticks`` ``run_tick`` calls reach, computed once per size."""
    key = (adapter, ticks)
    if key not in _REFERENCE:
        harness = _open(adapter, directory, "workload", max_ticks_per_trigger=max(TICKS))
        _run_ticks(harness.job, "run_tick", ticks)
        _REFERENCE[key] = fingerprint(harness)
        harness.close()
    return _REFERENCE[key]


@pytest.mark.parametrize("adapter", ADAPTERS)
@pytest.mark.parametrize("ticks", TICKS, ids=lambda size: f"{size}-ticks")
@pytest.mark.parametrize("style", ("run_tick", "run_trigger-batch", "run_trigger-single"))
def test_ticks_by_trigger_style(benchmark, tmp_path, adapter, ticks, style):
    """Time ``ticks`` ticks of the workload job run in one of three styles.

    Every round starts from a freshly initialized store opened in the setup, so
    the rounds time the same simulated interval. The three styles must commit the
    same entities, events, simulation position and sink batches.
    """
    rounds = count()
    harnesses: list[Harness] = []

    def setup():
        for harness in harnesses:
            harness.close()
        harness = _open(adapter, tmp_path / f"round-{next(rounds)}", "workload",
                        max_ticks_per_trigger=max(TICKS))
        harnesses.append(harness)
        return (harness.job, style, ticks), {}

    benchmark.pedantic(_run_ticks, setup=setup, rounds=ROUNDS, iterations=1)
    calls = next(rounds)
    assert calls >= 1
    harness = harnesses[-1]
    state = harness.job.state()
    assert state.next_tick == state.run_count == ticks
    assert state.status == "ready" and state.active_batch_trigger_id is None
    expected_batches = {"run_tick": 0, "run_trigger-batch": 1}.get(style, ticks)
    assert len(state.completed_batch_triggers) == expected_batches
    assert fingerprint(harness) == _reference(adapter, tmp_path / "reference", ticks)
    events = len(harness.job.persistence.events())
    harness.close()
    _record(
        benchmark, persistence_adapter=adapter, workload="workload", domain="tutorial_job",
        ticks=ticks, trigger_style=style, rounds=calls, events_committed=events,
        timed_region=f"SimulationJob.{style.split('-')[0]} x{ticks if style != 'run_trigger-batch' else 1}",
    )


# ------------------------------------------------------------- phases of run_tick

class TickStepper:
    """Runs ``run_tick``'s phases one at a time, with the runner's own methods.

    The order and the arguments are those of ``SimulationJob.run_tick``; the
    benchmark checks the result against a job advanced by ``run_tick`` itself.
    """

    def __init__(self, job: SimulationJob) -> None:
        self.job = job
        self.ticks = count()
        self.pending: list[str] = []
        self.flushed: dict[str, int] = {"warehouse": 0, "sink": 0}

    def begin(self) -> str:
        self.trigger_id = f"tick-{next(self.ticks)}"
        self.pending = list(PHASES)
        return self.trigger_id

    def run(self, phase: str):
        assert self.pending[0] == phase
        self.pending.pop(0)
        return getattr(self, "_" + phase.replace("-", "_"))()

    def run_until(self, phase: str | None) -> None:
        while self.pending and self.pending[0] != phase:
            self.run(self.pending[0])

    def _retry_flush(self):
        self.state = self.job._initialized_state()
        self.job.flush_domain_warehouse()
        self.job.flush_sinks()

    def _claim(self):
        claimed = self.job._claim_tick(
            state=self.state, effective_trigger_id=self.trigger_id,
            triggered_at=None, recover=False,
        )
        self.claimed = claimed
        self.config = self.job.definition.config_model.model_validate_json(claimed.config_json)

    def _advance(self):
        self.runtime = self.job._execute_tick_phase(
            config=self.config, claimed=self.claimed, effective_trigger_id=self.trigger_id,
        )

    def _reconcile(self):
        running, context, engine, backend, run_until = self.runtime
        self.job._run_reconcile_tick(
            running=running, context=context, engine=engine, backend=backend,
            config=self.config, run_until=run_until,
        )

    def _checkpoint(self):
        self.completed = self.job._persist_completed_tick(
            running=self.runtime[0], effective_trigger_id=self.trigger_id,
        )

    def _warehouse(self):
        self.flushed["warehouse"] += self.job.flush_domain_warehouse()

    def _sink(self):
        self.flushed["sink"] += sum(1 for _, delivery in self.job.flush_sinks() if delivery)
        assert not self.job.pending_sink_deliveries()  # the recording sink never fails


PHASE_CASES = [
    (profile, phase) for profile in PROFILES for phase in PHASES
    if not (profile == "workload" and phase == "warehouse")  # workload mode has none
]


@pytest.mark.parametrize("adapter", ADAPTERS)
@pytest.mark.parametrize(("profile", "phase"), PHASE_CASES,
                         ids=[f"{profile}-{phase}" for profile, phase in PHASE_CASES])
def test_tick_phase(benchmark, tmp_path, adapter, profile, phase):
    """Time one phase of the next tick; the rest of the tick runs untimed.

    Each round's setup finishes the previous tick and runs the new tick up to
    ``phase``, so every round times the phase of a different, real tick. The job
    first runs ``PRIOR_TICKS`` ticks so the timed ticks are past the bootstrap.
    """
    harness = _open(adapter, tmp_path / "stepped", profile)
    stepper = TickStepper(harness.job)
    for _ in range(PRIOR_TICKS):
        stepper.begin()
        stepper.run_until(None)
    calls = []

    def setup():
        stepper.run_until(None)
        calls.append(stepper.begin())
        stepper.run_until(phase)
        return (phase,), {}

    benchmark.pedantic(stepper.run, setup=setup, rounds=ROUNDS, iterations=1)
    stepper.run_until(None)
    assert calls
    ticks = PRIOR_TICKS + len(calls)
    _assert_idle(harness.job.state(), next_tick=ticks, trigger_id=calls[-1])
    assert stepper.completed.run_count == ticks
    reference = _open(adapter, tmp_path / "reference", profile)
    for tick in range(ticks):
        reference.job.run_tick(trigger_id=f"tick-{tick}")
    assert fingerprint(harness) == fingerprint(reference)
    reference.close()
    harness.close()
    _record(
        benchmark, persistence_adapter=adapter, workload=profile,
        domain=PROFILES[profile][0], phase=phase, prior_ticks=PRIOR_TICKS, rounds=len(calls),
        warehouse_mutations_flushed=stepper.flushed["warehouse"],
        sink_deliveries=stepper.flushed["sink"],
        timed_region=f"SimulationJob.run_tick phase {phase}",
    )


# --------------------------------------------------- completed-trigger history

@pytest.mark.parametrize("adapter", ADAPTERS)
@pytest.mark.parametrize("history", HISTORY, ids=lambda size: f"{size}-completed")
@pytest.mark.parametrize("replay", (False, True), ids=("new-trigger", "replay-completed"))
def test_trigger_by_completed_history(benchmark, tmp_path, adapter, history, replay):
    """Time a one-tick ``run_trigger`` after ``history`` completed triggers.

    The job state keeps every completed batch trigger (``completed_batch_triggers``)
    and every save writes it again. ``new-trigger`` runs the next trigger each
    round; ``replay-completed`` re-runs the last completed one, which must return
    its recorded result and write nothing. The canonical tutorial_job is used: its
    case completes in the first ticks, so later ticks are cheap and the cost left
    is the orchestration's.
    """
    domain = "tutorial_job"
    if adapter == "memory":
        persistence = MemoryPersistence()
    else:
        persistence = SQLiteIncrementalPersistence(tmp_path / "engine.sqlite3")
    job = SimulationJob(job_id=JOB_ID, definition=CATALOG.get(domain),
                        persistence=persistence, backend_factory=_backend)
    job.initialize({"complete_after": timedelta(hours=1)})
    completed = [job.run_trigger(trigger_id=f"trigger-{index}") for index in range(history)]
    before = job.state()
    assert len(before.completed_batch_triggers) == history
    triggers = count(history)
    calls = []

    def setup():
        trigger_id = completed[-1].trigger_id if replay else f"trigger-{next(triggers)}"
        calls.append(trigger_id)
        return (), {"trigger_id": trigger_id}

    result = benchmark.pedantic(job.run_trigger, setup=setup, rounds=ROUNDS, iterations=1)
    state = job.state()
    assert calls
    if replay:
        assert result == completed[-1]
        assert state == before
    else:
        assert result.trigger_id == calls[-1] and result.completed_ticks == 1
        assert result.end_tick == state.next_tick == before.next_tick + len(calls)
        assert len(state.completed_batch_triggers) == len(before.completed_batch_triggers) + len(calls)
    assert state.status == "ready" and state.active_batch_trigger_id is None
    job.close()
    _record(
        benchmark, persistence_adapter=adapter, workload="canonical", domain=domain,
        completed_triggers=len(before.completed_batch_triggers), replay=replay,
        rounds=len(calls), timed_region="SimulationJob.run_trigger(ticks=1)",
    )
