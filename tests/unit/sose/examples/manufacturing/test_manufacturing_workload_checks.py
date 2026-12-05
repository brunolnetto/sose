"""#742: Manufacturing workload checks detect each violation; inputs are validated."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from sose.examples.manufacturing import workload_conservation as conservation
from sose.examples.manufacturing.workload import create_case
from sose.examples.manufacturing.workload_chart import RAW_MATERIAL_STOCK
from sose.examples.manufacturing.workload_flow import (
    _move,
    issue_request_id,
    machine_request_id,
    output_request_id,
)


def _case(index, state, triggers, quantity=10.0):
    states = {"arrive": "planned", "release": "released", "cancel": "cancelled",
              "begin_setup": "setup", "start_production": "producing",
              "begin_inspection": "inspection", "complete": "completed"}
    transitions = tuple(
        SimpleNamespace(payload={"trigger": t, "to_state": states[t]}) for t in triggers
    )
    entity = SimpleNamespace(state=state, attributes={"quantity": quantity})
    return SimpleNamespace(index=index, case_id=f"c{index}", entity=entity, transitions=transitions)


DONE = ("arrive", "release", "begin_setup", "start_production", "begin_inspection", "complete")


def _ledger(*, issued=None, shipped=None, levels=None, held=(), reserved=None):
    issued = {issue_request_id("c0"): 10.0} if issued is None else issued
    shipped = {output_request_id("c0"): 10.0} if shipped is None else shipped
    levels = {"raw_material": RAW_MATERIAL_STOCK - 10.0, "finished_goods": 10.0} if levels is None else levels
    return conservation._Ledger(issued=issued, shipped=shipped, levels=levels,
                                held=frozenset(held), reserved=reserved or {})


def _assess(cases, ledger):
    observation = SimpleNamespace(cases=tuple(cases))
    return {name: check(observation, ledger) for name, check in conservation.CHECKS}


def test_a_consistent_run_passes_every_check():
    results = _assess([_case(0, "completed", DONE), _case(1, "cancelled", ("arrive", "cancel"))], _ledger())
    assert all(ok for ok, _ in results.values())


@pytest.mark.parametrize(("cases", "ledger", "failed", "detail"), [
    ([_case(0, "completed", (*DONE, "begin_inspection"))], _ledger(), "terminal_outcome", "terminal"),
    ([_case(0, "completed", (*DONE[:2], "begin_setup", *DONE[2:]))], _ledger(), "material_per_case", "setups"),
    ([_case(0, "completed", DONE)], _ledger(issued={issue_request_id("c0"): 9.0}),
     "material_per_case", "issued 9.0"),
    ([_case(0, "cancelled", ("arrive", "cancel"))], _ledger(issued={}), "material_per_case", "shipped"),
    ([_case(0, "completed", DONE)], _ledger(shipped={output_request_id("c0"): 8.0}),
     "material_per_case", "shipped 8.0"),
    ([_case(0, "completed", DONE)], _ledger(levels={"raw_material": 0.0, "finished_goods": 10.0}),
     "material_aggregate", "raw stock drawn"),
    ([_case(0, "completed", DONE)], _ledger(reserved={"machine": 2}), "resource_release", "exceed"),
    ([_case(0, "completed", DONE)], _ledger(held=(machine_request_id("c0"),)),
     "resource_release", "still holds"),
])
def test_each_check_names_its_first_violation(cases, ledger, failed, detail):
    results = _assess(cases, ledger)
    ok, message = results[failed]
    assert not ok and detail in message


def test_a_held_resource_of_an_active_order_is_not_a_violation():
    case = _case(0, "setup", DONE[:3])
    ledger = _ledger(shipped={}, levels={"raw_material": RAW_MATERIAL_STOCK - 10.0, "finished_goods": 0.0},
                     held=(machine_request_id("c0"),), reserved={"machine": 1})
    assert all(ok for ok, _ in _assess([case], ledger).values())


def test_assess_conservation_refuses_a_canonical_job():
    job = SimpleNamespace(job_id="j", state=lambda: SimpleNamespace(workload_json=None))
    with pytest.raises(ValueError, match="not a workload job"):
        conservation.assess_conservation(job)
    with pytest.raises(ValueError, match="not a workload job"):
        conservation.assess_conservation(SimpleNamespace(job_id="j", state=lambda: None))


@pytest.mark.parametrize(("attributes", "message"), [
    ({"quantity": 0}, "quantity must be > 0"),
    ({"production_minutes": -1}, "production_minutes must be >= 0"),
])
def test_create_case_rejects_impossible_attributes(attributes, message):
    with pytest.raises(ValueError, match=message):
        create_case(None, key=("k",), index=3, arrived_at=None, attributes=attributes)


class _Containers:
    def __init__(self, result):
        self._result, self.requests = result, []

    def result(self, request_id):
        return self._result

    def get(self, backend, **kwargs):
        self.requests.append(("get", kwargs))

    put = get


def test_a_container_move_is_idempotent_and_must_commit():
    backend = SimpleNamespace(now=0, run_until=lambda at: None)
    committed = SimpleNamespace(containers=_Containers(result=object()))
    _move(committed, backend, container="raw_material", operation="get", request_id="r", amount=1.0)
    assert committed.containers.requests == []
    pending = SimpleNamespace(containers=_Containers(result=None))
    with pytest.raises(RuntimeError, match="not durably committed: r"):
        _move(pending, backend, container="finished_goods", operation="put", request_id="r", amount=1.0)
    assert len(pending.containers.requests) == 1


def test_the_ledger_reads_movements_and_holdings_from_the_store():
    result = SimpleNamespace(request_id="i", container_name="raw_material", amount=4.0)
    persistence = SimpleNamespace(
        container_operation_results=lambda: (result,),
        container_states=lambda: (SimpleNamespace(name="raw_material", level=6.0),),
        resource_reservations=lambda: (SimpleNamespace(request_id="m", resource_name="machine"),) * 2,
        resource_demands=lambda: (SimpleNamespace(request_id="o"),),
    )
    ledger = conservation._Ledger.read(persistence)
    assert ledger.issued == {"i": 4.0} and ledger.shipped == {}
    assert ledger.levels == {"raw_material": 6.0}
    assert ledger.held == {"m", "o"} and ledger.reserved == {"machine": 2}
