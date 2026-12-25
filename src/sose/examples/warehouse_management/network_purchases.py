"""The warehouse network books the receipts of its purchased replenishments (#1028, ADR-0006).

Only with ``network.purchasing="p2p"``. A supplier replenishment is then placed
without a lead time (``due_at`` null) and handed to Procure-to-Pay by a
``warehouse_management.replenishment_ordered`` v1 boundary message
(``replenishment_handoff``). Each ``p2p.goods_received`` v1 message
(``p2p.receipt_handoff``, published to this domain) produced by now is consumed
once, through the durable boundary protocol (claim, consume, acknowledge). The
consumption books, in the same transaction, the replenishment's ``receipt``
movement at the reported ``received_at`` (or at the last movement's instant, if
later: ``moved_at`` never decreases), sets its ``due_at`` to that receipt time and
its ``received_at`` to the movement's instant, and schedules its ``receive``
transition as durable work at the tick's instant, run at once after the commit.
After a crash in between, the recovered tick runs it at the same instant first.

A receipt that does not match its replenishment (unknown, already received, not
purchased, or another warehouse, SKU or quantity) is refused.
"""

from __future__ import annotations

from datetime import datetime

from sose.composition.boundary import BoundaryConsumerRegistry, BoundaryService
from sose.core.durable import DurableScheduledItem

from .network_chart import REPLENISHMENT_TYPE
from .network_intake import DOMAIN, due_deliveries, lease_delivery
from .network_stock import Book, _command

CONTRACT = ("p2p.goods_received", 1)
SOURCE_DOMAIN = "p2p"


def _check(order, payload) -> None:
    replenishment_id = payload["replenishment_id"]
    if order is None or order.state != "ordered" or order.attributes["applied"]:
        raise ValueError(f"receipt of replenishment {replenishment_id} finds no open order to receive")
    values = order.attributes
    if values["due_at"] is not None:
        raise ValueError(f"replenishment {replenishment_id} was not purchased through p2p")
    expected = (values["warehouse"], values["sku"], int(values["quantity"]))
    reported = (str(payload["warehouse"]), str(payload["sku"]), int(payload["quantity"]))
    if reported != expected:
        raise ValueError(f"receipt of replenishment {replenishment_id} reports {reported}, the order is {expected}")


class _Receive:
    """The boundary handler: book one purchased receipt inside the consumption transaction."""

    def __init__(self, engine) -> None:
        self.engine = engine
        self.transition: DurableScheduledItem | None = None

    def __call__(self, message, uow) -> str:
        payload = message.payload()
        book = Book(self.engine, uow)
        order = book.get(REPLENISHMENT_TYPE, str(payload["replenishment_id"]))
        _check(order, payload)
        values = order.attributes
        position = book.position(values["warehouse"], values["sku"])
        quantity = int(values["quantity"])
        received_at = datetime.fromisoformat(str(payload["received_at"]))
        position.attributes["on_order"] = int(position.attributes["on_order"]) - quantity
        moved_at = book.move(position, quantity, kind="receipt", at=received_at, cause=order)
        values.update(applied=True, due_at=received_at.isoformat(), received_at=moved_at.isoformat())
        book.ledger.attributes["open_orders"] = [
            pair for pair in book.ledger.attributes["open_orders"] if pair[1] != order.id]
        book.save()
        receive = _command(self.engine, order, "receive", self.engine.context.clock.now)
        (work,) = self.engine.scheduler.schedule_in(uow, (receive,))
        self.transition = DurableScheduledItem(work=work, command=receive)
        return order.id


def due_receipts(persistence, now: datetime) -> list[tuple[datetime, object]]:
    """Unconsumed p2p receipt messages for this domain produced by ``now``: (produced_at, delivery)."""
    return due_deliveries(persistence, now, contract=CONTRACT, source_domain=SOURCE_DOMAIN)


def receive_purchase(persistence, engine, config, delivery) -> None:
    """Consume one p2p receipt message, book its movement, then fire the order's ``receive``."""
    now = engine.context.clock.now
    handler = _Receive(engine)
    registry = BoundaryConsumerRegistry()
    registry.register(destination_domain=DOMAIN, contract_name=CONTRACT[0], contract_version=CONTRACT[1],
                      source_domain=SOURCE_DOMAIN, handler=handler)
    service = BoundaryService(persistence)
    lease = lease_delivery(service, delivery, owner_id=engine.owner_id, now=now, duration=config.tick_step,
                           contract=CONTRACT)
    if lease is None:
        return
    service.consume(lease=lease, registry=registry, now=now)
    if handler.transition is not None:
        engine.dispatch_scheduled(handler.transition)
