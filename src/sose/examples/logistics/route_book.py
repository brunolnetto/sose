"""The routes of the received deliveries at one tick, with the cause of every reading (#1026, #1059).

A delivery's route is its own plan (:mod:`.route_plan`), plus, with
``route_exceptions.spread``, the problems that reached it from other shipments
(:mod:`.route_spread`), which needs every received delivery's plan at once.
Without ``spread`` a plan is drawn only for the deliveries asked about.

A reading's cause is the reading before it in its route, or the hand-over
boundary message for the first one; a problem that spread names the other
shipment's problem instead.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime

from sose.core.identity import deterministic_id
from sose.domain.entity import Entity

from .intake_chart import READING
from .route_plan import Reading, RoutePlan, plan
from .route_spread import Route, spread_routes

KEY_PREFIX = "logistics-fulfillment-intake"


def reading_id(shipment_id: str, sequence: int) -> str:
    """The id of a delivery's reading ``sequence``; the job's records derive the same."""
    return deterministic_id("entity", READING, KEY_PREFIX, shipment_id, sequence)


def delivery_plan(delivery: Entity, config) -> RoutePlan:
    """The delivery's own plan, drawn from the seed and its shipment."""
    attributes = delivery.attributes
    return plan(config.fulfillment_intake, seed=config.random_seed,
                shipment_id=attributes["warehouse_shipment_id"],
                handed_at=datetime.fromisoformat(attributes["handed_at"]),
                units=int(attributes["units"]), origin_warehouse=attributes["origin_warehouse"])


class RouteBook:
    """The plan, the readings and the reading causes of the received deliveries."""

    def __init__(self, config, deliveries: Iterable[Entity]) -> None:
        self.config = config
        self.deliveries = {delivery.attributes["warehouse_shipment_id"]: delivery for delivery in deliveries}
        self._plans: dict[str, RoutePlan] = {}
        exceptions = config.fulfillment_intake.route_exceptions
        self._spread = None
        if exceptions is not None and exceptions.spread is not None:
            routes = (Route(shipment_id, datetime.fromisoformat(delivery.attributes["received_at"]),
                            self.plan(shipment_id).readings)
                      for shipment_id, delivery in self.deliveries.items())
            self._spread = spread_routes(routes, exceptions.spread, hubs=config.fulfillment_intake.hubs,
                                         seed=config.random_seed)

    def plan(self, shipment_id: str) -> RoutePlan:
        if shipment_id not in self._plans:
            self._plans[shipment_id] = delivery_plan(self.deliveries[shipment_id], self.config)
        return self._plans[shipment_id]

    def readings(self, shipment_id: str) -> tuple[Reading, ...]:
        if self._spread is None:
            return self.plan(shipment_id).readings
        return self._spread[shipment_id]

    def _spread_cause(self, reading: Reading) -> str:
        source, key = reading.cause
        (sequence,) = (other.sequence for other in self.readings(source) if other.key == key)
        return reading_id(source, sequence)

    def causes(self, shipment_id: str) -> list[str]:
        """The ``causation_id`` of each reading of the delivery, in sequence order."""
        cause, causes = self.deliveries[shipment_id].attributes["message_id"], []
        for reading in self.readings(shipment_id):
            causes.append(cause if reading.cause is None else self._spread_cause(reading))
            cause = reading_id(shipment_id, reading.sequence)
        return causes
