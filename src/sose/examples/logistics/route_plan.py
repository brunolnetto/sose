"""The route of one delivery, drawn from the seed and the shipment alone (#1026).

A delivery's whole route is a pure function of ``random_seed``, the
fulfillment shipment and the configured ``FulfillmentIntake``: counter draws on
stream :data:`STREAM`, keyed by ``("logistics_delivery", <warehouse shipment
id>)`` and a named mechanism. It never depends on the tick or on how the run was
restarted, so the job can rebuild it at every tick and record each reading the
first time the clock reaches it.

Readings, at strictly increasing instants, the first strictly after the
hand-over (the shipment's departure from the warehouse):

1. ``picked_up`` at the origin warehouse, by the carrier;
2. ``hub_arrival`` at the drawn hub;
3. ``carrier_handoff`` at the hub, only when another carrier takes the last
   mile (``carrier_change_probability``);
4. ``hub_departure`` at the hub;
5. ``out_for_delivery`` on the last mile;
6. ``delivered`` at the destination: exactly one, and the last.

Each leg after the pickup lasts a draw in ``[leg_time_min, leg_time_max]``,
plus a held-up delay in ``[delay_min, delay_max]`` with ``delay_probability``.
The promise is the hand-over plus the first carrier's ``promised_transit``. The
freight is the first carrier's tariff, in integer minor units, billed after a
draw in ``[freight_delay_min, freight_delay_max]``.
"""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import accumulate

from sose.core.randomness import CounterRandomSource

from .intake_chart import DELIVERY
from .intake_config import CarrierSpec, FulfillmentIntake

STREAM = "logistics/fulfillment_intake"
DESTINATION = "destination"
# Readings that move the delivery itself, by the delivery event they fire.
# A route has at most six readings: five, plus a carrier hand-off.
MAX_READINGS = 6
DELIVERY_EVENTS = {"picked_up": "pick_up", "out_for_delivery": "send_out", "delivered": "deliver"}


@dataclass(frozen=True, slots=True)
class Reading:
    sequence: int
    kind: str
    location: str
    carrier: str
    observed_at: datetime


@dataclass(frozen=True, slots=True)
class RoutePlan:
    carrier: CarrierSpec
    promised_at: datetime
    readings: tuple[Reading, ...]
    freight_amount_minor: int
    freight_billed_at: datetime


class _Draws:
    def __init__(self, seed: int, shipment_id: str) -> None:
        self.source = CounterRandomSource(root_seed=seed)
        self.key = (DELIVERY, shipment_id)

    def uniform(self, mechanism: str) -> float:
        return self.source.uniform(stream=STREAM, entity_id=self.key, mechanism=mechanism)

    def span(self, mechanism: str, low: timedelta, high: timedelta) -> timedelta:
        """A duration in ``[low, high]``, whole seconds above ``low``."""
        return low + timedelta(seconds=int((high - low).total_seconds() * self.uniform(mechanism)))


def choose_carrier(u: float, carriers: tuple[CarrierSpec, ...]) -> CarrierSpec:
    """The carrier ``u`` selects by weight, in configured order."""
    cumulative = list(accumulate(carrier.weight for carrier in carriers))
    return carriers[min(bisect_right(cumulative, u * cumulative[-1]), len(carriers) - 1)]


def _last_mile_carrier(draws: _Draws, intake: FulfillmentIntake, first: CarrierSpec) -> CarrierSpec:
    others = tuple(carrier for carrier in intake.carriers if carrier.key != first.key)
    if not others or draws.uniform("carrier_change") >= intake.carrier_change_probability:
        return first
    return choose_carrier(draws.uniform("last_mile_carrier"), others)


def _leg(draws: _Draws, intake: FulfillmentIntake, index: int) -> timedelta:
    duration = draws.span(f"leg:{index}", intake.leg_time_min, intake.leg_time_max)
    if draws.uniform(f"delay:{index}") < intake.delay_probability:
        duration += draws.span(f"delay_length:{index}", intake.delay_min, intake.delay_max)
    return duration


def _stops(hub: str, first: str, last: str):
    """The route's readings after the pickup, as (kind, location, carrier)."""
    handoff = [("carrier_handoff", hub, last)] if last != first else []
    return [("hub_arrival", hub, first), *handoff, ("hub_departure", hub, last),
            ("out_for_delivery", DESTINATION, last), ("delivered", DESTINATION, last)]


def plan(intake: FulfillmentIntake, *, seed: int, shipment_id: str, handed_at: datetime,
         units: int, origin_warehouse: str) -> RoutePlan:
    """The drawn route, promise and freight of one delivery."""
    draws = _Draws(seed, shipment_id)
    first = choose_carrier(draws.uniform("carrier"), intake.carriers)
    last = _last_mile_carrier(draws, intake, first)
    hub = intake.hubs[min(int(draws.uniform("hub") * len(intake.hubs)), len(intake.hubs) - 1)]
    at = handed_at + draws.span("pickup_delay", intake.pickup_delay_min, intake.pickup_delay_max)
    readings = [Reading(1, "picked_up", origin_warehouse, first.key, at)]
    for index, (kind, location, carrier) in enumerate(
            _stops(hub, first.key, last.key), start=1):
        at += _leg(draws, intake, index)
        readings.append(Reading(index + 1, kind, location, carrier, at))
    billed_at = handed_at + draws.span("freight_delay", intake.freight_delay_min, intake.freight_delay_max)
    return RoutePlan(carrier=first, promised_at=handed_at + first.promised_transit,
                     readings=tuple(readings),
                     freight_amount_minor=first.freight_base_minor + first.freight_per_unit_minor * units,
                     freight_billed_at=billed_at)
