"""Long horizons: growth of events, decisions and deliveries, checkpoints (#730).

One durable ``SimulationJob`` of ``tutorial_job`` in workload mode (Poisson
arrivals at six per one-hour tick, a sampled start/cancel decision at admission,
a categorical and a uniform attribute per case, a completion two hours later)
runs for H ticks with a fixed seed. Two profiles run the same workload: the
engine alone, and the engine plus an in-process analytical sink (the outbox
prepares and delivers one batch per tick). Both must reach the same engine state.

Workloads and timed regions:

- the whole horizon: H ``run_tick`` calls from a freshly initialized job (built
  in ``pedantic(setup=...)``), on the memory and SQLite incremental adapters. The
  cost of each tick is also kept: the mean of the first and the last tenth of the
  ticks go to ``extra_info`` with the event, decision, delivery and entity counts
  the horizon reached, and the size of the SQLite file;
- the next tick after H ticks: the SQLite checkpoint written once per H is copied
  and reopened per round outside the timing; timed: one ``run_tick``;
- resuming from that checkpoint: timed: open the copied store, build the job and
  ``initialize`` it again (idempotent), as a restarted worker does.

Semantic assertions: the logical tick reached; every arrived case decided; one
event per arrival, decision and completion; exactly one pending completion per
running case, due later (scheduled work does not leak over the horizon); the sink
delivered every event once, in order; the same engine state on both adapters and
both profiles; and a job resumed from a checkpoint plus one tick equals the job
that ran H + 1 ticks without stopping (restart equivalence).

Not applicable: no persistence adapter compacts its history (the JSONL journal
and the event log only grow), so there is no compaction to time; the history
size is recorded instead. A domain warehouse is not part of the mixed profile:
workload mode does not support one yet.
"""
from __future__ import annotations

import os
import shutil
import time
from collections import Counter
from dataclasses import dataclass, field
from functools import cache
from itertools import count
from pathlib import Path

import pytest

from sose.backends.simpy import SimPyBackend
from sose.examples.catalog import builtin_catalog
from sose.examples.tutorial_job.workload import CASE_TYPE
from sose.jobs.runner import SimulationJob
from sose.persistence.codec import dumps
from sose.persistence.memory import MemoryPersistence
from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence
from sose.sinks.base import SinkBinding

QUICK = os.getenv("SOSE_BENCHMARK_MODE", "full") == "quick"
MODE = "quick" if QUICK else "full"
ROUNDS = 1 if QUICK else 3
HORIZONS = (4, 12) if QUICK else (24, 96, 168)
ADAPTERS = ("memory", "sqlite-incremental")
PROFILES = ("engine-only", "with-sink")
DOMAIN = "tutorial_job"
JOB_ID = "benchmark-long-horizon"
SEED = 730
CATALOG = builtin_catalog()
WORKLOAD = {
    "arrival": {"kind": "poisson", "rate": 6.0},
    "horizon": {"max_cases": 1_000_000},
    "attributes": {
        "priority": {"kind": "categorical", "weights": {"high": 1.0, "low": 3.0}},
        "effort": {"kind": "uniform", "low": 1.0, "high": 5.0},
    },
}
_DIRECTORIES = count()


class RecordingSink:
    """An in-process analytical sink that keeps the event ids it received."""

    def __init__(self) -> None:
        self.batches: dict[str, tuple[str, ...]] = {}

    def publish(self, batch) -> None:
        self.batches.setdefault(batch.batch_id, tuple(event.event_id for event in batch.events))

    def event_ids(self) -> list[str]:
        return [event_id for ids in self.batches.values() for event_id in ids]


@dataclass
class Harness:
    job: SimulationJob
    sink: RecordingSink | None
    path: Path | None = None
    tick_seconds: list[float] = field(default_factory=list)

    @property
    def persistence(self):
        return self.job.persistence


def _backend(origin):
    return SimPyBackend(origin=origin)


def _open(adapter: str, profile: str, path: Path | None) -> Harness:
    persistence = MemoryPersistence() if adapter == "memory" else SQLiteIncrementalPersistence(path)
    sink = RecordingSink() if profile == "with-sink" else None
    job = SimulationJob(
        job_id=JOB_ID, definition=CATALOG.get(DOMAIN), persistence=persistence,
        backend_factory=_backend,
        sink_bindings=(SinkBinding("recording", sink),) if sink is not None else (),
    )
    job.initialize({"random_seed": SEED}, workload=WORKLOAD)
    return Harness(job, sink, path)


def _fresh_path(root: Path, name: str) -> Path:
    directory = root / f"{name}-{next(_DIRECTORIES)}"
    directory.mkdir(parents=True)
    return directory / "engine.sqlite3"


def _run_ticks(harness: Harness, ticks: int) -> Harness:
    for _ in range(ticks):
        started = time.perf_counter()
        harness.job.run_tick()
        harness.tick_seconds.append(time.perf_counter() - started)
    return harness


def fingerprint(persistence) -> tuple:
    """The engine state a job reached: position, entities, events, pending work."""
    position = persistence.simulation_position(owner_id=JOB_ID)
    return (
        position.logical_tick, position.logical_time,
        sorted(dumps(item) for item in persistence.entities()),
        sorted(dumps(item) for item in persistence.events()),
        sorted(dumps(item) for item in persistence.scheduled_work()),
    )


@cache
def _reference(ticks: int) -> tuple:
    """The engine state after ``ticks`` uninterrupted ticks (memory, engine only)."""
    harness = _run_ticks(_open("memory", "engine-only", None), ticks)
    try:
        return fingerprint(harness.persistence)
    finally:
        harness.job.close()


@pytest.fixture(scope="module")
def checkpoints(tmp_path_factory):
    """One SQLite checkpoint per (profile, H), written by an uninterrupted run."""
    root = tmp_path_factory.mktemp("long-horizon-checkpoints")
    paths: dict[tuple[str, int], Path] = {}

    def checkpoint(profile: str, ticks: int) -> Path:
        if (profile, ticks) not in paths:
            harness = _run_ticks(
                _open("sqlite-incremental", profile, _fresh_path(root, "checkpoint")), ticks)
            harness.job.close()
            paths[profile, ticks] = harness.path
        return paths[profile, ticks]

    return checkpoint


def _copy(source: Path, root: Path) -> Path:
    target = _fresh_path(root, "resume")
    for suffix in ("", "-wal", "-shm"):
        if Path(f"{source}{suffix}").exists():
            shutil.copy2(f"{source}{suffix}", f"{target}{suffix}")
    return target


def _assert_horizon(harness: Harness, ticks: int) -> dict[str, object]:
    persistence = harness.persistence
    now = persistence.simulation_position(owner_id=JOB_ID).logical_time
    cases = [entity for entity in persistence.entities() if entity.entity_type == CASE_TYPE]
    states = Counter(case.state for case in cases)
    events = persistence.events()
    assert persistence.simulation_position(owner_id=JOB_ID).logical_tick == ticks
    assert states["pending"] == states["queued"] == 0 and cases
    decided = states["running"] + states["completed"] + states["cancelled"]
    assert len(events) == len(cases) + decided + states["completed"]
    commands = [persistence.command(work.command_id) for work in persistence.scheduled_work()]
    running = sorted(case.id for case in cases if case.state == "running")
    assert sorted(command.entity_id for command in commands) == running
    assert all(command.name == "finish" and command.due_at > now for command in commands)
    metrics = {
        "cases": len(cases), "decisions": decided, "completed": states["completed"],
        "cancelled": states["cancelled"], "running": states["running"], "events": len(events),
        "scheduled_work": len(commands), "entities": len(persistence.entities()),
    }
    if harness.sink is not None:
        delivered = harness.sink.event_ids()
        # Resumed jobs deliver from their durable checkpoint onwards.
        assert delivered == [event.event_id for event in events][len(events) - len(delivered):]
        metrics.update(sink_batches=len(harness.sink.batches), sink_events=len(delivered))
    return metrics


def _tick_profile(seconds: list[float]) -> dict[str, float]:
    tenth = max(1, len(seconds) // 10)
    first = sum(seconds[:tenth]) / tenth * 1e3
    last = sum(seconds[-tenth:]) / tenth * 1e3
    return {"first_tenth_tick_ms": first, "last_tenth_tick_ms": last,
            "last_over_first": last / first}


def _record(benchmark, **values) -> None:
    benchmark.extra_info.update({
        "benchmark_mode": MODE, "domain": DOMAIN, "seed": SEED,
        "arrival_rate_per_tick": WORKLOAD["arrival"]["rate"], **values,
    })


@pytest.mark.parametrize("ticks", HORIZONS)
@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize("adapter", ADAPTERS)
def test_horizon_run(benchmark, adapter, profile, ticks, tmp_path):
    harnesses: list[Harness] = []

    def setup():
        path = None if adapter == "memory" else _fresh_path(tmp_path, "run")
        harnesses.append(_open(adapter, profile, path))
        return (harnesses[-1], ticks), {}

    benchmark.pedantic(_run_ticks, setup=setup, rounds=ROUNDS, iterations=1)
    assert harnesses
    for harness in harnesses:
        assert len(harness.tick_seconds) == ticks
        metrics = _assert_horizon(harness, ticks)
        assert fingerprint(harness.persistence) == _reference(ticks)
        if harness.sink is not None:
            assert metrics["sink_events"] == metrics["events"]
            assert metrics["sink_batches"] <= ticks
        harness.job.close()
    last = harnesses[-1]
    size = last.path.stat().st_size if last.path is not None else None
    _record(benchmark, adapter=adapter, profile=profile, ticks=ticks, sqlite_bytes=size,
            **metrics, **_tick_profile(last.tick_seconds),
            timed_region="H run_tick calls from an initialized job")


@pytest.mark.parametrize("ticks", HORIZONS)
@pytest.mark.parametrize("profile", PROFILES)
def test_next_tick_after_horizon(benchmark, checkpoints, profile, ticks, tmp_path):
    source = checkpoints(profile, ticks)
    harnesses: list[Harness] = []

    def setup():
        harnesses.append(_open("sqlite-incremental", profile, _copy(source, tmp_path)))
        return (harnesses[-1], 1), {}

    benchmark.pedantic(_run_ticks, setup=setup, rounds=ROUNDS, iterations=1)
    assert harnesses
    for harness in harnesses:
        metrics = _assert_horizon(harness, ticks + 1)
        assert fingerprint(harness.persistence) == _reference(ticks + 1)
        if harness.sink is not None:
            assert metrics["sink_batches"] == 1
        harness.job.close()
    _record(benchmark, adapter="sqlite-incremental", profile=profile, ticks=ticks,
            sqlite_bytes=source.stat().st_size, **metrics,
            timed_region="one run_tick after H ticks, store reopened outside the timing")


@pytest.mark.parametrize("ticks", HORIZONS)
def test_resume_from_checkpoint(benchmark, checkpoints, ticks, tmp_path):
    source = checkpoints("with-sink", ticks)
    resumed: list[Harness] = []

    def setup():
        return (_copy(source, tmp_path),), {}

    def resume(path: Path) -> None:
        resumed.append(_open("sqlite-incremental", "with-sink", path))

    benchmark.pedantic(resume, setup=setup, rounds=ROUNDS, iterations=1)
    assert resumed
    for harness in resumed:
        state = harness.persistence.job_state(JOB_ID)
        assert state.next_tick == ticks and state.phase == "idle" and state.status == "ready"
        assert fingerprint(harness.persistence) == _reference(ticks)
        _run_ticks(harness, 1)
        assert fingerprint(harness.persistence) == _reference(ticks + 1)
        harness.job.close()
    _record(benchmark, adapter="sqlite-incremental", profile="with-sink", ticks=ticks,
            sqlite_bytes=source.stat().st_size, logical_time=_reference(ticks)[1].isoformat(),
            timed_region="open the checkpoint store, build the job, initialize again")
