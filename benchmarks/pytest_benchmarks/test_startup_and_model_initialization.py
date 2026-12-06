"""Startup, configuration and model initialization (#730).

Workloads and timed regions:

- cold start: a fresh interpreter that imports the stable API, the job factory,
  or the example catalog (and builds it), against a bare interpreter start. Timed:
  the whole subprocess. The bare start is the floor to subtract;
- configuration: ``SOSEConfig.model_validate`` of a job payload with a workload
  and sinks, and ``load_sose_config`` of the same payload from a TOML file. The
  parsed configurations must be equal;
- the domain catalog: ``builtin_catalog()`` with its modules already imported;
- model initialization, for every domain of the catalog (three in quick mode):
  ``SimulationJob.initialize`` on a fresh memory store (job object built in
  ``pedantic(setup=...)``), and the runtime the runner builds again at every tick:
  the domain's ``build_runtime`` plus ``rebuild_backend`` on the initialized store.
  A second ``initialize`` must leave the job state unchanged, the runtime must
  belong to the job and the rebuild must restore every durable scheduled work.

Runtime initialization of a job on a fresh SQLite store, and reopening it, are
timed by the durable job benchmarks (#729); they are not repeated here. Each
benchmark records its mode, adapter, cardinalities and timed region in
``extra_info``; pytest-benchmark adds the commit SHA and the machine.
"""
from __future__ import annotations

import os
import subprocess
import sys

import pytest

from sose.backends.simpy import SimPyBackend
from sose.examples.catalog import builtin_catalog
from sose.jobs.config import SOSEConfig, load_sose_config
from sose.jobs.runner import SimulationJob
from sose.persistence.memory import MemoryPersistence

QUICK = os.getenv("SOSE_BENCHMARK_MODE", "full") == "quick"
MODE = "quick" if QUICK else "full"
ROUNDS = 1 if QUICK else 5
JOB_ID = "benchmark-initialization"
CATALOG = builtin_catalog()
DOMAINS = ("tutorial_job", "p2p", "transit") if QUICK else CATALOG.names()
MARKER = "sose-ready"
COLD_STARTS = {
    "interpreter": "pass",
    "api": "import sose.api",
    "job-factory": "import sose.jobs.factory",
    "catalog": "from sose.examples.catalog import builtin_catalog; builtin_catalog()",
}
CONFIG = {
    "domain": {
        "name": "tutorial_job",
        "parameters": {"random_seed": 730, "auto_complete": True},
        "workload": {
            "arrival": {"kind": "poisson", "rate": 6.0},
            "horizon": {"max_cases": 10_000, "until": "P7D"},
            "attributes": {
                "priority": {"kind": "categorical", "weights": {"high": 1.0, "low": 3.0}},
                "effort": {"kind": "uniform", "low": 1.0, "high": 5.0},
            },
        },
    },
    "engine_store": {"adapter": "sqlite_incremental",
                     "options": {"path": "state/engine.sqlite3"}},
    "sinks": [{"name": "events", "adapter": "jsonl", "options": {"path": "out/events.jsonl"}}],
    "runtime": {"backend": "simpy"},
    "job": {"id": JOB_ID, "ticks_per_trigger": 4, "max_ticks_per_trigger": 48},
}
CONFIG_TOML = """\
[domain]
name = "tutorial_job"

[domain.parameters]
random_seed = 730
auto_complete = true

[domain.workload]
arrival = { kind = "poisson", rate = 6.0 }
horizon = { max_cases = 10000, until = "P7D" }

[domain.workload.attributes]
priority = { kind = "categorical", weights = { high = 1.0, low = 3.0 } }
effort = { kind = "uniform", low = 1.0, high = 5.0 }

[engine_store]
adapter = "sqlite_incremental"
options = { path = "state/engine.sqlite3" }

[[sinks]]
name = "events"
adapter = "jsonl"
options = { path = "out/events.jsonl" }

[runtime]
backend = "simpy"

[job]
id = "benchmark-initialization"
ticks_per_trigger = 4
max_ticks_per_trigger = 48
"""


def _backend(origin):
    return SimPyBackend(origin=origin)


def _record(benchmark, **values) -> None:
    benchmark.extra_info.update({"benchmark_mode": MODE, **values})


def _new_job(name: str) -> SimulationJob:
    return SimulationJob(job_id=JOB_ID, definition=CATALOG.get(name),
                         persistence=MemoryPersistence(), backend_factory=_backend)


@pytest.mark.parametrize("name", tuple(COLD_STARTS))
def test_cold_start(benchmark, name):
    code = f"{COLD_STARTS[name]}; print({MARKER!r})"
    calls = []

    def run():
        calls.append(subprocess.run([sys.executable, "-c", code], capture_output=True,
                                    text=True, check=False, timeout=120))

    benchmark.pedantic(run, rounds=ROUNDS, iterations=1)
    assert calls
    for result in calls:
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == MARKER
    _record(benchmark, statement=COLD_STARTS[name], interpreter=sys.version.split()[0],
            timed_region="fresh interpreter: start, import, exit")


@pytest.mark.parametrize("source", ("mapping", "toml-file"))
def test_config_parsing(benchmark, source, tmp_path):
    path = tmp_path / "sose.toml"
    path.write_text(CONFIG_TOML, encoding="utf-8")
    expected = SOSEConfig.model_validate(CONFIG)
    calls = []

    def run():
        if source == "mapping":
            calls.append((SOSEConfig.model_validate(CONFIG), None))
        else:
            calls.append(load_sose_config(path))

    benchmark.pedantic(run, rounds=ROUNDS, iterations=1)
    assert calls
    for config, base_dir in calls:
        assert config == expected
        assert config.domain.workload is not None and config.domain.workload.seed is None
        assert base_dir in (None, tmp_path.resolve())
    _record(benchmark, source=source, sinks=len(expected.sinks),
            workload_attributes=len(expected.domain.workload.attributes),
            timed_region="validate one job configuration")


def test_domain_catalog(benchmark):
    calls = []

    def run():
        calls.append(builtin_catalog())

    benchmark.pedantic(run, rounds=ROUNDS, iterations=1)
    assert calls
    for catalog in calls:
        assert catalog.names() == CATALOG.names()
    _record(benchmark, domains=len(CATALOG.names()),
            timed_region="builtin_catalog() with its modules imported")


@pytest.mark.parametrize("name", DOMAINS)
def test_job_initialize(benchmark, name):
    jobs = []

    def setup():
        jobs.append(_new_job(name))
        return (jobs[-1],), {}

    benchmark.pedantic(lambda job: job.initialize({}), setup=setup, rounds=ROUNDS, iterations=1)
    assert jobs
    for job in jobs:
        state = job.persistence.job_state(JOB_ID)
        assert state.initialized and state.next_tick == 0 and state.domain_name == name
        assert job.initialize({}) == state
        assert job.persistence.job_state(JOB_ID) == state
    persistence = jobs[-1].persistence
    _record(benchmark, adapter="memory", domain=name, entities=len(persistence.entities()),
            scheduled_work=len(persistence.scheduled_work()),
            timed_region="SimulationJob.initialize on a fresh store")


@pytest.mark.parametrize("name", DOMAINS)
def test_runtime_build(benchmark, name):
    job = _new_job(name)
    state = job.initialize({})
    definition = CATALOG.get(name)
    config = definition.config_model.model_validate_json(state.config_json)
    pending = len(job.persistence.scheduled_work())
    calls = []

    def run():
        _, engine = definition.build_runtime(job.persistence, config, state.logical_time,
                                             state.next_tick, owner_id=JOB_ID)
        backend = _backend(state.logical_time)
        calls.append((engine, engine.rebuild_backend(backend)))

    benchmark.pedantic(run, rounds=ROUNDS, iterations=1)
    assert calls
    for engine, rebuilt in calls:
        assert engine.owner_id == JOB_ID
        assert engine.context.clock.now == state.logical_time
        assert rebuilt == pending
    assert job.persistence.job_state(JOB_ID) == state
    _record(benchmark, adapter="memory", domain=name, scheduled_work=pending,
            entities=len(job.persistence.entities()),
            timed_region="domain build_runtime plus SimPy rebuild_backend")
