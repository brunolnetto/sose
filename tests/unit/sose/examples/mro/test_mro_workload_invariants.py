"""#743: each MRO workload invariant names the violation it detects."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace as NS

from sose.examples.mro import workload_invariants as inv
from sose.examples.mro.workload_flow import (
    BAY,
    CASE_TYPE,
    TECHNICIAN,
    bay_request_id,
    technician_request_id,
)
from sose.examples.mro.workload_parts import (
    PART_CONTAINER,
    PART_DEMAND_TYPE,
    issue_request_id,
    part_demand_id,
    restock_request_id,
)
from sose.workload.observation import TRANSITION, CaseRecord

T0 = datetime(2026, 3, 1, 8, tzinfo=UTC)


class Store:
    def __init__(self, **tables):
        self.tables = tables

    def __getattr__(self, name):
        if name == "entity":
            return lambda entity_type, entity_id: self.tables.get("by_id", {}).get((entity_type, entity_id))
        return lambda: tuple(self.tables.get(name, ()))


def _definitions(technicians=1, bays=1):
    return {"resource_definitions": [NS(name=TECHNICIAN, capacity=technicians)],
            "preemptive_resource_definitions": [NS(name=BAY, capacity=bays)]}


def _event(case_id, trigger, source, target, minutes=0):
    return NS(name=TRANSITION, entity_id=case_id, occurred_at=T0 + timedelta(minutes=minutes),
              payload={"trigger": trigger, "from_state": source, "to_state": target})


def _case(state, *steps, priority="ROUTINE", repair=60, quantity="1"):
    entity = NS(id="c", entity_type=CASE_TYPE, state=state,
                attributes={"repair_minutes": repair, "part_quantity": quantity, "priority": priority})
    return CaseRecord(0, "c", entity, tuple(_event("c", *step) for step in steps))


def _observation(*cases):
    return NS(cases=cases)


STARTED = [("start", "released", "in_progress", 0), ("complete", "in_progress", "completed", 60),
           ("close", "completed", "closed", 60)]


def test_capacity_and_holding_violations_are_named():
    store = Store(**_definitions(), resource_reservations=[NS(resource_name=TECHNICIAN, request_id="a"),
                                                           NS(resource_name=TECHNICIAN, request_id="b")])
    assert inv.capacity_respected(store) == (False, "2 reservations of technician exceed capacity 1")
    working = NS(id="c", entity_type=CASE_TYPE, state="in_progress")
    other = NS(id="d", entity_type="part_demand", state="in_progress")
    ok, detail = inv.in_progress_holds_capacity(Store(entities=[other, working]))
    assert ok is False and "without its technician and bay" in detail


def test_terminal_and_work_violations_are_named():
    twice = _case("closed", *STARTED, ("cancel", "closed", "cancelled", 61))
    assert inv.single_terminal(_observation(twice))[1] == "case 0 has 2 terminal transitions"
    unstarted = _case("closed", ("complete", "in_progress", "completed", 1), ("close", "completed", "closed", 1))
    assert "without exactly one start" in inv.single_terminal(_observation(unstarted))[1]
    short = _case("closed", *STARTED, repair=90)
    assert "its repair time is" in inv.work_conservation(_observation(short))[1]


def _parts_store(case, *, results=(), demand=None, level=0.0):
    by_id = {} if demand is None else {(PART_DEMAND_TYPE, part_demand_id(case.case_id)): demand}
    return Store(container_operation_results=results, by_id=by_id,
                 container_states=[NS(name=PART_CONTAINER, level=level)])


def _result(request_id, operation, amount):
    return NS(request_id=request_id, container_name=PART_CONTAINER, operation=operation, amount=amount)


def test_part_violations_are_named():
    started = _case("closed", *STARTED)
    assert "without issuing" in inv.part_conservation(_parts_store(started), _observation(started), 0.0)[1]
    issued = [_result(issue_request_id("c"), "get", 1.0)]
    cancelled = _case("cancelled", ("cancel", "planned", "cancelled", 0))
    store = _parts_store(cancelled, results=issued)
    assert "cancelled after parts" in inv.part_conservation(store, _observation(cancelled), 1.0)[1]
    allocated = NS(state="allocated", attributes={"quantity": 1.0})
    store = _parts_store(started, results=issued, demand=allocated)
    assert "without consuming" in inv.part_conservation(store, _observation(started), 1.0)[1]
    consumed = NS(state="consumed", attributes={"quantity": 1.0})
    unprocured = [*issued, _result(restock_request_id("c"), "put", 1.0)]
    store = _parts_store(started, results=unprocured, demand=consumed)
    assert "did not procure" in inv.part_conservation(store, _observation(started), 1.0)[1]
    store = _parts_store(started, results=issued, demand=consumed, level=5.0)
    assert inv.part_conservation(store, _observation(started), 1.0)[1].startswith("stock 5.0")


def test_preemption_violations_are_named():
    interrupted = _case("interrupted", ("start", "released", "in_progress", 0),
                        ("interrupt", "in_progress", "interrupted", 30))
    store = Store(resource_preemption_results=[])
    ok, detail = inv.interruptions_are_preemptions(store, _observation(interrupted))
    assert ok is False and "without a preemption" in detail
    held = Store(resource_reservations=[NS(request_id=technician_request_id("c"))])
    closed = _case("closed", *STARTED)
    assert "still holds capacity" in inv.released_when_terminal(held, _observation(closed))[1]
    assert bay_request_id("c") != technician_request_id("c")


def test_a_missing_case_is_left_to_index_continuity():
    missing = CaseRecord(0, "c", None, ())
    assert inv.part_conservation(_parts_store(missing), _observation(missing), 0.0) == (True, None)
