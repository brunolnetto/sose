"""Logistics delivers the shipments Warehouse Fulfillment hands over (#1026, ADR-0006).

Opt-in through ``fulfillment_intake`` in the configuration. The job then has no
reference shipment, queues or courier: at each tick it

1. consumes, in departure order, every ``warehouse_fulfillment.shipment_shipped``
   v1 boundary message produced by then, through the durable boundary protocol
   (claim, consume, acknowledge), creating one ``logistics_delivery`` per
   shipment in the same transaction, so no shipment is received twice;
2. advances every delivery to the tick's logical time: a delivery received is
   ``hand_over``\\ ed; each reading of its route (:mod:`.route_book`) whose
   due time the clock has reached is recorded as a ``logistics_route_reading``
   and moves the delivery when it is a pickup, a last-mile or a delivery reading; the freight bill, once its billing time is
   reached, is recorded as a ``logistics_freight_charge``.

Each record keeps two times apart: the logical instant of the fact
(``observed_at`` of a reading, ``billed_at`` of a bill, ``handed_at`` of a
delivery) and the tick it reached the job, which is the ``entered_at`` of its
exported state entry. A reading is due at its observation time, or with the
opt-in ``recording_lag`` (#1060) at the later of its drawn arrival and the
instant its cause is due, so it is never recorded before its cause. A reading
that causes no later one (the one before a problem that spread) can then be
recorded after later readings; ``sequence`` keeps the observation order. The
delivery's state is the furthest one its recorded readings reach: a moving
reading takes it there through every state before it, in the same tick, and a
late reading of an earlier stop moves nothing.

Each reading names its cause in ``causation_id``: the reading before it, or the
hand-over boundary message for the first one. An ``exception`` reading (opt-in
``route_exceptions``, #1058) is one link of that chain: caused by the reading
before it, it causes the next one; it does not move the delivery. A problem that
spread from another shipment (``route_exceptions.spread``, #1059,
:mod:`.route_spread`) names that shipment's problem instead. Every cause is
strictly earlier than its effect, so the causal graph has no cycle, across
deliveries too. The routes and causes come from :class:`.route_book.RouteBook`.

A delivery's freight is unknown, and absent, until its bill is recorded. Every
step is idempotent (records are saved once, a command runs at most once), so a
retried or restarted tick continues where the durable state stands.
"""

from __future__ import annotations

from sose.composition.boundary import BoundaryConsumerRegistry, BoundaryService
from sose.composition.model import BoundaryLease
from sose.core.entity_reads import entity_reads_of
from sose.core.identity import deterministic_id
from sose.domain.entity import Entity

from ..boundary_handoff import due_deliveries as shared_due_deliveries
from ..boundary_handoff import lease_delivery
from .intake_chart import DELIVERY, FREIGHT, READING
from .route_book import KEY_PREFIX, RouteBook, delivery_plan, reading_id
from .route_plan import DELIVERY_EVENTS, Reading, RoutePlan

CONTRACT = ("warehouse_fulfillment.shipment_shipped", 1)
SOURCE_DOMAIN = "warehouse_fulfillment"
DOMAIN = "logistics"


def _create(engine, entity_type: str, key: tuple[object, ...], attributes) -> Entity:
    return engine.context.entities.create(Entity, key=(KEY_PREFIX, *key), entity_type=entity_type,
                                          state="pending", attributes=attributes)


def freight_id(shipment_id: str) -> str:
    """The id of a delivery's freight charge; ``_create`` derives the same."""
    return deterministic_id("entity", FREIGHT, KEY_PREFIX, shipment_id)


def reading_attributes(delivery_id: str, reading: Reading, cause: str) -> dict[str, object]:
    """A reading record's attributes; ``reason`` only on an ``exception`` reading (#1058)."""
    attributes: dict[str, object] = {
        "delivery_id": delivery_id, "sequence": reading.sequence, "kind": reading.kind,
        "location": reading.location, "carrier": reading.carrier,
        "observed_at": reading.observed_at.isoformat(), "causation_id": cause}
    if reading.reason is not None:
        attributes["reason"] = reading.reason
    return attributes


def _settled(persistence, delivery: Entity, book: RouteBook) -> bool:
    """Delivered and billed, and with a recording lag every reading recorded: nothing is left to record."""
    if delivery.state != "delivered":
        return False
    reads = entity_reads_of(persistence)
    shipment_id = delivery.attributes["warehouse_shipment_id"]
    charge = reads.entity(FREIGHT, freight_id(shipment_id))
    if charge is None or charge.state != "billed":
        return False
    return book.config.fulfillment_intake.recording_lag is None or all(
        reads.entity(READING, reading_id(shipment_id, reading.sequence)) is not None
        for reading in book.readings(shipment_id))


class _Receive:
    """The boundary handler: receive one shipment inside the consumption transaction."""

    def __init__(self, engine, config) -> None:
        self.engine, self.config = engine, config

    def __call__(self, message, uow) -> str:
        payload = message.payload()
        shipment_id = str(payload["warehouse_shipment_id"])
        if int(payload["units"]) < 1:
            raise ValueError(f"warehouse shipment {shipment_id} has a non-positive number of units: "
                             f"{payload['units']}")
        delivery = _create(self.engine, DELIVERY, (shipment_id,), {
            "warehouse_shipment_id": shipment_id,
            "storefront_order_id": payload["storefront_order_id"],
            "shipment_sequence": payload["sequence"], "origin_warehouse": payload["origin_warehouse"],
            "message_id": message.message_id, "correlation_id": message.correlation_id,
            "handed_at": payload["shipped_at"], "received_at": self.engine.context.clock.now.isoformat(),
            "units": payload["units"], "items": payload["items"]})
        route = delivery_plan(delivery, self.config)
        delivery.attributes.update(carrier=route.carrier.key, promised_at=route.promised_at.isoformat())
        uow.save_entity(delivery)
        return delivery.id


def due_deliveries(persistence, now) -> list:
    """Unconsumed shipment departures for this domain produced by ``now``, in departure order."""
    return [delivery for _at, delivery in shared_due_deliveries(persistence, now, domain=DOMAIN, contract=CONTRACT,
                                                                 source_domain=SOURCE_DOMAIN)]


def _lease(service: BoundaryService, delivery, *, owner_id: str, now, duration) -> BoundaryLease | None:
    """A fresh claim, or this owner's live claim left by an interrupted tick."""
    return lease_delivery(service, delivery, domain=DOMAIN, contract=CONTRACT, owner_id=owner_id, now=now,
                          duration=duration)


def receive_shipments(persistence, engine, config) -> int:
    """Receive every shipment departure due by now; return how many were received."""
    now = engine.context.clock.now
    registry = BoundaryConsumerRegistry()
    registry.register(destination_domain=DOMAIN, contract_name=CONTRACT[0], contract_version=CONTRACT[1],
                      source_domain=SOURCE_DOMAIN, handler=_Receive(engine, config))
    service = BoundaryService(persistence)
    received = 0
    for delivery in due_deliveries(persistence, now):
        lease = _lease(service, delivery, owner_id=engine.owner_id, now=now, duration=config.tick_step)
        if lease is None:
            continue
        service.consume(lease=lease, registry=registry, now=now)
        received += 1
    return received


# The delivery's states in route order: a delivery event is due while the delivery
# is still before the state it enters.
_PROGRESS = ("pending", "handed_over", "in_transit", "out_for_delivery", "delivered")
_ENTERS = {"hand_over": "handed_over", "pick_up": "in_transit", "send_out": "out_for_delivery",
           "deliver": "delivered"}
_ROUTE_EVENTS = ("pick_up", "send_out", "deliver")


class _Advance:
    """Bring one delivery's records up to the tick's logical time."""

    def __init__(self, persistence, engine, config, book: RouteBook) -> None:
        self.persistence, self.engine, self.config, self.book = persistence, engine, config, book
        self.now = engine.context.clock.now

    def _act(self, target: Entity, event: str, correlation_id: str) -> None:
        command = self.engine.context.commands.create(event, target=target, correlation_id=correlation_id,
                                                      key=(KEY_PREFIX, target.id, event))
        self.engine.dispatch(command, once=True)

    def _move(self, delivery: Entity, event: str, correlation_id: str) -> None:
        """Fire a delivery event unless the delivery already entered its state."""
        if _PROGRESS.index(delivery.state) < _PROGRESS.index(_ENTERS[event]):
            self._act(delivery, event, correlation_id)
            delivery.state = _ENTERS[event]

    def _record(self, entity: Entity, event: str, correlation_id: str) -> None:
        """Save a new pending record once, then move it to its first state."""
        stored = entity_reads_of(self.persistence).entity(entity.entity_type, entity.id)
        if stored is not None and stored.state != "pending":
            return
        if stored is None:
            with self.persistence.transaction(owner_id=self.engine.owner_id) as uow:
                uow.save_entity(entity)
        self._act(entity, event, correlation_id)

    def _reach(self, delivery: Entity, event: str, correlation_id: str) -> None:
        """Move the delivery to the state ``event`` enters, through every state before it (#1060)."""
        for step in _ROUTE_EVENTS[:_ROUTE_EVENTS.index(event) + 1]:
            self._move(delivery, step, correlation_id)

    def _readings(self, delivery: Entity, shipment_id: str, correlation_id: str) -> None:
        book = self.book
        for reading, cause, due in zip(book.readings(shipment_id), book.causes(shipment_id), book.due(shipment_id),
                                       strict=True):
            if due > self.now:
                continue
            record = _create(self.engine, READING, (shipment_id, reading.sequence),
                             reading_attributes(delivery.id, reading, cause))
            self._record(record, "record", correlation_id)
            event = DELIVERY_EVENTS.get(reading.kind)
            if event is not None:
                self._reach(delivery, event, correlation_id)

    def _freight(self, delivery: Entity, route: RoutePlan, correlation_id: str) -> None:
        if route.freight_billed_at > self.now:
            return
        record = _create(self.engine, FREIGHT, (delivery.attributes["warehouse_shipment_id"],), {
            "delivery_id": delivery.id, "carrier": route.carrier.key,
            "amount_minor": route.freight_amount_minor, "currency": self.config.fulfillment_intake.currency,
            "billed_at": route.freight_billed_at.isoformat()})
        self._record(record, "bill", correlation_id)

    def __call__(self, delivery: Entity) -> None:
        correlation_id = delivery.attributes["correlation_id"]
        self._move(delivery, "hand_over", correlation_id)
        shipment_id = delivery.attributes["warehouse_shipment_id"]
        self._readings(delivery, shipment_id, correlation_id)
        self._freight(delivery, self.book.plan(shipment_id), correlation_id)


def advance_deliveries(persistence, engine, config) -> None:
    """Record every reading and freight bill due by now, delivery by delivery."""
    received = [entity for entity in entity_reads_of(persistence).entities() if entity.entity_type == DELIVERY]
    book = RouteBook(config, received)
    advance = _Advance(persistence, engine, config, book)
    deliveries = sorted((entity for entity in received if not _settled(persistence, entity, book)),
                        key=lambda entity: (entity.attributes["handed_at"], entity.id))
    for delivery in deliveries:
        advance(delivery)


def reconcile_intake(persistence, engine, config) -> None:
    """One tick of the population mode: receive the new shipments, then advance every delivery."""
    receive_shipments(persistence, engine, config)
    advance_deliveries(persistence, engine, config)
