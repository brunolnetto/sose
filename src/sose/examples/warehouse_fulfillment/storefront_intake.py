"""Warehouse Fulfillment receives the storefront's released orders (#1025, ADR-0006).

Opt-in through ``storefront_intake`` in the configuration. The job then has no
order of its own and no arrival process: at each tick it consumes, in release
order, every ``storefront.order_released`` v1 boundary message produced by then,
through the durable boundary protocol (claim, consume, acknowledge). The
consumption and everything it creates commit in one transaction, so a retried
or restarted tick never receives an order twice.

Receiving an order (at the tick's logical time, never before its release):

- creates the ``warehouse_storefront_order``, with the storefront order id, the
  release time, the boundary message id and the items (``line``, SKU key and
  quantity, the storefront's own keys);
- plans its shipments from ``origin_warehouse``, or from one of
  ``origin_warehouses`` drawn per order when they are set (#1027). A line of
  two or more units is split with probability ``split_probability``; its first
  part is drawn in ``[1, quantity - 1]``. Shipment 1 carries every unsplit
  line and every first part and leaves ``handling_time`` after receipt;
  shipment 2 carries the back-ordered rest and leaves after a delay drawn per
  order;
- schedules each shipment's ``ship`` and the order's ``ship_partially`` /
  ``ship_fully`` at those exact times, and the order's ``receive`` and each
  shipment's ``plan`` at the receipt instant (#1029): the canonical export
  carries an entity from its first transition, so an exported order never
  names a shipment the export lacks.

Draws are counter draws from ``random_seed``, keyed by the stream
``warehouse_fulfillment/storefront_intake``, the storefront order and its line;
they never depend on the tick or on how the run was restarted.
"""

from __future__ import annotations

from datetime import timedelta

from sose.composition.boundary import BoundaryConsumerRegistry, BoundaryService
from sose.composition.model import BoundaryLease, DeliveryStatus
from sose.core.randomness import CounterRandomSource
from sose.domain.entity import Entity

from .intake_chart import INTAKE_ORDER_TYPE, SHIPMENT_TYPE

CONTRACT = ("storefront.order_released", 1)
SOURCE_DOMAIN = "storefront"
DOMAIN = "warehouse_fulfillment"
STREAM = "warehouse_fulfillment/storefront_intake"
KEY_PREFIX = "warehouse-storefront-intake"


def _uniform(seed: int, entity_id: tuple[object, ...], mechanism: str) -> float:
    return CounterRandomSource(root_seed=seed).uniform(stream=STREAM, entity_id=entity_id,
                                                       mechanism=mechanism)


def split_items(items, *, storefront_order_id: str, intake, seed: int) -> tuple[list, list]:
    """The items of shipment 1 and the back-ordered items of shipment 2."""
    first, later = [], []
    for item in items:
        quantity = int(item["quantity"])
        if quantity < 1:
            raise ValueError(f"storefront order {storefront_order_id} line {item['line']} has a "
                             f"non-positive quantity: {quantity}")
        key = (INTAKE_ORDER_TYPE, storefront_order_id, int(item["line"]))
        head = quantity
        if quantity >= 2 and _uniform(seed, key, "split") < intake.split_probability:
            head = 1 + min(int(_uniform(seed, key, "first_part") * (quantity - 1)), quantity - 2)
        first.append({**item, "quantity": head})
        if head < quantity:
            later.append({**item, "quantity": quantity - head})
    return first, later


def origin_warehouse(intake, *, storefront_order_id: str, seed: int) -> str:
    """The warehouse an order's shipments leave from."""
    origins = intake.origin_warehouses
    if origins is None:
        return intake.origin_warehouse
    u = _uniform(seed, (INTAKE_ORDER_TYPE, storefront_order_id), "origin")
    return origins[min(int(u * len(origins)), len(origins) - 1)]


def backorder_delay(intake, *, storefront_order_id: str, seed: int) -> timedelta:
    u = _uniform(seed, (INTAKE_ORDER_TYPE, storefront_order_id), "backorder_delay")
    return intake.backorder_delay_min + (intake.backorder_delay_max - intake.backorder_delay_min) * u


class _Receive:
    """The boundary handler: receive one released order inside the consumption transaction."""

    def __init__(self, engine, intake, seed: int) -> None:
        self.engine, self.intake, self.seed = engine, intake, seed

    def _create(self, entity_type: str, key: tuple[object, ...], state: str, attributes) -> Entity:
        return self.engine.context.entities.create(Entity, key=(KEY_PREFIX, *key), entity_type=entity_type,
                                                   state=state, attributes=attributes)

    def _command(self, target: Entity, event: str, due_at, correlation_id: str):
        return self.engine.context.commands.create(event, target=target, due_at=due_at,
                                                   correlation_id=correlation_id,
                                                   key=(KEY_PREFIX, target.id, event))

    def __call__(self, message, uow) -> str:
        payload = message.payload()
        storefront_order_id = str(payload["storefront_order_id"])
        now = self.engine.context.clock.now
        origin = origin_warehouse(self.intake, storefront_order_id=storefront_order_id, seed=self.seed)
        first, later = split_items(payload["items"], storefront_order_id=storefront_order_id,
                                   intake=self.intake, seed=self.seed)
        departures = [(first, now + self.intake.handling_time)]
        if later:
            departures.append((later, now + backorder_delay(
                self.intake, storefront_order_id=storefront_order_id, seed=self.seed)))
        order = self._create(INTAKE_ORDER_TYPE, (storefront_order_id,), "pending", {
            "storefront_order_id": storefront_order_id, "message_id": message.message_id,
            "released_at": payload["released_at"], "received_at": now.isoformat(),
            "origin_warehouse": origin, "items": payload["items"]})
        shipments, commands = [], [self._command(order, "receive", now, message.correlation_id)]
        for sequence, (items, leaves_at) in enumerate(departures, start=1):
            shipment = self._create(SHIPMENT_TYPE, (storefront_order_id, sequence), "pending", {
                "order_id": order.id, "storefront_order_id": storefront_order_id, "sequence": sequence,
                "origin_warehouse": origin, "planned_ship_at": leaves_at.isoformat(),
                "items": items, "units": sum(int(item["quantity"]) for item in items)})
            shipments.append(shipment)
            commands.append(self._command(shipment, "plan", now, message.correlation_id))
            commands.append(self._command(shipment, "ship", leaves_at, message.correlation_id))
        order.attributes["shipment_ids"] = [shipment.id for shipment in shipments]
        events = ("ship_partially", "ship_fully") if later else ("ship_fully",)
        commands.extend(self._command(order, event, leaves_at, message.correlation_id)
                        for event, (_items, leaves_at) in zip(events, departures, strict=True))
        for entity in (order, *shipments):
            uow.save_entity(entity)
        self.engine.scheduler.schedule_in(uow, tuple(commands))
        return order.id


def due_deliveries(persistence, now) -> list:
    """Unconsumed storefront releases for this domain produced by ``now``, in release order."""
    with persistence.transaction() as uow:
        due = []
        for delivery in uow.boundary_deliveries():
            if (delivery.destination_domain != DOMAIN or delivery.status is DeliveryStatus.CONSUMED
                    or (delivery.contract_name, delivery.contract_version) != CONTRACT):
                continue
            message = uow.get_boundary_message(delivery.message_id)
            if message.source_domain == SOURCE_DOMAIN and message.produced_at <= now:
                due.append((message.produced_at, delivery.delivery_id, delivery))
    return [delivery for *_order, delivery in sorted(due, key=lambda item: item[:2])]


def _lease(service: BoundaryService, delivery, *, owner_id: str, now, duration) -> BoundaryLease | None:
    """A fresh claim, or this owner's live claim left by an interrupted tick."""
    lease = service.claim_next(owner_id=owner_id, now=now, lease_duration=duration,
                               destination_domain=DOMAIN, accepted_contracts=frozenset({CONTRACT}),
                               message_id=delivery.message_id)
    if lease is not None or delivery.claim_owner_id != owner_id:
        return lease
    return BoundaryLease(delivery_id=delivery.delivery_id, message_id=delivery.message_id,
                         owner_id=owner_id, epoch=delivery.claim_epoch,
                         lease_expires_at=delivery.lease_expires_at)


def reconcile_intake(persistence, engine, config) -> int:
    """Receive every release due by now; return how many orders were received."""
    now = engine.context.clock.now
    registry = BoundaryConsumerRegistry()
    registry.register(destination_domain=DOMAIN, contract_name=CONTRACT[0], contract_version=CONTRACT[1],
                      source_domain=SOURCE_DOMAIN,
                      handler=_Receive(engine, config.storefront_intake, config.random_seed))
    service = BoundaryService(persistence)
    received = 0
    for delivery in due_deliveries(persistence, now):
        lease = _lease(service, delivery, owner_id=engine.owner_id, now=now, duration=config.tick_step)
        if lease is None:
            continue
        service.consume(lease=lease, registry=registry, now=now)
        received += 1
    return received
