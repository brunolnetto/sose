"""The example population of Storefront orders delivered by Logistics (#1026)."""

from __future__ import annotations

from datetime import datetime

from sose.examples.logistics.intake_chart import DELIVERY, READING
from sose.examples.storefront_delivery import StorefrontDelivery
from tests.support.storefront import COMPRESSED, of_type
from tests.support.storefront_fulfillment import INTAKE, WORKLOAD

# Routes in minutes, so a two-and-a-half-hour cut sees deliveries on time, late
# (held up past a short promise) and still on their way; freight bills arrive
# from right after the hand-over to well past the cut.
LOGISTICS = {
    "carriers": [
        {"key": "swift", "weight": 2.0, "promised_transit": "PT35M",
         "freight_base_minor": 1500, "freight_per_unit_minor": 250},
        {"key": "economy", "weight": 1.0, "promised_transit": "PT50M",
         "freight_base_minor": 900, "freight_per_unit_minor": 100},
    ],
    "currency": "BRL", "hubs": ["hub-north", "hub-south"],
    "pickup_delay_min": "PT1M", "pickup_delay_max": "PT5M",
    "leg_time_min": "PT2M", "leg_time_max": "PT8M",
    "delay_probability": 0.2, "delay_min": "PT20M", "delay_max": "PT60M",
    "carrier_change_probability": 0.3,
    "freight_delay_min": "PT5M", "freight_delay_max": "PT3H",
}
TRIGGERS = 30
# #1058: the same routes, more often held up, most held-up legs recording a problem
# on the way; the cut sees troubled shipments delivered and still on their way.
EXCEPTIONS = {**LOGISTICS, "delay_probability": 0.3, "delay_min": "PT10M", "delay_max": "PT30M",
              "route_exceptions": {"probability": 0.8,
                                   "reasons": ["weather", "vehicle_breakdown", "sorting_backlog"]}}

# #1059: the same problems, half of which reach another shipment at the same hub or
# with the same carrier within minutes; the cut sees such chains end in a delivery.
SPREADING = {**EXCEPTIONS, "route_exceptions": {**EXCEPTIONS["route_exceptions"],
                                                "spread": {"probability": 0.5, "within": "PT10M"}}}

# #1060: the same routes, two readings in five reaching the job ten minutes to an hour
# late; the cut sees readings observed and not yet recorded, and a reading recorded
# after a later one of its shipment (the one before a problem that spread).
LAGGING = {**SPREADING, "recording_lag": {"probability": 0.4, "lag_min": "PT10M", "lag_max": "PT1H"}}


def chain(store) -> StorefrontDelivery:
    return StorefrontDelivery(store)


def run(store, *, triggers: int = TRIGGERS, restart_with=None, logistics=None) -> StorefrontDelivery:
    """Run the chain to the cut; ``restart_with(store)`` reopens the store before every trigger.

    ``logistics`` replaces the ``fulfillment_intake`` of ``LOGISTICS``.
    """
    current = chain(store)
    current.initialize(storefront_config=COMPRESSED, storefront_workload=WORKLOAD,
                       fulfillment_config={"storefront_intake": INTAKE},
                       logistics_config={"fulfillment_intake": logistics or LOGISTICS})
    for index in range(triggers):
        if restart_with is not None:
            store = restart_with(store)
            current = chain(store)
        current.run_trigger(f"t{index}")
    return current


def readings_by_delivery(store) -> dict[str, list]:
    """Every recorded reading, per delivery, in sequence order."""
    readings: dict[str, list] = {}
    for reading in sorted(of_type(store, READING), key=lambda r: r.attributes["sequence"]):
        readings.setdefault(reading.attributes["delivery_id"], []).append(reading)
    return readings


def at(value: str) -> datetime:
    return datetime.fromisoformat(value)


def deliveries(store) -> list:
    return of_type(store, DELIVERY)


SEED_MAP_TRIGGERS = 18


def seed_map_run(logistics=None):
    """The chain run of the seed map (``tests.support.seed_map.COMPOSED``)."""
    from sose.persistence.memory import MemoryPersistence

    store = MemoryPersistence()
    run(store, triggers=SEED_MAP_TRIGGERS, logistics=logistics)
    return store


def seed_map_exceptions_run():
    """The seed map's chain run with route exceptions (#1058)."""
    return seed_map_run(EXCEPTIONS)


def seed_map_spread_run():
    """The seed map's chain run with problems that spread (#1059)."""
    return seed_map_run(SPREADING)


def seed_map_lag_run():
    """The seed map's chain run with a recording lag (#1060)."""
    return seed_map_run(LAGGING)
