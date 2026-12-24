"""Reconciler of MRO workload work orders: planning, capacity, preemption, close-out.

Technicians are a durable resource and maintenance bays a durable preemptive
resource. An order requests a technician first and a bay only once it holds a
technician, so every bay holder holds a technician and will finish: the waits
cannot form a cycle. ``AOG`` orders use priority 1 and may preempt a bay;
``ROUTINE`` orders use priority 100 and never preempt (the canonical
emergency/normal priorities).
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sose.core.entity_reads import entity_reads_of
from sose.workload.driver import CURSOR_TYPE, case_id, cursor_id
from sose.workload.observation import TRANSITION

from .workload_parts import (
    PartsPass,
    consume,
    dispatch,
    kit,
    receive_procurements,
    start_pass,
)

CASE_TYPE = "mro_workload_work_order"
TECHNICIAN = "technician"
BAY = "maintenance_bay"
AOG = "AOG"
AOG_PRIORITY = 1
ROUTINE_PRIORITY = 100
DEFAULT_REPAIR_MINUTES = 120.0
TERMINAL = frozenset({"closed", "cancelled"})


def technician_request_id(case_id_: str) -> str:
    return f"mro-workload:{TECHNICIAN}:{case_id_}"


def bay_request_id(case_id_: str) -> str:
    return f"mro-workload:{BAY}:{case_id_}"


def is_aog(case) -> bool:
    return case.attributes.get("priority") == AOG


def repair_time(case) -> timedelta:
    return timedelta(minutes=float(case.attributes.get("repair_minutes", DEFAULT_REPAIR_MINUTES)))


def created_cases(persistence, engine, run) -> list:
    """Every created case, in arrival order."""
    persistence = entity_reads_of(persistence)
    cursor = persistence.entity(CURSOR_TYPE, cursor_id(engine.owner_id))
    created = 0 if cursor is None else cursor.attributes["next_index"]
    ids = (case_id(engine.owner_id, run.domain, run.spec, run.support, i) for i in range(created))
    return [case for case in (persistence.entity(CASE_TYPE, cid) for cid in ids) if case is not None]


def work_intervals(events, case_id_: str) -> tuple[timedelta, datetime | None]:
    """Time in progress over closed intervals, and the start of an open one."""
    worked, since = timedelta(0), None
    for event in events:
        if event.name != TRANSITION or event.entity_id != case_id_:
            continue
        if event.payload.get("to_state") == "in_progress":
            since = event.occurred_at
        elif since is not None and event.payload.get("from_state") == "in_progress":
            worked, since = worked + (event.occurred_at - since), None
    return worked, since


def _ensure_completion(persistence, engine, case) -> None:
    """Schedule ``complete`` when the case's in-progress time reaches its repair time."""
    if engine.scheduler.find_pending(entity_type=CASE_TYPE, entity_id=case.id, name="complete"):
        return
    worked, since = work_intervals(persistence.events(), case.id)
    due_at = since + (repair_time(case) - worked)
    command = engine.context.commands.create(
        "complete", target=case, due_at=due_at, correlation_id=case.id,
        key=("mro-workload", case.id, "complete", case.version),
    )
    engine.context.schedules.at(due_at, command=command)


def _close(persistence, engine, backend, case) -> None:
    """Free a completed order's technician and bay, then close it."""
    persistence = entity_reads_of(persistence)
    engine.resources.withdraw(backend, technician_request_id(case.id))
    engine.preemptive_resources.withdraw(backend, bay_request_id(case.id))
    dispatch(engine, persistence.entity(CASE_TYPE, case.id), "close")


def _request_bay(engine, backend, case):
    return engine.preemptive_resources.ensure_requested(
        backend, resource_name=BAY, request_id=bay_request_id(case.id), requested_at=backend.now,
        priority=AOG_PRIORITY if is_aog(case) else ROUTINE_PRIORITY, preempt=is_aog(case),
    )


def _acquire(engine, backend, case) -> bool:
    technician = engine.resources.ensure_requested(
        backend, resource_name=TECHNICIAN, request_id=technician_request_id(case.id),
        requested_at=backend.now, priority=AOG_PRIORITY if is_aog(case) else ROUTINE_PRIORITY,
    )
    return technician is not None and _request_bay(engine, backend, case) is not None


def _start(persistence, engine, backend, case) -> None:
    persistence = entity_reads_of(persistence)
    if not _acquire(engine, backend, case):
        if case.state == "released":
            dispatch(engine, case, "wait_for_resource")
        return
    if case.state == "waiting_resource":
        dispatch(engine, case, "resource_ready")
        case = persistence.entity(CASE_TYPE, case.id)
    dispatch(engine, case, "start")
    consume(persistence, engine, case)
    _ensure_completion(persistence, engine, persistence.entity(CASE_TYPE, case.id))


def _resume(persistence, engine, backend, case) -> None:
    """An interrupted order keeps its technician and resumes once it has a bay."""
    persistence = entity_reads_of(persistence)
    if _request_bay(engine, backend, case) is None:
        return
    dispatch(engine, case, "resume")
    _ensure_completion(persistence, engine, persistence.entity(CASE_TYPE, case.id))


def _plan(persistence, engine, config, run, case, planning: str):
    persistence = entity_reads_of(persistence)
    arrived_at = datetime.fromisoformat(case.attributes["arrived_at"])
    if engine.context.clock.now < arrived_at + config.release_delay:
        return case
    run.decide(engine, case, planning, visit=case.version)
    return persistence.entity(CASE_TYPE, case.id)


def _advance(persistence, engine, backend, config, run, case, parts: PartsPass, planning: str) -> None:
    persistence = entity_reads_of(persistence)
    if case.state == "planned":
        case = _plan(persistence, engine, config, run, case, planning)
    if case.state in {"released", "waiting_material"}:
        if not kit(persistence, engine, backend, case, parts):
            return
        case = persistence.entity(CASE_TYPE, case.id)
    if case.state in {"released", "waiting_resource"}:
        _start(persistence, engine, backend, case)
    elif case.state == "interrupted":
        _resume(persistence, engine, backend, case)


def _settle_in_progress(persistence, engine, backend, case) -> None:
    """Interrupt an order whose bay was preempted; otherwise keep its completion scheduled."""
    persistence = entity_reads_of(persistence)
    if engine.preemptive_resources.reservation_for(bay_request_id(case.id)) is not None:
        # Retries of an interrupted ``_start`` finish its remaining steps here.
        consume(persistence, engine, case)
        _ensure_completion(persistence, engine, case)
        return
    # Cancel first: a retry then finds an in-progress order without its bay or completion.
    engine.scheduler.cancel_pending(entity_type=CASE_TYPE, entity_id=case.id, name="complete")
    dispatch(engine, case, "interrupt")
    _resume(persistence, engine, backend, persistence.entity(CASE_TYPE, case.id))


def reconcile_work_orders(persistence, engine, backend, config, run, *, planning: str) -> None:
    """Receive parts, close completed work, advance open orders in arrival order, settle preemption."""
    persistence = entity_reads_of(persistence)
    cases = created_cases(persistence, engine, run)
    parts = start_pass(persistence)
    receive_procurements(persistence, engine, backend, cases, parts)
    open_ids = [case.id for case in cases if case.state not in TERMINAL | {"pending"}]
    for cid in open_ids:
        case = persistence.entity(CASE_TYPE, cid)
        if case.state == "completed":
            _close(persistence, engine, backend, case)
    for cid in open_ids:
        case = persistence.entity(CASE_TYPE, cid)
        if case.state not in TERMINAL:
            _advance(persistence, engine, backend, config, run, case, parts, planning)
    for cid in open_ids:
        case = persistence.entity(CASE_TYPE, cid)
        if case.state == "in_progress":
            _settle_in_progress(persistence, engine, backend, case)
