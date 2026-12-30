"""#1058: the opt-in route exceptions: configuration, draws and the delivery notice."""
from __future__ import annotations

from dataclasses import replace

import pytest
from pydantic import ValidationError

from sose.composition.boundary import BoundaryService
from sose.examples.logistics.config import LogisticsConfig
from sose.examples.logistics.definition import definition
from sose.examples.logistics.delivery_notice import _delivery_reading
from sose.examples.logistics.fulfillment_intake import advance_deliveries, receive_shipments
from sose.examples.logistics.intake_chart import DELIVERY, READING
from sose.examples.logistics.intake_config import FulfillmentIntake, RouteExceptions
from sose.examples.logistics.route_plan import EXCEPTION, MAX_READINGS, plan
from sose.persistence.memory import MemoryPersistence
from tests.unit.sose.examples.logistics.test_fulfillment_intake_units import FAST, _message

HELD_UP = {"delay_probability": 1.0, "carrier_change_probability": 1.0}


def test_unset_exceptions_are_omitted_from_the_serialized_intake():
    assert "route_exceptions" not in FulfillmentIntake().model_dump(mode="json")
    assert "route_exceptions" not in LogisticsConfig(fulfillment_intake={}).model_dump_json()
    opted = FulfillmentIntake(route_exceptions={})
    assert opted.model_dump(mode="json")["route_exceptions"]["probability"] == 1.0


@pytest.mark.parametrize(("values", "message"), [
    ({"route_exceptions": {}, "delay_probability": 0.0}, "route_exceptions requires delay_probability"),
    ({"route_exceptions": {"probability": 0.0}}, "probability"),
    ({"route_exceptions": {"reasons": []}}, "reasons"),
    ({"route_exceptions": {"reasons": ["Bad Reason"]}}, "reasons"),
    ({"route_exceptions": {"reasons": ["weather", "weather"]}}, "route_exceptions.reasons must be unique"),
])
def test_exceptions_that_would_do_nothing_or_are_inconsistent_are_refused(values, message):
    with pytest.raises(ValidationError, match=message):
        FulfillmentIntake(**values)


def _plan(intake: FulfillmentIntake, shipment: str):
    return plan(intake, seed=11, shipment_id=shipment, handed_at=LogisticsConfig().start_at, units=2,
                origin_warehouse="dc-east")


def test_exceptions_only_insert_readings_between_the_route_readings():
    quiet = FulfillmentIntake(**HELD_UP)
    troubled = FulfillmentIntake(**HELD_UP, route_exceptions=RouteExceptions(probability=0.5))
    counted = 0
    for index in range(30):
        base, route = _plan(quiet, f"s{index}"), _plan(troubled, f"s{index}")
        assert route.readings[-1].kind == "delivered" and len(route.readings) <= MAX_READINGS
        assert [r.sequence for r in route.readings] == list(range(1, len(route.readings) + 1))
        kept = [replace(r, sequence=0) for r in route.readings if r.kind != EXCEPTION]
        assert kept == [replace(r, sequence=0) for r in base.readings]
        for position, reading in enumerate(route.readings):
            if reading.kind != EXCEPTION:
                assert reading.reason is None
                continue
            counted += 1
            before, after = route.readings[position - 1], route.readings[position + 1]
            assert before.observed_at < reading.observed_at < after.observed_at
            assert (reading.location, reading.carrier) == (before.location, before.carrier)
            assert reading.reason in troubled.route_exceptions.reasons
    assert 0 < counted < 30 * 5


def test_every_held_up_leg_records_a_problem_at_probability_one():
    intake = FulfillmentIntake(**HELD_UP, route_exceptions={"reasons": ["weather"]})
    route = _plan(intake, "s")
    legs = len(route.readings) // 2
    assert [r.kind for r in route.readings[1::2]] == [EXCEPTION] * legs
    assert {r.reason for r in route.readings[1::2]} == {"weather"}


def test_the_delivery_notice_finds_the_delivery_reading_after_problems():
    store = MemoryPersistence()
    config = definition.parse_config({"fulfillment_intake": {
        **FAST, "delay_probability": 1.0, "delay_min": "PT1M", "delay_max": "PT1M",
        "route_exceptions": {}}})
    _, engine = definition.build_runtime(store, config, config.start_at + 3 * config.tick_step, 1, "lg")
    BoundaryService(store).publish(_message("troubled", at=config.start_at))
    receive_shipments(store, engine, config)
    advance_deliveries(store, engine, config)
    (delivery,) = [e for e in store.entities() if e.entity_type == DELIVERY]
    readings = sorted((e for e in store.entities() if e.entity_type == READING),
                      key=lambda e: e.attributes["sequence"])
    assert delivery.state == "delivered" and len(readings) == 9
    assert [r.attributes["kind"] for r in readings].count(EXCEPTION) == 4
    assert all(("reason" in r.attributes) == (r.attributes["kind"] == EXCEPTION) for r in readings)
    with store.transaction() as uow:
        assert _delivery_reading(uow, delivery).id == readings[-1].id
