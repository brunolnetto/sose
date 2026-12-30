"""#1060: a reading reaches the job some time after it was observed."""
from __future__ import annotations

from datetime import timedelta

import pytest

from sose.examples.commerce_run import check_references, load_entities
from sose.examples.logistics.definition import definition
from sose.examples.logistics.fulfillment_intake import reading_attributes
from sose.examples.logistics.intake_chart import DELIVERY, READING
from sose.examples.logistics.route_book import RouteBook, reading_id
from sose.persistence.memory import MemoryPersistence
from sose.sinks.canonical_export import export_job
from tests.support.storefront import data, of_type
from tests.support.storefront_delivery import LAGGING, SPREADING, at, deliveries, run

SHORT = 18  # the restart comparison runs a shorter cut
TRANSITION = "entity.state_transition"
MOVES = {"picked_up": "in_transit", "out_for_delivery": "out_for_delivery", "delivered": "delivered"}
ORDER = ("handed_over", "in_transit", "out_for_delivery", "delivered")
LAGGING_MIN = timedelta(minutes=10)


@pytest.fixture(scope="module")
def lagging_chain():
    return run(MemoryPersistence(), logistics=LAGGING)


@pytest.fixture(scope="module")
def lagging(lagging_chain):
    return lagging_chain.persistence


def _recorded_at(store) -> dict:
    """When each reading was recorded: the instant of its ``record`` transition."""
    return {e.entity_id: e.occurred_at for e in store.events()
            if e.name == TRANSITION and e.entity_type == READING}


def _by_id(store) -> dict:
    return {reading.id: reading for reading in of_type(store, READING)}


def test_the_lag_moves_when_a_reading_is_recorded_and_nothing_else(lagging):
    # The same routes without the lag: every recorded reading is one of them, unchanged.
    config = definition.parse_config({"fulfillment_intake": SPREADING})
    book = RouteBook(config, deliveries(lagging))
    late, recorded = _by_id(lagging), _recorded_at(lagging)
    cut = max(recorded.values())
    planned, observed = {}, set()
    for shipment_id, delivery in book.deliveries.items():
        for reading, cause in zip(book.readings(shipment_id), book.causes(shipment_id), strict=True):
            rid = reading_id(shipment_id, reading.sequence)
            planned[rid] = reading_attributes(delivery.id, reading, cause)
            if reading.observed_at <= cut:
                observed.add(rid)
    assert set(late) < observed  # observed by the cut, not all recorded yet
    assert all(late[rid].attributes == planned[rid] for rid in late)
    assert all(recorded[rid] >= at(late[rid].attributes["observed_at"]) for rid in late)
    assert any(recorded[rid] - at(late[rid].attributes["observed_at"]) >= LAGGING_MIN for rid in late)


def test_no_reading_is_recorded_before_its_cause(lagging):
    readings, recorded = _by_id(lagging), _recorded_at(lagging)
    messages = {d.id: d.attributes["message_id"] for d in deliveries(lagging)}
    for reading in readings.values():
        cause = reading.attributes["causation_id"]
        if cause == messages[reading.attributes["delivery_id"]]:
            continue
        assert cause in readings and recorded[cause] <= recorded[reading.id]


def test_a_reading_is_recorded_after_a_later_reading_of_its_shipment(lagging):
    readings, recorded = _by_id(lagging), _recorded_at(lagging)
    by_delivery: dict[str, list] = {}
    for reading in sorted(readings.values(), key=lambda r: r.attributes["sequence"]):
        by_delivery.setdefault(reading.attributes["delivery_id"], []).append(reading)
    assert any(recorded[earlier.id] > recorded[later.id]
               for shipment in by_delivery.values()
               for index, earlier in enumerate(shipment) for later in shipment[index + 1:])


def test_a_delivery_is_in_the_furthest_state_its_recorded_readings_reach(lagging, lagging_chain, tmp_path):
    kinds: dict[str, set] = {}
    for reading in of_type(lagging, READING):
        kinds.setdefault(reading.attributes["delivery_id"], set()).add(reading.attributes["kind"])
    for delivery in of_type(lagging, DELIVERY):
        reached = [MOVES[kind] for kind in kinds.get(delivery.id, ()) if kind in MOVES]
        assert delivery.state == max(reached, key=ORDER.index, default="handed_over")
        assert (delivery.state == "delivered") == ("delivered" in kinds.get(delivery.id, ()))
    # The exported files pass the logistics rules of the commerce referential check.
    jobs = (lagging_chain.storefront, lagging_chain.fulfillment, lagging_chain.logistics)
    rows = load_entities(export_job(job, tmp_path).path for job in jobs)
    report = check_references(rows, strict=False)
    logistics = {name: rule for name, rule in report["rules"].items() if "logistics" in name}
    assert logistics["delivered logistics_delivery has its delivered reading"]["checked"] > 0
    assert logistics["logistics_route_reading.causation_id"]["checked"] == len(rows["logistics_route_reading"])
    assert sum(len(rule["dangling"]) for rule in logistics.values()) == 0


def test_a_restarted_sqlite_run_with_a_recording_lag_equals_a_continuous_run(tmp_path):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    continuous = MemoryPersistence()
    run(continuous, triggers=SHORT, logistics=LAGGING)
    path = tmp_path / "recording_lag.sqlite"

    def reopen(store):
        store.close()
        return SQLiteIncrementalPersistence(path)

    durable = run(SQLiteIncrementalPersistence(path), triggers=SHORT, restart_with=reopen,
                  logistics=LAGGING).persistence
    try:
        assert data(durable) == data(continuous)
        assert _recorded_at(durable) == _recorded_at(continuous)
        assert durable.boundary_protocol_snapshot() == continuous.boundary_protocol_snapshot()
    finally:
        durable.close()
