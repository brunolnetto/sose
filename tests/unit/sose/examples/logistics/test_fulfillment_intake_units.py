"""#1026: the population mode's configuration, route draws and boundary consumption edges."""
from __future__ import annotations

from collections import Counter
from datetime import timedelta

import pytest
from pydantic import ValidationError

from sose.composition.boundary import BoundaryService
from sose.composition.model import BoundaryMessage, DeliveryStatus
from sose.examples.logistics import fulfillment_intake as intake
from sose.examples.logistics import route_book
from sose.examples.logistics.config import LogisticsConfig
from sose.examples.logistics.definition import definition
from sose.examples.logistics.delivery_notice import _delivery_reading
from sose.examples.logistics.fulfillment_intake import advance_deliveries, receive_shipments
from sose.examples.logistics.intake_chart import DELIVERY, FREIGHT, READING
from sose.examples.logistics.intake_config import CarrierSpec, FulfillmentIntake
from sose.examples.logistics.route_plan import MAX_READINGS, choose_carrier, plan
from sose.examples.warehouse_fulfillment.shipment_handoff import shipment_message_id
from sose.persistence.memory import MemoryPersistence

H = timedelta(hours=1)
ONE = (CarrierSpec(key="solo", promised_transit=H, freight_base_minor=700, freight_per_unit_minor=50),)


def test_the_intake_is_omitted_from_the_canonical_configuration():
    canonical = LogisticsConfig()
    assert "fulfillment_intake" not in canonical.model_dump(mode="json")
    assert "fulfillment_intake" not in canonical.model_dump_json()
    opted = LogisticsConfig(fulfillment_intake={})
    assert opted.model_dump(mode="json")["fulfillment_intake"]["currency"] == "BRL"
    assert definition.describe_config()["defaults"]["fulfillment_intake"] is None


@pytest.mark.parametrize("values", [
    {"leg_time_min": "PT3H", "leg_time_max": "PT2H"},
    {"freight_delay_min": "PT3H", "freight_delay_max": "PT2H"},
    {"pickup_delay_min": "PT0S"},
    {"delay_probability": 1.5},
    {"currency": "brl"},
    {"hubs": ["hub-a", "hub-a"]},
    {"hubs": ["Hub A"]},
    {"hubs": []},
    {"carriers": []},
    {"carriers": [ONE[0].model_dump(), ONE[0].model_dump()]},
    {"carriers": [{"key": "x", "promised_transit": "PT1H", "freight_base_minor": -1}]},
    {"carriers": [{"key": "x", "promised_transit": "PT1H", "freight_base_minor": 1.5}]},
])
def test_inconsistent_intakes_are_rejected(values):
    with pytest.raises(ValidationError):
        FulfillmentIntake(**values)


def test_the_intake_refuses_a_paused_job():
    with pytest.raises(ValidationError, match="auto_progress_shipment"):
        LogisticsConfig(fulfillment_intake={}, auto_progress_shipment=False)


def _plan(intake_config: FulfillmentIntake, shipment: str = "s", seed: int = 7):
    start = LogisticsConfig().start_at
    return plan(intake_config, seed=seed, shipment_id=shipment, handed_at=start, units=3,
                origin_warehouse="dc-east")


def test_a_route_is_keyed_by_seed_and_shipment_only():
    config = FulfillmentIntake(delay_probability=0.5, carrier_change_probability=0.5)
    assert _plan(config) == _plan(config)
    assert len({_plan(config, seed=seed).readings for seed in range(6)}) > 1
    assert len({_plan(config, shipment=f"s{i}").readings for i in range(6)}) > 1


def test_routes_are_strictly_ordered_after_the_hand_over_and_end_in_one_delivery():
    config = FulfillmentIntake(delay_probability=0.5, carrier_change_probability=0.5)
    start = LogisticsConfig().start_at
    kinds = Counter()
    for index in range(40):
        route = _plan(config, shipment=f"s{index}")
        instants = [reading.observed_at for reading in route.readings]
        assert instants == sorted(set(instants)) and instants[0] > start
        assert [r.kind for r in route.readings].count("delivered") == 1
        assert route.readings[-1].kind == "delivered" and len(route.readings) <= MAX_READINGS
        assert route.readings[0].location == "dc-east" and route.readings[0].carrier == route.carrier.key
        assert route.promised_at == start + route.carrier.promised_transit
        kinds.update(r.kind for r in route.readings)
        assert config.freight_delay_min <= route.freight_billed_at - start <= config.freight_delay_max
    assert kinds["carrier_handoff"] and kinds["carrier_handoff"] < 40


def test_a_single_carrier_never_changes_and_its_freight_is_its_tariff():
    route = _plan(FulfillmentIntake(carriers=ONE, carrier_change_probability=1.0))
    assert {reading.carrier for reading in route.readings} == {"solo"}
    assert route.freight_amount_minor == 700 + 50 * 3 and type(route.freight_amount_minor) is int


def test_carriers_are_chosen_by_weight():
    carriers = (CarrierSpec(key="a", weight=3, promised_transit=H, freight_base_minor=1),
                CarrierSpec(key="b", weight=1, promised_transit=H, freight_base_minor=1))
    assert [choose_carrier(u, carriers).key for u in (0.0, 0.74, 0.76, 1.0)] == ["a", "a", "b", "b"]


def _message(key: str, *, at, destination="logistics", contract="warehouse_fulfillment.shipment_shipped",
             source="warehouse_fulfillment"):
    return BoundaryMessage.create(
        contract_name=contract, contract_version=1, source_domain=source, source_identity=key,
        destination_domain=destination, occurrence_key="ship", correlation_id=f"flow-{key}",
        causation_id=None, produced_at=at,
        payload={"warehouse_shipment_id": key, "storefront_order_id": f"order-{key}", "sequence": 1,
                 "origin_warehouse": "dc-east", "shipped_at": at.isoformat(), "units": 2,
                 "items": [{"line": 0, "sku": "mug", "quantity": 2}]})


def _runtime(store, *, now_offset=H, values=None):
    config = definition.parse_config({"fulfillment_intake": values or {}})
    now = config.start_at + now_offset
    _, engine = definition.build_runtime(store, config, now, 1, "lg")
    return config, engine, now


def test_receive_takes_due_shipments_resumes_its_own_claim_and_skips_a_foreign_one():
    store = MemoryPersistence()
    config, engine, now = _runtime(store)
    service = BoundaryService(store)
    messages = {key: _message(key, at=now - H / 2) for key in ("fresh", "mine", "foreign")}
    for message in (*messages.values(), _message("later", at=now + H),
                    _message("elsewhere", at=now, destination="storefront"),
                    _message("other-contract", at=now, contract="warehouse_fulfillment.order_packed"),
                    _message("other-source", at=now, source="marketplace")):
        service.publish(message)
    for owner, key in (("lg", "mine"), ("someone-else", "foreign")):
        assert service.claim_next(owner_id=owner, now=now, lease_duration=H,
                                  message_id=messages[key].message_id) is not None

    assert receive_shipments(store, engine, config) == 2
    received = sorted(e.attributes["warehouse_shipment_id"] for e in store.entities()
                      if e.entity_type == DELIVERY)
    assert received == ["fresh", "mine"]
    assert receive_shipments(store, engine, config) == 0


def _one_shipment(values=None, now_offset=H):
    store = MemoryPersistence()
    config, engine, _now = _runtime(store, now_offset=now_offset, values=values)
    message = _message("crash", at=config.start_at)
    BoundaryService(store).publish(message)
    return store, engine, config, message


def test_a_crash_inside_the_consumption_rolls_back_and_the_retry_receives_once(monkeypatch):
    store, engine, config, _ = _one_shipment()
    original = intake._Receive.__call__

    def crash_after_partial_work(self, message, uow):
        original(self, message, uow)
        raise RuntimeError("worker died before the acknowledgement")

    monkeypatch.setattr(intake._Receive, "__call__", crash_after_partial_work)
    with pytest.raises(RuntimeError, match="worker died"):
        receive_shipments(store, engine, config)
    assert not [e for e in store.entities() if e.entity_type == DELIVERY]
    monkeypatch.setattr(intake._Receive, "__call__", original)
    assert receive_shipments(store, engine, config) == 1
    with store.transaction() as uow:
        (delivery,) = uow.boundary_deliveries()
    assert (delivery.status, delivery.attempts) == (DeliveryStatus.CONSUMED, 1)


FAST = {"pickup_delay_min": "PT1M", "pickup_delay_max": "PT1M", "leg_time_min": "PT1M",
        "leg_time_max": "PT1M", "delay_probability": 0.0, "freight_delay_min": "PT1M",
        "freight_delay_max": "PT1M", "carriers": [ONE[0].model_dump(mode="json")]}


def _kinds(store):
    return Counter(e.entity_type for e in store.entities())


def test_a_crash_between_a_reading_and_its_delivery_move_resumes_without_duplicates(monkeypatch):
    store, engine, config, _ = _one_shipment(values=FAST)
    receive_shipments(store, engine, config)
    original = intake._Advance._move
    calls = Counter()

    def crash_on_pickup(self, delivery, event, correlation_id):
        calls[event] += 1
        if event == "pick_up" and calls[event] == 1:
            raise RuntimeError("tick died after the pickup reading")
        original(self, delivery, event, correlation_id)

    monkeypatch.setattr(intake._Advance, "_move", crash_on_pickup)
    with pytest.raises(RuntimeError, match="tick died"):
        advance_deliveries(store, engine, config)
    assert _kinds(store)[READING] == 1
    advance_deliveries(store, engine, config)
    (delivery,) = [e for e in store.entities() if e.entity_type == DELIVERY]
    assert delivery.state == "delivered"
    assert _kinds(store)[READING] == 5 and _kinds(store)[FREIGHT] == 1
    readings = [e for e in store.entities() if e.entity_type == READING]
    assert {r.state for r in readings} == {"recorded"}
    advance_deliveries(store, engine, config)  # nothing left to record
    assert _kinds(store)[READING] == 5


def test_a_pending_record_left_by_a_crash_is_moved_once_on_retry(monkeypatch):
    store, engine, config, _ = _one_shipment(values=FAST)
    receive_shipments(store, engine, config)
    original = intake._Advance._act

    def crash_on_bill(self, target, event, correlation_id):
        if event == "bill":
            raise RuntimeError("tick died after saving the bill")
        original(self, target, event, correlation_id)

    monkeypatch.setattr(intake._Advance, "_act", crash_on_bill)
    with pytest.raises(RuntimeError, match="saving the bill"):
        advance_deliveries(store, engine, config)
    (charge,) = [e for e in store.entities() if e.entity_type == FREIGHT]
    assert charge.state == "pending"
    monkeypatch.setattr(intake._Advance, "_act", original)
    advance_deliveries(store, engine, config)
    (charge,) = [e for e in store.entities() if e.entity_type == FREIGHT]
    assert charge.state == "billed" and charge.attributes["amount_minor"] == 700 + 50 * 2


def test_nothing_is_recorded_before_its_time():
    store, engine, config, _ = _one_shipment(values=FAST, now_offset=timedelta(seconds=30))
    receive_shipments(store, engine, config)
    advance_deliveries(store, engine, config)
    (delivery,) = [e for e in store.entities() if e.entity_type == DELIVERY]
    assert delivery.state == "handed_over"
    assert _kinds(store)[READING] == 0 and _kinds(store)[FREIGHT] == 0


def test_a_delivery_notice_needs_the_delivery_reading():
    store, engine, config, _ = _one_shipment(values=FAST)
    receive_shipments(store, engine, config)
    advance_deliveries(store, engine, config)
    (delivery,) = [e for e in store.entities() if e.entity_type == DELIVERY]
    with store.transaction() as uow:
        assert _delivery_reading(uow, delivery).attributes["kind"] == "delivered"
    undelivered = type(delivery)(id="other", entity_type=DELIVERY,
                                 attributes={"warehouse_shipment_id": "none"})
    with store.transaction() as uow, pytest.raises(RuntimeError, match="no delivery reading"):
        _delivery_reading(uow, undelivered)


def test_the_shipment_message_identity_is_derived_without_reading_the_shipment():
    at = LogisticsConfig().start_at
    assert shipment_message_id("crash") == _message("crash", at=at).message_id


def test_a_delivery_on_its_way_has_no_delivery_reading_for_a_notice():
    store, engine, config, _ = _one_shipment(values=FAST, now_offset=timedelta(minutes=2))
    receive_shipments(store, engine, config)
    advance_deliveries(store, engine, config)
    (delivery,) = [e for e in store.entities() if e.entity_type == DELIVERY]
    assert delivery.state == "in_transit" and _kinds(store)[READING] == 2
    with store.transaction() as uow, pytest.raises(RuntimeError, match="no delivery reading"):
        _delivery_reading(uow, delivery)


def test_a_shipment_without_units_is_refused():
    store = MemoryPersistence()
    config, engine, _now = _runtime(store)
    message = _message("empty", at=config.start_at)
    payload = message.payload() | {"units": 0}
    BoundaryService(store).publish(BoundaryMessage.create(
        contract_name=message.contract_name, contract_version=1, source_domain=message.source_domain,
        source_identity="empty", destination_domain="logistics", occurrence_key="ship",
        correlation_id="flow-empty", causation_id=None, produced_at=config.start_at, payload=payload))
    with pytest.raises(ValueError, match="shipment empty has a non-positive number of units: 0"):
        receive_shipments(store, engine, config)
    assert not [e for e in store.entities() if e.entity_type == DELIVERY]


def test_a_crash_after_the_acknowledgement_is_not_received_again(monkeypatch):
    store, engine, config, _ = _one_shipment()
    consume = BoundaryService.consume

    def consume_then_crash(self, **kwargs):
        consume(self, **kwargs)
        raise RuntimeError("tick died before it committed")

    monkeypatch.setattr(BoundaryService, "consume", consume_then_crash)
    with pytest.raises(RuntimeError, match="tick died"):
        receive_shipments(store, engine, config)
    monkeypatch.setattr(BoundaryService, "consume", consume)
    assert receive_shipments(store, engine, config) == 0  # the retried tick finds it consumed
    assert _kinds(store)[DELIVERY] == 1


def test_a_settled_delivery_is_not_planned_again(monkeypatch):
    store, engine, config, _ = _one_shipment(values=FAST)
    receive_shipments(store, engine, config)
    advance_deliveries(store, engine, config)
    (delivery,) = [e for e in store.entities() if e.entity_type == DELIVERY]
    assert delivery.state == "delivered" and _kinds(store)[FREIGHT] == 1

    def no_plan(*_args, **_kwargs):
        raise AssertionError("a settled delivery was planned again")

    monkeypatch.setattr(route_book, "delivery_plan", no_plan)
    advance_deliveries(store, engine, config)


def test_each_destination_gets_its_own_shipment_message():
    assert shipment_message_id("s") != shipment_message_id("s", destination="warehouse_management")
