"""Reconciler of Manufacturing workload mode (#742): advance every open workload order.

Each tick first finishes rounds (releases the machine and the operator of
inspected orders, takes the ``inspection`` decision, ships output, sends held
orders to rework), then starts rounds (``release`` decision, queueing, material
issue, setup, the ``setup`` decision, repair and rework scheduling), so that
freed resources can be granted within the same tick.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sose.core.entity_reads import entity_reads_of
from sose.domain.entity import Entity
from sose.workload.driver import CURSOR_TYPE, cursor_id
from sose.workload.driver import case_id as workload_case_id

from .workload_chart import (
    CASE_TYPE,
    FINISHED_GOODS,
    INSPECTION,
    MACHINE,
    OPERATOR,
    RAW_MATERIAL,
    RELEASE,
    SETUP,
    TERMINAL_STATES,
)

DURATIONS = ("setup_minutes", "production_minutes", "repair_minutes", "rework_minutes")
DEFAULTS = {
    "quantity": 10.0,
    "setup_minutes": 15.0,
    "production_minutes": 30.0,
    "repair_minutes": 60.0,
    "rework_minutes": 20.0,
}
PRIORITY = 100  # the canonical setup priority; FIFO among orders


def machine_request_id(case_id: str) -> str:
    return f"manufacturing-workload:{MACHINE}:{case_id}"


def operator_request_id(case_id: str) -> str:
    return f"manufacturing-workload:{OPERATOR}:{case_id}"


def issue_request_id(case_id: str) -> str:
    return f"manufacturing-workload:issue:{case_id}"


def output_request_id(case_id: str) -> str:
    return f"manufacturing-workload:output:{case_id}"


def quantity(case) -> float:
    return float(case.attributes.get("quantity", DEFAULTS["quantity"]))


def _minutes(case, name: str) -> timedelta:
    return timedelta(minutes=float(case.attributes.get(name, DEFAULTS[name])))


def _dispatch(engine, case, event: str) -> None:
    # The version makes the key unique per round of a reworked or repaired order.
    command = engine.context.commands.create(
        event, target=case, correlation_id=case.id,
        key=("manufacturing-workload", case.id, event, case.version),
    )
    engine.dispatch(command)


def _schedule(engine, case, event: str, due_at: datetime) -> None:
    if engine.scheduler.find_pending(entity_type=CASE_TYPE, entity_id=case.id, name=event):
        return
    command = engine.context.commands.create(
        event, target=case, due_at=due_at, correlation_id=case.id,
        key=("manufacturing-workload", case.id, event, case.version),
    )
    engine.context.schedules.at(due_at, command=command)


def open_cases(persistence, engine, run) -> list[Entity]:
    """Every arrived order that has not reached a terminal state, in arrival order."""
    persistence = entity_reads_of(persistence)
    cursor = persistence.entity(CURSOR_TYPE, cursor_id(engine.owner_id))
    created = 0 if cursor is None else cursor.attributes["next_index"]
    cases = []
    for index in range(created):
        identity = workload_case_id(engine.owner_id, run.domain, run.spec, run.support, index)
        case = persistence.entity(CASE_TYPE, identity)
        if case is not None and case.state != "pending" and case.state not in TERMINAL_STATES:
            cases.append(case)
    return cases


def _release_resources(engine, backend, case) -> None:
    engine.resources.withdraw(backend, operator_request_id(case.id))
    engine.resources.withdraw(backend, machine_request_id(case.id))


def _acquire(engine, backend, case) -> bool:
    """Machine first, then operator: no order holds an operator while waiting for a machine."""
    machine = engine.resources.ensure_requested(
        backend, resource_name=MACHINE, request_id=machine_request_id(case.id),
        requested_at=backend.now, priority=PRIORITY,
    )
    if machine is None:
        return False
    operator = engine.resources.ensure_requested(
        backend, resource_name=OPERATOR, request_id=operator_request_id(case.id),
        requested_at=backend.now, priority=PRIORITY,
    )
    return operator is not None


def raw_material_level(persistence) -> float:
    return next(s.level for s in persistence.container_states() if s.name == RAW_MATERIAL)


def _move(engine, backend, *, container: str, operation: str, request_id: str, amount: float) -> None:
    """Commit one container operation now; the caller checked that it is feasible."""
    if engine.containers.result(request_id) is None:
        request = engine.containers.get if operation == "get" else engine.containers.put
        request(backend, container_name=container, request_id=request_id, amount=amount,
                requested_at=backend.now)
        backend.run_until(backend.now)
    if engine.containers.result(request_id) is None:
        raise RuntimeError(f"container operation is not durably committed: {request_id}")


def _finish_round(persistence, engine, backend, case, run) -> None:
    persistence = entity_reads_of(persistence)
    if case.state == "inspection":
        _release_resources(engine, backend, case)
        run.decide(engine, case, INSPECTION.name, visit=case.version)
        case = persistence.entity(CASE_TYPE, case.id)
    if case.state == "completed":
        _move(engine, backend, container=FINISHED_GOODS, operation="put",
              request_id=output_request_id(case.id), amount=quantity(case))
    elif case.state == "quality_hold":
        _dispatch(engine, case, "rework_order")


def _begin_setup(persistence, engine, backend, case) -> None:
    if not _acquire(engine, backend, case):
        return
    if raw_material_level(persistence) < quantity(case):
        # A readiness constraint, never a sampled decision; free the resources for others.
        _release_resources(engine, backend, case)
        _dispatch(engine, case, "wait_for_material")
        return
    _move(engine, backend, container=RAW_MATERIAL, operation="get",
          request_id=issue_request_id(case.id), amount=quantity(case))
    _dispatch(engine, case, "begin_setup")


def _end_setup(persistence, engine, case, run) -> None:
    persistence = entity_reads_of(persistence)
    now = engine.context.clock.now
    if now < case.updated_at + _minutes(case, "setup_minutes"):
        return
    run.decide(engine, case, SETUP.name, visit=case.version)
    case = persistence.entity(CASE_TYPE, case.id)
    if case.state == "producing":
        _schedule(engine, case, "begin_inspection", now + _minutes(case, "production_minutes"))


def _resume_rework(engine, backend, case) -> None:
    if _acquire(engine, backend, case):
        _dispatch(engine, case, "resume_rework")
        _schedule(engine, case, "begin_inspection",
                  engine.context.clock.now + _minutes(case, "rework_minutes"))


def _start_round(persistence, engine, backend, case, run) -> None:
    persistence = entity_reads_of(persistence)
    if case.state == "planned":
        run.decide(engine, case, RELEASE.name, visit=case.version)
        case = persistence.entity(CASE_TYPE, case.id)
    if case.state == "released":
        _begin_setup(persistence, engine, backend, case)
        case = persistence.entity(CASE_TYPE, case.id)
    if case.state == "setup":
        _end_setup(persistence, engine, case, run)
        case = persistence.entity(CASE_TYPE, case.id)
    if case.state == "machine_down":
        _schedule(engine, case, "repair", engine.context.clock.now + _minutes(case, "repair_minutes"))
    elif case.state == "rework":
        _resume_rework(engine, backend, case)


def reconcile_cases(persistence, engine, backend, config, case_ids, run) -> None:
    """Advance every open order: finish rounds first, then start rounds."""
    persistence = entity_reads_of(persistence)
    cases = open_cases(persistence, engine, run)
    for case in cases:
        _finish_round(persistence, engine, backend, case, run)
    for case in cases:
        case = persistence.entity(CASE_TYPE, case.id)
        if case.state not in TERMINAL_STATES:
            _start_round(persistence, engine, backend, case, run)
