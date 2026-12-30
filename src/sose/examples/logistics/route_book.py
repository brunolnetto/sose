"""The routes of the received deliveries at one tick, with the cause of every reading (#1026, #1059).

A delivery's route is its own plan (:mod:`.route_plan`), plus, with
``route_exceptions.spread``, the problems that reached it from other shipments
(:mod:`.route_spread`), which needs every received delivery's plan at once.
Without ``spread`` a plan is drawn only for the deliveries asked about.

A reading's cause is the reading before it in its route, or the hand-over
boundary message for the first one; a problem that spread names the other
shipment's problem instead.

With ``recording_lag`` (#1060) a reading reaches the job a drawn lag after its
``observed_at``: with ``probability``, a lag in ``[lag_min, lag_max]`` (counter
draws ``lag:<key>`` and ``lag_length:<key>`` on stream :data:`LAG_STREAM`, keyed
by the delivery, and for a problem that spread by the other shipment too). It
is due, and recorded at the first tick that reaches it, at the later of its own
arrival and the instant its cause is due, so a reading is never recorded before
its cause, and the export never names a cause it does not hold. A reading that
is not a cause of a later one (the reading before a problem that spread) may
be recorded after that later one. Without the lag a reading is due at its
``observed_at``.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timedelta

from sose.core.identity import deterministic_id
from sose.core.randomness import CounterRandomSource
from sose.domain.entity import Entity

from .intake_chart import DELIVERY, READING
from .intake_config import RecordingLag
from .route_plan import Reading, RoutePlan, plan
from .route_spread import Route, Spreader

KEY_PREFIX = "logistics-fulfillment-intake"
LAG_STREAM = "logistics/recording_lag"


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


def recording_lag(lag: RecordingLag, *, seed: int, shipment_id: str, reading: Reading) -> timedelta:
    """How long after its observation the reading reaches the job (zero when it is not late)."""
    if reading.cause is None:
        entity_id, name = (DELIVERY, shipment_id), reading.key
    else:
        entity_id, name = (DELIVERY, shipment_id, reading.cause[0]), f"spread:{reading.cause[1]}"
    source = CounterRandomSource(root_seed=seed)
    if source.uniform(stream=LAG_STREAM, entity_id=entity_id, mechanism=f"lag:{name}") >= lag.probability:
        return timedelta(0)
    draw = source.uniform(stream=LAG_STREAM, entity_id=entity_id, mechanism=f"lag_length:{name}")
    return lag.lag_min + timedelta(seconds=int((lag.lag_max - lag.lag_min).total_seconds() * draw))


class RouteBook:
    """The plan, the readings and the reading causes of the received deliveries."""

    def __init__(self, config, deliveries: Iterable[Entity]) -> None:
        self.config = config
        self.deliveries = {delivery.attributes["warehouse_shipment_id"]: delivery for delivery in deliveries}
        self._plans: dict[str, RoutePlan] = {}
        self._due: dict[tuple[str, int], datetime] = {}
        exceptions = config.fulfillment_intake.route_exceptions
        self._spread = None
        if exceptions is not None and exceptions.spread is not None:
            routes = (Route(shipment_id, datetime.fromisoformat(delivery.attributes["received_at"]),
                            self.plan(shipment_id).readings)
                      for shipment_id, delivery in self.deliveries.items())
            self._spread = Spreader(routes, exceptions.spread, hubs=config.fulfillment_intake.hubs,
                                    seed=config.random_seed)

    def plan(self, shipment_id: str) -> RoutePlan:
        if shipment_id not in self._plans:
            self._plans[shipment_id] = delivery_plan(self.deliveries[shipment_id], self.config)
        return self._plans[shipment_id]

    def readings(self, shipment_id: str) -> tuple[Reading, ...]:
        if self._spread is None:
            return self.plan(shipment_id).readings
        return self._spread.route(shipment_id)

    def _source(self, reading: Reading) -> tuple[str, int]:
        """The shipment and the sequence of the problem a spread ``reading`` came from."""
        source, key = reading.cause
        (sequence,) = (other.sequence for other in self.readings(source) if other.key == key)
        return source, sequence

    def _spread_cause(self, reading: Reading) -> str:
        return reading_id(*self._source(reading))

    def _closure(self, shipment_id: str) -> list[str]:
        """The routes not yet filled whose due instants ``shipment_id``'s depend on, itself included."""
        needed, pending = [], [shipment_id]
        while pending:
            current = pending.pop()
            if current in needed or (current, 1) in self._due:
                continue
            needed.append(current)
            pending.extend(reading.cause[0] for reading in self.readings(current) if reading.cause is not None)
        return needed

    def _fill_due(self, lag: RecordingLag, shipment_ids: Iterable[str]) -> None:
        """The due instant of every reading of ``shipment_ids``, causes first (they are earlier)."""
        pending = sorted(((reading.observed_at, shipment_id, reading) for shipment_id in shipment_ids
                          for reading in self.readings(shipment_id)), key=lambda item: item[:2])
        for _, shipment_id, reading in pending:
            arrival = reading.observed_at + recording_lag(lag, seed=self.config.random_seed,
                                                          shipment_id=shipment_id, reading=reading)
            cause = (self._due[self._source(reading)] if reading.cause is not None
                     else self._due.get((shipment_id, reading.sequence - 1)))
            self._due[(shipment_id, reading.sequence)] = arrival if cause is None else max(arrival, cause)

    def due(self, shipment_id: str) -> list[datetime]:
        """When each reading of the delivery is due to be recorded, in sequence order."""
        lag = self.config.fulfillment_intake.recording_lag
        if lag is None:
            return [reading.observed_at for reading in self.readings(shipment_id)]
        if (shipment_id, 1) not in self._due:
            # A problem that spread is due after its cause in another route: fill those routes too.
            self._fill_due(lag, self._closure(shipment_id))
        return [self._due[(shipment_id, reading.sequence)] for reading in self.readings(shipment_id)]

    def causes(self, shipment_id: str) -> list[str]:
        """The ``causation_id`` of each reading of the delivery, in sequence order."""
        cause, causes = self.deliveries[shipment_id].attributes["message_id"], []
        for reading in self.readings(shipment_id):
            causes.append(cause if reading.cause is None else self._spread_cause(reading))
            cause = reading_id(shipment_id, reading.sequence)
        return causes
