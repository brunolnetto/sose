"""The warehouse network picks the stock of fulfillment shipments (#1027, ADR-0006).

Each ``warehouse_fulfillment.shipment_shipped`` v1 boundary message (#1026,
``warehouse_fulfillment.shipment_handoff``, published to this domain) produced by
now is consumed once, through the durable boundary protocol (claim, consume,
acknowledge). The consumption creates the shipment's ``warehouse_stock_pick``
and its ``pick`` movements in the same transaction.

Every item is picked at the shipped-at instant from the shipment's origin
warehouse, as far as its position has units; the rest from the origin's
substitute warehouse, as far as that one has units. Units neither holds are
recorded as ``short`` on the pick: stock never goes below zero. An origin that is
not a warehouse of the network picks nothing, and every unit is short.
"""

from __future__ import annotations

from datetime import datetime

from sose.composition.boundary import BoundaryConsumerRegistry, BoundaryService
from sose.composition.model import BoundaryLease, DeliveryStatus
from sose.domain.entity import Entity

from .network_chart import PENDING, PICK_TYPE
from .network_stock import KEY_PREFIX, Book

CONTRACT = ("warehouse_fulfillment.shipment_shipped", 1)
SOURCE_DOMAIN = "warehouse_fulfillment"
DOMAIN = "warehouse_management"


def _take(book: Book, warehouse: str | None, sku: str, wanted: int, *, at: datetime, cause: Entity) -> int:
    position = None if warehouse is None else book.position(warehouse, sku)
    if position is None:
        return 0
    taken = min(wanted, int(position.attributes["on_hand"]))
    if taken > 0:
        book.move(position, -taken, kind="pick", at=at, cause=cause)
    return taken


class _Pick:
    """The boundary handler: pick one shipment inside the consumption transaction."""

    def __init__(self, engine, network) -> None:
        self.engine = engine
        self.substitutes = {w.name: w.substitute for w in network.warehouses}

    def _line(self, book: Book, pick: Entity, origin: str, item, at: datetime) -> dict[str, object]:
        quantity = int(item["quantity"])
        from_origin = _take(book, origin, str(item["sku"]), quantity, at=at, cause=pick)
        from_substitute = _take(book, self.substitutes.get(origin), str(item["sku"]), quantity - from_origin,
                                at=at, cause=pick)
        return {"line": int(item["line"]), "sku": str(item["sku"]), "quantity": quantity,
                "from_origin": from_origin, "from_substitute": from_substitute,
                "short": quantity - from_origin - from_substitute}

    def __call__(self, message, uow) -> str:
        payload = message.payload()
        shipment_id = str(payload["warehouse_shipment_id"])
        origin = str(payload["origin_warehouse"])
        at = datetime.fromisoformat(str(payload["shipped_at"]))
        pick = self.engine.context.entities.create(
            Entity, key=(KEY_PREFIX, "pick", shipment_id), entity_type=PICK_TYPE,
            state=PENDING, attributes={
                "warehouse_shipment_id": shipment_id, "sequence": int(payload["sequence"]),
                "storefront_order_id": str(payload["storefront_order_id"]),
                "message_id": message.message_id, "origin_warehouse": origin,
                "substitute_warehouse": self.substitutes.get(origin), "shipped_at": at.isoformat()})
        book = Book(self.engine, uow)
        lines = [self._line(book, pick, origin, item, at) for item in payload["items"]]
        units = int(payload["units"])
        if units != sum(line["quantity"] for line in lines):
            raise ValueError(f"shipment {shipment_id} declares {units} units but its items hold "
                             f"{sum(line['quantity'] for line in lines)}")
        pick.attributes.update(lines=lines, units=units, units_short=sum(line["short"] for line in lines))
        book.created(pick)
        book.save()
        return pick.id


def due_deliveries(persistence, now: datetime, *, contract: tuple[str, int] = CONTRACT,
                   source_domain: str = SOURCE_DOMAIN) -> list[tuple[datetime, object]]:
    """Unconsumed messages of ``contract`` for this domain produced by ``now``: (produced_at, delivery).

    Shipment messages by default; the p2p receipts of #1028 pass their own contract.
    """
    with persistence.transaction() as uow:
        due = []
        for delivery in uow.boundary_deliveries():
            if (delivery.destination_domain != DOMAIN or delivery.status is DeliveryStatus.CONSUMED
                    or (delivery.contract_name, delivery.contract_version) != contract):
                continue
            message = uow.get_boundary_message(delivery.message_id)
            if message.source_domain == source_domain and message.produced_at <= now:
                due.append((message.produced_at, delivery.delivery_id, delivery))
    return [(produced_at, delivery) for produced_at, _id, delivery in sorted(due, key=lambda item: item[:2])]


def lease_delivery(service: BoundaryService, delivery, *, owner_id: str, now, duration,
                   contract: tuple[str, int] = CONTRACT) -> BoundaryLease | None:
    """A fresh claim, or this owner's live claim left by an interrupted tick."""
    lease = service.claim_next(owner_id=owner_id, now=now, lease_duration=duration,
                               destination_domain=DOMAIN, accepted_contracts=frozenset({contract}),
                               message_id=delivery.message_id)
    if lease is not None or delivery.claim_owner_id != owner_id:
        return lease
    return BoundaryLease(delivery_id=delivery.delivery_id, message_id=delivery.message_id,
                         owner_id=owner_id, epoch=delivery.claim_epoch,
                         lease_expires_at=delivery.lease_expires_at)


def pick_shipment(persistence, engine, config, delivery) -> None:
    """Consume one shipment message and pick its stock."""
    now = engine.context.clock.now
    registry = BoundaryConsumerRegistry()
    registry.register(destination_domain=DOMAIN, contract_name=CONTRACT[0], contract_version=CONTRACT[1],
                      source_domain=SOURCE_DOMAIN, handler=_Pick(engine, config.network))
    service = BoundaryService(persistence)
    lease = lease_delivery(service, delivery, owner_id=engine.owner_id, now=now, duration=config.tick_step)
    if lease is not None:
        service.consume(lease=lease, registry=registry, now=now)
