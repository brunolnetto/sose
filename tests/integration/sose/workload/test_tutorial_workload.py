"""#697: workload mode on the tutorial reference (PRD-0007 acceptance criteria)."""
from __future__ import annotations

import os
from datetime import datetime, timedelta
from uuid import uuid4

import pytest

from sose.backends.simpy import SimPyBackend
from sose.core.engine import Engine
from sose.examples.catalog import builtin_catalog
from sose.examples.tutorial_job.workload import CASE_TYPE
from sose.jobs.runner import SimulationJob
from sose.persistence.codec import dumps
from sose.persistence.memory import MemoryPersistence
from sose.workload.driver import CURSOR_TYPE

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
DEFINITION = builtin_catalog().get("tutorial_job")
WORKLOAD = {
    "arrival": {"kind": "poisson", "rate": 6.0},
    "horizon": {"max_cases": 40},
    "attributes": {"priority": {"kind": "categorical", "weights": {"low": 0.7, "high": 0.3}}},
}
TRIGGERS = 12


def _job(store, job_id="wl"):
    return SimulationJob(job_id=job_id, definition=DEFINITION, persistence=store,
                         backend_factory=lambda at: SimPyBackend(origin=at))


def _run(store, *, workload=WORKLOAD, triggers=TRIGGERS, restart=False, job_id="wl"):
    job = _job(store, job_id)
    job.initialize({}, workload=workload)
    for index in range(triggers):
        if restart:
            job = _job(store, job_id)
        job.run_trigger(trigger_id=f"t{index}")
    return job


def _cases(store):
    return sorted((e for e in store.entities() if e.entity_type == CASE_TYPE),
                  key=lambda e: e.attributes["workload_index"])


def _data(store) -> list[str]:
    entities = sorted(store.entities(), key=lambda e: (e.entity_type, e.id))
    events = sorted(store.events(), key=lambda e: e.event_id)
    return [dumps(item) for item in (*entities, *events)]


def _arrivals(store):
    return sorted(
        (e for e in store.events() if e.entity_type == CASE_TYPE and e.payload["trigger"] == "arrive"),
        key=lambda e: e.occurred_at,
    )


def test_a_workload_job_creates_every_case_and_records_each_arrival_at_its_time():
    store = MemoryPersistence()
    _run(store)
    cases = _cases(store)
    assert [c.attributes["workload_index"] for c in cases] == list(range(40))
    assert {c.state for c in cases} == {"completed", "cancelled"}
    arrivals = _arrivals(store)
    assert len(arrivals) == 40
    by_id = {c.id: c for c in cases}
    for event in arrivals:
        case = by_id[event.entity_id]
        assert event.occurred_at == datetime.fromisoformat(case.attributes["arrived_at"])
    times = [e.occurred_at for e in arrivals]
    assert times == sorted(times) and len(set(times)) > 30
    assert {c.attributes["priority"] for c in cases} == {"low", "high"}
    # No canonical tutorial case is seeded in workload mode.
    assert not [e for e in store.entities() if e.entity_type == "tutorial_job"]


def test_the_same_configuration_reproduces_the_same_data_and_ids():
    first, second = MemoryPersistence(), MemoryPersistence()
    _run(first)
    _run(second)
    assert _data(first) == _data(second)


def test_jobs_sharing_a_store_get_distinct_cases_with_the_same_draws():
    store = MemoryPersistence()
    _run(store, job_id="a")
    _run(store, job_id="b")
    cases = _cases(store)
    assert len(cases) == 80 and len({c.id for c in cases}) == 80
    owner_of = {e.entity_id: e.owner_id for e in store.events() if e.entity_type == CASE_TYPE}
    times = {owner: sorted(c.attributes["arrived_at"] for c in cases if owner_of[c.id] == owner)
             for owner in ("a", "b")}
    assert len(times["a"]) == 40 and times["a"] == times["b"]


def test_a_run_restarted_at_every_trigger_equals_a_continuous_run():
    continuous, restarted = MemoryPersistence(), MemoryPersistence()
    _run(continuous)
    _run(restarted, restart=True)
    assert _data(continuous) == _data(restarted)


def test_a_crash_between_top_up_and_tick_advance_recovers_to_the_same_data(monkeypatch):
    continuous = MemoryPersistence()
    _run(continuous)

    store = MemoryPersistence()
    job = _job(store)
    job.initialize({}, workload=WORKLOAD)
    original = Engine.advance_tick
    crashes = {"left": 1}

    def advance_once_crashing(self):
        if self.context.clock.tick == 3 and crashes["left"]:
            crashes["left"] -= 1
            raise RuntimeError("process died after top-up")
        return original(self)

    monkeypatch.setattr(Engine, "advance_tick", advance_once_crashing)
    for index in range(TRIGGERS):
        try:
            job.run_trigger(trigger_id=f"t{index}")
        except RuntimeError as exc:
            assert "process died" in str(exc)
            job = _job(store)
            job.run_trigger(trigger_id=f"t{index}", recover=True)
    assert crashes["left"] == 0
    assert _data(store) == _data(continuous)


def test_changing_tick_step_between_triggers_loses_and_delays_no_arrival():
    store = MemoryPersistence()
    job = _job(store)
    job.initialize({}, workload=WORKLOAD)
    for index, step in enumerate([1, 1, 3, 3, 1, 4, 4, 4]):
        job.update_config({"tick_step": timedelta(hours=step)})
        job.run_trigger(trigger_id=f"t{index}")
    reference = MemoryPersistence()
    _run(reference)
    arrived = [(e.entity_id, e.occurred_at) for e in _arrivals(store)]
    assert arrived == [(e.entity_id, e.occurred_at) for e in _arrivals(reference)]
    # The sampled admission does not depend on the tick on which it is taken.
    assert [c.state for c in _cases(store)] == [c.state for c in _cases(reference)]


def test_the_workload_seed_is_fixed_at_initialization():
    store = MemoryPersistence()
    job = _job(store)
    job.initialize({}, workload=WORKLOAD)
    job.run_trigger(trigger_id="t0")
    job.update_config({"random_seed": 99})
    for index in range(1, TRIGGERS):
        job.run_trigger(trigger_id=f"t{index}")
    reference = MemoryPersistence()
    _run(reference)
    assert [c.attributes for c in _cases(store)] == [c.attributes for c in _cases(reference)]


def test_the_workload_is_bootstrap_only():
    store = MemoryPersistence()
    job = _job(store)
    job.initialize({}, workload=WORKLOAD)
    assert job.initialize({}, workload=WORKLOAD).workload_json is not None
    job.apply_config({}, workload=WORKLOAD)
    changed = {**WORKLOAD, "horizon": {"max_cases": 41}}
    for call in (lambda: job.initialize({}, workload=changed),
                 lambda: job.apply_config({}, workload=changed),
                 lambda: job.apply_config({}, workload=None)):
        with pytest.raises(ValueError, match="bootstrap-only"):
            call()


def test_a_domain_without_workload_support_refuses_before_writing_anything():
    store = MemoryPersistence()
    definition = builtin_catalog().get("dining_philosophers")
    job = SimulationJob(job_id="dining", definition=definition, persistence=store,
                        backend_factory=lambda at: SimPyBackend(origin=at))
    with pytest.raises(ValueError, match="does not support workload mode"):
        job.initialize({}, workload=WORKLOAD)
    assert store.job_state("dining") is None and store.entities() == ()


def test_an_undeclared_or_mistyped_attribute_is_refused():
    store = MemoryPersistence()
    for attributes, message in (
        ({"color": {"kind": "constant", "value": "red"}}, "does not accept workload attribute"),
        ({"priority": {"kind": "uniform", "low": 0, "high": 1}}, "accepts"),
    ):
        with pytest.raises(ValueError, match=message):
            _job(store).initialize({}, workload={**WORKLOAD, "attributes": attributes})
    assert store.job_state("wl") is None


def test_a_canonical_job_stores_no_workload_and_registers_no_workload_type():
    store = MemoryPersistence()
    job = _job(store, "canonical")
    job.initialize({})
    job.run_trigger(trigger_id="t0")
    state = store.job_state("canonical")
    assert state.workload_json is None and "workload_json" not in dumps(state)
    assert {e.entity_type for e in store.entities()} == {"tutorial_job"}
    assert CURSOR_TYPE not in dumps(store.entities())


def _sqlite(tmp_path):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    return SQLiteIncrementalPersistence(tmp_path / "workload.sqlite")


def _postgres(tmp_path):
    from sose.persistence.postgres import PostgresPersistence

    return PostgresPersistence(DSN, namespace=f"wl_{uuid4().hex[:12]}")


@pytest.mark.parametrize("factory", [
    pytest.param(_sqlite, id="sqlite"),
    pytest.param(_postgres, id="postgres",
                 marks=pytest.mark.skipif(not DSN, reason="SOSE_TEST_POSTGRES_DSN required")),
])
def test_authoritative_adapters_store_the_same_data_as_memory(tmp_path, factory):
    reference = MemoryPersistence()
    _run(reference)
    store = factory(tmp_path)
    try:
        _run(store, restart=True)
        assert _data(store) == _data(reference)
    finally:
        close = getattr(store, "close", None)
        if callable(close):
            close()
