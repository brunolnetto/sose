"""#1059: a problem of one shipment causes a problem of another, which goes on to its delivery."""
from __future__ import annotations

import pytest

from sose.examples.logistics.intake_chart import READING
from sose.examples.logistics.route_plan import EXCEPTION
from sose.persistence.memory import MemoryPersistence
from tests.support.storefront import data, of_type
from tests.support.storefront_delivery import SPREADING, at, deliveries, run

SHORT = 18  # the restart comparison runs a shorter cut
HUBS = set(SPREADING["hubs"])


@pytest.fixture(scope="module")
def spreading():
    store = MemoryPersistence()
    run(store, logistics=SPREADING)
    return store


def _by_id(store) -> dict:
    return {reading.id: reading for reading in of_type(store, READING)}


def _crossing(readings: dict) -> list:
    return [r for r in readings.values() if r.attributes["causation_id"] in readings
            and readings[r.attributes["causation_id"]].attributes["delivery_id"] != r.attributes["delivery_id"]]


def test_a_problem_reaches_a_shipment_at_the_same_hub_or_with_the_same_carrier(spreading):
    readings = _by_id(spreading)
    by_delivery: dict[str, list] = {}
    for reading in sorted(readings.values(), key=lambda r: r.attributes["sequence"]):
        by_delivery.setdefault(reading.attributes["delivery_id"], []).append(reading)
    crossing = _crossing(readings)
    assert crossing
    for reading in crossing:
        cause = readings[reading.attributes["causation_id"]]
        before = by_delivery[reading.attributes["delivery_id"]][reading.attributes["sequence"] - 2]
        assert reading.attributes["kind"] == cause.attributes["kind"] == EXCEPTION
        assert reading.attributes["reason"] == cause.attributes["reason"]
        assert at(before.attributes["observed_at"]) < at(cause.attributes["observed_at"]) < at(
            reading.attributes["observed_at"])
        assert before.attributes["carrier"] == cause.attributes["carrier"] or (
            before.attributes["location"] == cause.attributes["location"] in HUBS)


def test_every_cause_is_earlier_so_the_causal_graph_has_no_cycle(spreading):
    readings = _by_id(spreading)
    messages = {d.id: d.attributes["message_id"] for d in deliveries(spreading)}
    for reading in readings.values():
        cause = reading.attributes["causation_id"]
        if cause in readings:
            assert at(readings[cause].attributes["observed_at"]) < at(reading.attributes["observed_at"])
        else:
            assert (reading.attributes["sequence"], cause) == (1, messages[reading.attributes["delivery_id"]])


def test_a_chain_crosses_two_shipments_and_ends_in_a_delivery(spreading):
    readings = _by_id(spreading)
    effects: dict[str, list] = {}
    for reading in readings.values():
        effects.setdefault(reading.attributes["causation_id"], []).append(reading)

    def reaches_its_delivery(reading) -> bool:
        if reading.attributes["kind"] == "delivered":
            return True
        return any(reaches_its_delivery(effect) for effect in effects.get(reading.id, ())
                   if effect.attributes["delivery_id"] == reading.attributes["delivery_id"])

    assert any(reaches_its_delivery(reading) for reading in _crossing(readings))


def test_a_restarted_sqlite_run_with_spread_problems_equals_a_continuous_run(tmp_path):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    continuous = MemoryPersistence()
    run(continuous, triggers=SHORT, logistics=SPREADING)
    path = tmp_path / "exception_spread.sqlite"

    def reopen(store):
        store.close()
        return SQLiteIncrementalPersistence(path)

    durable = run(SQLiteIncrementalPersistence(path), triggers=SHORT, restart_with=reopen,
                  logistics=SPREADING).persistence
    try:
        assert _crossing(_by_id(durable))
        assert data(durable) == data(continuous)
        assert durable.boundary_protocol_snapshot() == continuous.boundary_protocol_snapshot()
    finally:
        durable.close()
