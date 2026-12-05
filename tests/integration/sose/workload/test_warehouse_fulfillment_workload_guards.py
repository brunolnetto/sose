"""#744: the warehouse workload invariants catch tampered stores; the stock ledger refuses bad projections."""
from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from sose.examples.warehouse_fulfillment import workload_stock as stock
from sose.examples.warehouse_fulfillment.workload import CASE_TYPE
from sose.examples.warehouse_fulfillment.workload_metrics import (
    OrderRecord,
    _stage_order,
    check_invariants,
    fulfillment_metrics,
)
from sose.examples.warehouse_fulfillment.workload_stock import ALLOCATION_TYPE, LOT_TYPE
from tests.integration.sose.workload.test_warehouse_fulfillment_workload import (
    START,
    WORKLOAD,
    _run,
)

SMALL = {**WORKLOAD, "horizon": {"max_cases": 10}, "decisions": {"confirmation": {"cancel": 0.0}}}


def _of(store, entity_type):
    return sorted((e for e in store.entities() if e.entity_type == entity_type), key=lambda e: e.id)


def _shipped(store):
    return sorted((c for c in _of(store, CASE_TYPE) if c.state == "shipped"),
                  key=lambda c: c.attributes["workload_index"])


def _shift(value: str, minutes: int) -> str:
    return (datetime.fromisoformat(value) + timedelta(minutes=minutes)).isoformat()


def _regress_state(store):
    case = _shipped(store)[0]
    case.state = "packed"
    return [case]


def _shift_due(store):
    case = _shipped(store)[0]
    case.attributes["pick_due_at"] = _shift(case.attributes["pick_due_at"], 1)
    return [case]


def _overlap_dock(store):
    first, second = _shipped(store)[:2]
    for name in ("ship_acquired_at", "ship_released_at"):
        second.attributes[name] = first.attributes[name]
    return [second]


def _drop_index(store):
    case = _shipped(store)[0]
    case.attributes["allocation_ids"] = case.attributes["allocation_ids"][:-1]
    return [case]


def _inflate_allocated(store):
    case = _shipped(store)[0]
    case.attributes["units_allocated"] = float(case.attributes["units_allocated"]) + 1
    return [case]


def _unship_allocation(store):
    allocation = _of(store, ALLOCATION_TYPE)[0]
    allocation.state = "picked"
    return [allocation]


def _inflate_initial(store):
    lot = _of(store, LOT_TYPE)[0]
    lot.attributes["initial_on_hand"] = float(lot.attributes["initial_on_hand"]) + 1
    return [lot]


def _inflate_lot_allocation(store):
    lot = _of(store, LOT_TYPE)[0]
    lot.attributes["allocated"] = float(lot.attributes["allocated"]) + 1
    return [lot]


@pytest.mark.parametrize(("mutate", "invariant"), [
    (_regress_state, "single_terminal_state"),
    (_shift_due, "stage_order_and_exact_durations"),
    (_overlap_dock, "resource_capacity"),
    (_drop_index, "allocation_exclusivity"),
    (_inflate_allocated, "allocation_exclusivity"),
    (_unship_allocation, "allocation_exclusivity"),
    (_inflate_initial, "stock_conservation"),
    (_inflate_lot_allocation, "stock_conservation"),
])
def test_a_tampered_store_fails_a_named_invariant(mutate, invariant):
    store, _ = _run(workload=SMALL, triggers=40)
    assert all(ok for ok, _ in check_invariants(store).values())
    with store.transaction() as uow:
        for entity in mutate(store):
            uow.save_entity(entity)
    assert not check_invariants(store)[invariant][0]


def test_invariants_hold_while_orders_are_in_flight():
    store, job = _run(triggers=8)
    states = {c.state for c in _of(store, CASE_TYPE)}
    assert states - {"shipped", "cancelled", "stocked_out"}
    assert all(ok for ok, _ in check_invariants(store).values())
    metrics = fulfillment_metrics(store, start_at=START, until=job.state().logical_time)
    assert all(0 < u <= 1 for u in metrics["utilization"].values())


def test_stage_order_refuses_out_of_order_records():
    t0 = datetime(2027, 2, 1, 8)
    order = SimpleNamespace(attributes={"workload_index": 0})
    early = OrderRecord(order, {"confirm": [t0], "start_pick": [t0 - timedelta(minutes=1)]})
    orphan = OrderRecord(order, {"confirm": [t0], "pick": [t0]})
    assert "before the previous stage ended" in _stage_order(early)
    assert "without start_pick" in _stage_order(orphan)


def test_the_stock_ledger_is_idempotent_and_refuses_bad_projections():
    store, _ = _run(workload=SMALL, triggers=40)
    case = _shipped(store)[0]
    lot_ids = {a.attributes["lot_id"] for a in _of(store, ALLOCATION_TYPE) if a.attributes["order_id"] == case.id}
    before = [lot.attributes for lot in _of(store, LOT_TYPE)]
    # Already consumed and shipped: a retry changes nothing and dispatches nothing.
    stock.consume_picked(store, None, case)
    assert stock.allocate(store, None, case, allow_substitute=True, default_units=1.0) == "allocate"
    assert [lot.attributes for lot in _of(store, LOT_TYPE)] == before

    retry = store.entity(CASE_TYPE, case.id)
    retry.attributes.pop("stock_picked")
    lot = next(lot for lot in _of(store, LOT_TYPE) if lot.id in lot_ids)
    lot.attributes.update(allocated=0.0)
    with store.transaction() as uow:
        uow.save_entity(lot)
    with pytest.raises(RuntimeError, match="less allocated stock"):
        stock._move_stock(store, retry, flag="stock_picked", consume=True)
    lot.attributes.update(allocated=1000.0, on_hand=0.0)
    with store.transaction() as uow:
        uow.save_entity(lot)
    with pytest.raises(RuntimeError, match="less on-hand stock"):
        stock._move_stock(store, retry, flag="stock_picked", consume=True)


def test_metrics_before_any_order_settles_are_undefined_not_zero():
    store, job = _run(triggers=1)
    metrics = fulfillment_metrics(store, start_at=START, until=job.state().logical_time)
    assert metrics["shipped"] == 0
    assert metrics["mean_cycle_time"] is None and metrics["fill_rate"] is None and metrics["on_time_rate"] is None
