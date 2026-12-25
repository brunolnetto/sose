"""#1026: Logistics delivers the fulfillment shipments, with carrier, promise, freight and readings."""
from __future__ import annotations

import json
from collections import Counter
from datetime import datetime

import pytest

from sose.composition.model import DeliveryStatus
from sose.examples.logistics.delivery_notice import CONTRACT_NAME as NOTICE
from sose.examples.logistics.delivery_notice import publish_delivery_notices
from sose.examples.logistics.intake_chart import DELIVERY, FREIGHT, READING
from sose.examples.storefront.definition import definition as storefront_definition
from sose.examples.warehouse_fulfillment.intake_chart import SHIPMENT_TYPE
from sose.examples.warehouse_fulfillment.shipment_handoff import CONTRACT_NAME as SHIPPED
from sose.examples.warehouse_fulfillment.shipment_handoff import publish_shipments
from sose.persistence.memory import MemoryPersistence
from sose.sinks.canonical_export.producer import export_job
from tests.support.storefront import COMPRESSED, data, of_type, transitions
from tests.support.storefront_delivery import LOGISTICS, at, deliveries, readings_by_delivery, run

SHORT = 18  # the restart comparison runs a shorter cut


@pytest.fixture(scope="module")
def reference():
    store = MemoryPersistence()
    return store, run(store)


def _messages(store, contract: str) -> dict[str, object]:
    with store.transaction() as uow:
        deliveries_ = [d for d in uow.boundary_deliveries() if d.contract_name == contract]
        return {d.message_id: (d, uow.get_boundary_message(d.message_id)) for d in deliveries_}


def _entered(store, entity_id: str, trigger: str) -> datetime:
    return dict(transitions(store, entity_id))[trigger]


def test_every_shipment_that_left_is_received_once_and_points_to_its_shipment(reference):
    store, current = reference
    shipped = {s.id: _entered(store, s.id, "ship") for s in of_type(store, SHIPMENT_TYPE)
               if s.state == "shipped"}
    received = deliveries(store)
    assert len(received) > 10
    assert sorted(d.attributes["warehouse_shipment_id"] for d in received) == sorted(shipped)
    messages = _messages(store, SHIPPED)
    assert {d.status for d, _ in messages.values()} == {DeliveryStatus.CONSUMED}
    assert {d.consumer_effect_id for d, _ in messages.values()} == {d.id for d in received}
    events = {e.event_id: e for e in store.events()}
    for delivery in received:
        shipment_id = delivery.attributes["warehouse_shipment_id"]
        _, message = messages[delivery.attributes["message_id"]]
        cause = events[message.causation_id]
        assert (cause.entity_id, cause.payload["trigger"]) == (shipment_id, "ship")
        assert at(delivery.attributes["handed_at"]) == shipped[shipment_id] == message.produced_at
        assert at(delivery.attributes["received_at"]) >= message.produced_at
    assert publish_shipments(store, owner_id=current.fulfillment.job_id,
                             until=current.logistics.state().logical_time) == ()


def test_readings_have_distinct_instants_and_none_precedes_the_departure(reference):
    store, _ = reference
    by_delivery = readings_by_delivery(store)
    for delivery in deliveries(store):
        readings = by_delivery.get(delivery.id, [])
        assert [r.attributes["sequence"] for r in readings] == list(range(1, len(readings) + 1))
        instants = [at(r.attributes["observed_at"]) for r in readings]
        assert instants == sorted(set(instants))  # strictly increasing
        assert all(instant > at(delivery.attributes["handed_at"]) for instant in instants)


def test_a_delivered_delivery_has_exactly_one_delivery_reading_and_it_is_the_last(reference):
    store, _ = reference
    by_delivery = readings_by_delivery(store)
    for delivery in deliveries(store):
        kinds = [r.attributes["kind"] for r in by_delivery.get(delivery.id, [])]
        if delivery.state == "delivered":
            assert kinds.count("delivered") == 1 and kinds[-1] == "delivered"
        else:
            assert "delivered" not in kinds


def test_the_delivery_state_follows_its_readings(reference):
    store, _ = reference
    expected = {None: "handed_over", "picked_up": "in_transit", "hub_arrival": "in_transit",
                "carrier_handoff": "in_transit", "hub_departure": "in_transit",
                "out_for_delivery": "out_for_delivery", "delivered": "delivered"}
    by_delivery = readings_by_delivery(store)
    for delivery in deliveries(store):
        readings = by_delivery.get(delivery.id, [])
        assert delivery.state == expected[readings[-1].attributes["kind"] if readings else None]


def test_a_reading_is_recorded_at_or_after_its_observation_and_within_one_tick(reference):
    store, _ = reference
    step = storefront_definition.parse_config(COMPRESSED).tick_step
    for reading in of_type(store, READING):
        recorded = _entered(store, reading.id, "record")
        observed = at(reading.attributes["observed_at"])
        assert observed <= recorded < observed + step


def test_causes_are_never_later_than_their_effects_and_have_no_cycle(reference):
    store, _ = reference
    readings = {r.id: r for r in of_type(store, READING)}
    messages = {message_id: message for message_id, (_, message) in _messages(store, SHIPPED).items()}
    delivery_of = {d.id: d for d in deliveries(store)}

    def instant(node: str) -> datetime:
        return at(readings[node].attributes["observed_at"]) if node in readings else messages[node].produced_at

    for reading in readings.values():
        cause = reading.attributes["causation_id"]
        assert cause in readings or cause in messages
        assert instant(cause) <= instant(reading.id)
        if cause in readings:  # a chain never crosses to another delivery
            assert readings[cause].attributes["delivery_id"] == reading.attributes["delivery_id"]
        else:
            assert delivery_of[reading.attributes["delivery_id"]].attributes["message_id"] == cause
    for start in readings:
        seen, node = set(), start
        while node in readings:
            assert node not in seen
            seen.add(node)
            node = readings[node].attributes["causation_id"]


def test_unknown_freight_is_absent_and_known_freight_is_integer_minor_units(reference):
    store, _ = reference
    tariffs = {c["key"]: c for c in LOGISTICS["carriers"]}
    charges = {c.attributes["delivery_id"]: c for c in of_type(store, FREIGHT)}
    received = deliveries(store)
    assert charges and len(charges) < len(received)  # some bills have not arrived by the cut
    for delivery in received:
        assert not any("freight" in name or "amount" in name for name in delivery.attributes)
        charge = charges.get(delivery.id)
        if charge is None:
            continue
        tariff = tariffs[charge.attributes["carrier"]]
        assert charge.attributes["carrier"] == delivery.attributes["carrier"]
        assert charge.attributes["currency"] == LOGISTICS["currency"]
        amount = charge.attributes["amount_minor"]
        assert type(amount) is int and amount == (
            tariff["freight_base_minor"] + tariff["freight_per_unit_minor"] * delivery.attributes["units"])
        assert at(charge.attributes["billed_at"]) >= at(delivery.attributes["handed_at"])
        assert _entered(store, charge.id, "bill") >= at(charge.attributes["billed_at"])


def test_the_population_has_on_time_late_and_in_progress_deliveries_and_a_carrier_change(reference):
    store, _ = reference
    by_delivery = readings_by_delivery(store)
    outcomes = Counter()
    for delivery in deliveries(store):
        readings = by_delivery.get(delivery.id, [])
        if delivery.state != "delivered":
            outcomes["in_progress"] += 1
            continue
        late = at(readings[-1].attributes["observed_at"]) > at(delivery.attributes["promised_at"])
        outcomes["late" if late else "on_time"] += 1
    assert outcomes["on_time"] and outcomes["late"] and outcomes["in_progress"]
    changed = [readings for readings in by_delivery.values()
               if len({r.attributes["carrier"] for r in readings}) > 1]
    assert changed and all(any(r.attributes["kind"] == "carrier_handoff" for r in rs) for rs in changed)
    assert len({d.attributes["carrier"] for d in deliveries(store)}) == 2


def test_every_delivery_sends_one_notice_back_to_the_storefront(reference):
    store, current = reference
    delivered = {d.id: d for d in deliveries(store) if d.state == "delivered"}
    notices = _messages(store, NOTICE)
    assert len(notices) == len(delivered) > 0
    by_delivery = readings_by_delivery(store)
    for _, message in notices.values():
        payload = message.payload()
        delivery = delivered[payload["delivery_id"]]
        assert message.destination_domain == "storefront"
        assert payload["delivered_at"] == by_delivery[delivery.id][-1].attributes["observed_at"]
        assert payload["promised_at"] == delivery.attributes["promised_at"]
        assert payload["storefront_order_id"] == delivery.attributes["storefront_order_id"]
        assert message.produced_at == _entered(store, delivery.id, "deliver")
    assert publish_delivery_notices(store, owner_id=current.logistics.job_id,
                                    until=current.logistics.state().logical_time) == ()


def test_the_canonical_export_carries_deliveries_readings_and_freight(reference, tmp_path):
    store, current = reference
    result = export_job(current.logistics, tmp_path)
    manifest = json.loads((result.path / "manifest.json").read_text(encoding="utf-8"))
    names = {dataset["name"] for dataset in manifest["datasets"]}
    for entity_type in (DELIVERY, READING, FREIGHT):
        assert {f"entity.{entity_type}", f"state_entry.{entity_type}"} <= names
    rows = [json.loads(line) for line in
            (result.path / f"entity.{READING}.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(rows) == len(of_type(store, READING))
    assert all(row["observed_at"] and row["carrier"] and row["causation_id"] for row in rows)


def test_a_restarted_sqlite_run_equals_a_continuous_run(tmp_path):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    continuous = MemoryPersistence()
    run(continuous, triggers=SHORT)
    path = tmp_path / "storefront_delivery.sqlite"

    def reopen(store):
        store.close()
        return SQLiteIncrementalPersistence(path)

    durable = run(SQLiteIncrementalPersistence(path), triggers=SHORT, restart_with=reopen).persistence
    try:
        assert of_type(durable, READING)
        assert data(durable) == data(continuous)
        assert durable.boundary_protocol_snapshot() == continuous.boundary_protocol_snapshot()
    finally:
        durable.close()
