"""#1060: the opt-in recording lag: configuration, draws and due instants."""
from __future__ import annotations

from datetime import timedelta

import pytest
from pydantic import ValidationError

from sose.composition.boundary import BoundaryService
from sose.examples.logistics.config import LogisticsConfig
from sose.examples.logistics.definition import definition
from sose.examples.logistics.fulfillment_intake import advance_deliveries, receive_shipments
from sose.examples.logistics.intake_chart import DELIVERY, READING
from sose.examples.logistics.intake_config import FulfillmentIntake, RecordingLag
from sose.examples.logistics.route_book import RouteBook, recording_lag
from sose.examples.logistics.route_plan import Reading
from sose.persistence.memory import MemoryPersistence
from tests.unit.sose.examples.logistics.test_fulfillment_intake_units import FAST, _message

START = LogisticsConfig().start_at


def test_an_unset_lag_is_omitted_and_an_inconsistent_one_is_refused():
    assert "recording_lag" not in FulfillmentIntake().model_dump(mode="json")
    assert "recording_lag" not in LogisticsConfig(fulfillment_intake={}).model_dump_json()
    assert FulfillmentIntake(recording_lag={}).model_dump(mode="json")["recording_lag"] == {
        "probability": 0.2, "lag_min": "PT30M", "lag_max": "PT6H"}
    for lag, message in (({"probability": 0.0}, "probability"), ({"lag_min": "PT0S"}, "lag_min"),
                         ({"lag_min": "PT2H", "lag_max": "PT1H"}, "lag_min must not exceed")):
        with pytest.raises(ValidationError, match=message):
            RecordingLag(**lag)


def test_a_late_reading_arrives_within_the_range_and_a_spread_one_has_its_own_draw():
    lag = RecordingLag(probability=0.5, lag_min=timedelta(minutes=10), lag_max=timedelta(hours=1))
    reading = Reading(1, "picked_up", "dc", "swift", START, key="picked_up")
    lags = [recording_lag(lag, seed=5, shipment_id=f"s{index}", reading=reading) for index in range(60)]
    late = [value for value in lags if value]
    assert 0 < len(late) < len(lags)
    assert all(lag.lag_min <= value <= lag.lag_max for value in late)
    spread = Reading(1, "exception", "dc", "swift", START, key="spread:t:exception:1", cause=("t", "exception:1"))
    other = [recording_lag(lag, seed=5, shipment_id=f"s{index}", reading=spread) for index in range(60)]
    assert other != lags


def _run(lag: dict, ticks: int):
    store = MemoryPersistence()
    config = definition.parse_config({"fulfillment_intake": {**FAST, "recording_lag": lag}})
    _, engine = definition.build_runtime(store, config, config.start_at + ticks * config.tick_step, 1, "lg")
    BoundaryService(store).publish(_message("late", at=config.start_at))
    receive_shipments(store, engine, config)
    advance_deliveries(store, engine, config)
    return store, config


def test_a_reading_is_due_after_its_cause_and_the_delivery_waits_for_its_readings():
    always = {"probability": 1.0, "lag_min": "PT58M", "lag_max": "PT58M"}
    store, config = _run(always, 1)
    (delivery,) = [e for e in store.entities() if e.entity_type == DELIVERY]
    book = RouteBook(config, [delivery])
    shipment_id = delivery.attributes["warehouse_shipment_id"]
    due = book.due(shipment_id)
    observed = [reading.observed_at for reading in book.readings(shipment_id)]
    assert due == [at + timedelta(minutes=58) for at in observed] and due == sorted(due)
    recorded = [e for e in store.entities() if e.entity_type == READING]
    now = config.start_at + config.tick_step
    assert 0 < len(recorded) == sum(at <= now for at in due) < len(due)
    assert delivery.state == "in_transit"
    store, _ = _run(always, 2)  # an hour later everything has arrived
    (delivery,) = [e for e in store.entities() if e.entity_type == DELIVERY]
    assert delivery.state == "delivered"
