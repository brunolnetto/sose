"""#1058: a problem on the way is read, and the shipment goes on to its delivery."""
from __future__ import annotations

from collections import Counter

import pytest

from sose.examples.logistics.intake_chart import READING
from sose.examples.logistics.route_plan import EXCEPTION
from sose.persistence.memory import MemoryPersistence
from tests.support.storefront import data, of_type
from tests.support.storefront_delivery import EXCEPTIONS, at, deliveries, readings_by_delivery, run

SHORT = 18  # the restart comparison runs a shorter cut
REASONS = set(EXCEPTIONS["route_exceptions"]["reasons"])


@pytest.fixture(scope="module")
def troubled():
    store = MemoryPersistence()
    run(store, logistics=EXCEPTIONS)
    return store


def _exceptions(readings):
    return [index for index, reading in enumerate(readings) if reading.attributes["kind"] == EXCEPTION]


def test_a_problem_has_its_own_instant_between_its_neighbours_and_is_one_link_of_the_chain(troubled):
    by_delivery = readings_by_delivery(troubled)
    seen = 0
    for delivery in deliveries(troubled):
        readings = by_delivery.get(delivery.id, [])
        assert [r.attributes["sequence"] for r in readings] == list(range(1, len(readings) + 1))
        for index in _exceptions(readings):
            seen += 1
            problem, before = readings[index], readings[index - 1]
            assert index > 0 and before.attributes["kind"] != EXCEPTION
            assert problem.attributes["causation_id"] == before.id
            assert at(before.attributes["observed_at"]) < at(problem.attributes["observed_at"])
            assert (problem.attributes["location"], problem.attributes["carrier"]) == (
                before.attributes["location"], before.attributes["carrier"])
            assert problem.attributes["reason"] in REASONS
            if index + 1 < len(readings):
                after = readings[index + 1]
                assert after.attributes["causation_id"] == problem.id
                assert at(problem.attributes["observed_at"]) < at(after.attributes["observed_at"])
    assert seen
    others = [r for r in of_type(troubled, READING) if r.attributes["kind"] != EXCEPTION]
    assert others and all("reason" not in r.attributes for r in others)


def test_troubled_shipments_are_delivered_once_or_still_on_their_way_at_the_cut(troubled):
    by_delivery = readings_by_delivery(troubled)
    outcomes = Counter()
    for delivery in deliveries(troubled):
        readings = by_delivery.get(delivery.id, [])
        kinds = [r.attributes["kind"] for r in readings]
        if delivery.state == "delivered":
            assert kinds.count("delivered") == 1 and kinds[-1] == "delivered"
        else:
            assert "delivered" not in kinds
        if EXCEPTION in kinds:
            outcomes["delivered" if delivery.state == "delivered" else "on_the_way"] += 1
    assert outcomes["delivered"] and outcomes["on_the_way"]


def test_a_problem_does_not_move_the_delivery(troubled):
    moving = {"picked_up": "in_transit", "out_for_delivery": "out_for_delivery", "delivered": "delivered"}
    by_delivery = readings_by_delivery(troubled)
    for delivery in deliveries(troubled):
        kinds = [r.attributes["kind"] for r in by_delivery.get(delivery.id, [])]
        last_move = [kind for kind in kinds if kind in moving]
        assert delivery.state == (moving[last_move[-1]] if last_move else "handed_over")


def test_a_restarted_sqlite_run_with_problems_equals_a_continuous_run(tmp_path):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    continuous = MemoryPersistence()
    run(continuous, triggers=SHORT, logistics=EXCEPTIONS)
    path = tmp_path / "route_exceptions.sqlite"

    def reopen(store):
        store.close()
        return SQLiteIncrementalPersistence(path)

    durable = run(SQLiteIncrementalPersistence(path), triggers=SHORT, restart_with=reopen,
                  logistics=EXCEPTIONS).persistence
    try:
        assert [r for r in of_type(durable, READING) if r.attributes["kind"] == EXCEPTION]
        assert data(durable) == data(continuous)
        assert durable.boundary_protocol_snapshot() == continuous.boundary_protocol_snapshot()
    finally:
        durable.close()
