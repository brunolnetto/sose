"""Workload mode of the tutorial domain: many queued -> running -> completed jobs.

The reference vehicle of TRD-0007. Workload cases use their own entity type and
chart (a ``pending`` pre-arrival state, left by the ``arrive`` transition), so the
canonical ``tutorial_job`` chart and its bytes stay unchanged.
"""

from __future__ import annotations

from datetime import datetime

from statemachine import State, StateChart

from sose.api import Entity, EntityType, probabilistic_transitions
from sose.workload.support import WorkloadSupport

CASE_TYPE = "tutorial_workload_job"


@probabilistic_transitions({}, excluded_events={"arrive", "start", "finish"})
class TutorialWorkloadJobChart(StateChart):
    pending = State(initial=True)
    queued = State()
    running = State()
    completed = State(final=True)

    arrive = pending.to(queued)
    start = queued.to(running)
    finish = running.to(completed)


def create_case(context, *, key, index, arrived_at, attributes) -> Entity:
    return context.entities.create(
        Entity,
        key=key,
        entity_type=CASE_TYPE,
        state="pending",
        attributes={"job_key": f"workload-{index}", **attributes},
    )


def reconcile_cases(persistence, engine, backend, config, case_ids) -> None:
    """Start each case that arrived this tick and schedule its completion."""
    for case_id in case_ids:
        case = persistence.entity(CASE_TYPE, case_id)
        if case is None:
            raise RuntimeError(f"workload case not found: {case_id}")
        if case.state == "queued":
            engine.dispatch(engine.context.commands.create(
                "start", target=case, correlation_id=case.id,
                key=("tutorial-workload", case.id, "start"),
            ))
            case = persistence.entity(CASE_TYPE, case_id)
        if case.state != "running" or not config.auto_complete:
            continue
        if engine.scheduler.find_pending(entity_type=CASE_TYPE, entity_id=case.id, name="finish"):
            continue
        arrived_at = datetime.fromisoformat(case.attributes["arrived_at"])
        # Reconciler actions happen at tick boundaries (TRD-0007 §3.4).
        complete_at = max(arrived_at + config.complete_after, engine.context.clock.now)
        finish = engine.context.commands.create(
            "finish", target=case, due_at=complete_at, correlation_id=case.id,
            key=("tutorial-workload", case.id, "finish"),
        )
        engine.context.schedules.at(complete_at, command=finish)


workload_support = WorkloadSupport(
    case_entity_type=EntityType(CASE_TYPE, TutorialWorkloadJobChart),
    arrival_command="arrive",
    create_case=create_case,
    reconcile_cases=reconcile_cases,
    attributes={
        "priority": frozenset({"categorical", "constant"}),
        "effort": frozenset({"uniform", "constant"}),
    },
)
