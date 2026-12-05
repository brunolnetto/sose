"""#697: guards of the workload driver and the tutorial reconciler (TRD-0007 §3.3, §7)."""
from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from sose.backends.simpy import SimPyBackend
from sose.domain.registry import EntityType
from sose.examples.catalog import builtin_catalog
from sose.examples.tutorial_job.workload import (
    CASE_TYPE,
    TutorialWorkloadJobChart,
    reconcile_cases,
    workload_support,
)
from sose.persistence.memory import MemoryPersistence
from sose.workload import WorkloadSpec, WorkloadSupport
from sose.workload.driver import case_id, register_workload_types, tick_case_ids, top_up
from sose.workload.support import WorkloadRun

DEFINITION = builtin_catalog().get("tutorial_job")
CONFIG = DEFINITION.default_config()
SPEC = WorkloadSpec.model_validate({
    "arrival": {"kind": "schedule", "at": ["PT0S", "PT30M"]}, "seed": 3,
    # A degenerate weight forces the start path at admission.
    "decisions": {"admission": {"cancel": 0.0}},
})
RUN = WorkloadRun(spec=SPEC, domain="tutorial_job", support=workload_support)


def _engine(store, *, minutes=10, tick=0, offset=timedelta(0), support=workload_support):
    _, engine = DEFINITION.build_runtime(
        store, CONFIG.model_copy(update={"tick_step": timedelta(minutes=minutes)}),
        CONFIG.start_at + offset, tick, "owner",
    )
    register_workload_types(engine.registry, support)
    return engine


def _top_up(engine, support=workload_support):
    return top_up(engine, spec=SPEC, support=support, domain="tutorial_job", start_at=CONFIG.start_at)


def test_top_up_is_idempotent_within_one_tick():
    store = MemoryPersistence()
    assert _top_up(_engine(store)) == range(1)
    assert _top_up(_engine(store)) == range(1)
    assert len(store.scheduled_work()) == 1


def test_an_arrival_behind_the_current_tick_is_a_hard_error():
    store = MemoryPersistence()
    _top_up(_engine(store))
    with pytest.raises(RuntimeError, match="before the current tick"):
        _top_up(_engine(store, tick=1, offset=timedelta(hours=1)))


def test_a_case_already_stored_beyond_the_cursor_is_a_hard_error():
    store = MemoryPersistence()
    engine = _engine(store)
    case = engine.context.entities.create(
        key=("sose.workload.case", "owner", "tutorial_job", "arrivals", 0), entity_type=CASE_TYPE,
    )
    with store.transaction() as uow:
        uow.save_entity(case)
    with pytest.raises(RuntimeError, match="exists beyond the cursor"):
        _top_up(engine)


def test_create_case_must_honour_the_declared_type_and_key():
    def wrong_key(context, *, key, index, arrived_at, attributes):
        return context.entities.create(key=("other", index), entity_type=CASE_TYPE, state="pending")

    support = replace(workload_support, create_case=wrong_key)
    with pytest.raises(ValueError, match="declared case type"):
        _top_up(_engine(MemoryPersistence(), support=support), support=support)


def test_tick_case_ids_is_empty_before_the_first_top_up():
    assert tick_case_ids(MemoryPersistence(), owner_id="owner", spec=SPEC,
                         support=workload_support, domain="tutorial_job") == ()


def test_support_requires_an_arrival_command():
    with pytest.raises(ValueError, match="arrival_command"):
        WorkloadSupport(case_entity_type=EntityType(CASE_TYPE, TutorialWorkloadJobChart),
                        arrival_command="", create_case=print, reconcile_cases=print)


def _arrived_case(store):
    engine = _engine(store, minutes=60)
    _top_up(engine)
    engine.rebuild_backend(SimPyBackend(origin=engine.context.clock.now))
    engine.advance_tick()
    return engine, case_id("owner", "tutorial_job", SPEC, workload_support, 0)


def _commands(store, name):
    return [c for c in (store.command(w.command_id) for w in store.scheduled_work()) if c.name == name]


def test_the_tutorial_reconciler_schedules_completion_once():
    store = MemoryPersistence()
    engine, first = _arrived_case(store)
    reconcile_cases(store, engine, None, CONFIG, (first,), RUN)
    reconcile_cases(store, engine, None, CONFIG, (first,), RUN)
    assert store.entity(CASE_TYPE, first).state == "running"
    finishes = _commands(store, "finish")
    assert len(finishes) == 1
    assert finishes[0].due_at == CONFIG.start_at + CONFIG.complete_after


def test_the_tutorial_reconciler_leaves_cases_running_without_auto_complete():
    store = MemoryPersistence()
    engine, first = _arrived_case(store)
    reconcile_cases(store, engine, None, CONFIG.model_copy(update={"auto_complete": False}), (first,), RUN)
    assert store.entity(CASE_TYPE, first).state == "running"
    assert not _commands(store, "finish")


def test_the_tutorial_reconciler_refuses_an_unknown_case():
    store = MemoryPersistence()
    engine, _ = _arrived_case(store)
    with pytest.raises(RuntimeError, match="case not found"):
        reconcile_cases(store, engine, None, CONFIG, ("missing",), RUN)


def test_schedule_in_refuses_foreign_and_duplicate_commands():
    store = MemoryPersistence()
    engine = _engine(store)
    _top_up(engine)
    (work,) = store.scheduled_work()
    command = store.command(work.command_id)
    with store.transaction() as uow, pytest.raises(ValueError, match="already scheduled"):
        engine.scheduler.schedule_in(uow, (command,))
    with store.transaction() as uow, pytest.raises(PermissionError, match="different or missing owner"):
        engine.scheduler.schedule_in(uow, (replace(command, owner_id="other"),))
