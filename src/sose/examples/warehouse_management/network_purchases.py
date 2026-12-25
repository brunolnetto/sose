"""The warehouse network books what P2P reports about its purchased replenishments (#1028, ADR-0006).

Only with ``network.purchasing`` set: the job id of the Procure-to-Pay job, with a
supplier population, that buys the network's supplier replenishments. Such a
replenishment is placed without a lead time (``due_at`` null) and handed to P2P by
a ``warehouse_management.replenishment_ordered`` v1 boundary message
(``replenishment_handoff``). P2P answers each one with one of two messages,
published to this domain (``p2p.receipt_handoff``), each consumed once through the
durable boundary protocol (claim, consume, acknowledge):

- ``p2p.goods_received`` v1: the consumption books, in the same transaction, the
  replenishment's ``receipt`` movement and releases its ``on_order``. Its
  ``due_at`` becomes the reported receipt time and its ``received_at`` the
  movement's instant. The two are equal unless another movement was booked at a
  later instant first (a receipt message consumed late): the ledger's ``moved_at``
  never decreases along ``sequence``, so the stock rebuilt from the movements
  stays the stock the network held, and the receipt is booked at that later
  instant;
- ``p2p.purchase_declined`` v1 (no supplier under contract): the consumption
  cancels the replenishment (``cancelled_at``, and the decline's ``retry_at``: the
  next start of a contract for the SKU, or null when none starts later) and
  releases its ``on_order``. The ledger holds the position until ``retry_at``
  (for good when it is null), so it reorders at the next contract start instead
  of every tick; the hold commits with the consumption, so a restarted run keeps
  it.

Either way the replenishment's transition (``receive`` or ``cancel``) is durable
work scheduled at the tick's instant in the consumption transaction, run at once
after the commit; after a crash in between, the recovered tick runs it at the same
instant first. A message that does not match an open purchased replenishment
(unknown, already settled, not purchased, or another warehouse, SKU or quantity)
is refused.
"""

from __future__ import annotations

import json
from datetime import datetime

from sose.composition.boundary import BoundaryConsumerRegistry, BoundaryService
from sose.core.durable import DurableScheduledItem

from .network_chart import REPLENISHMENT_TYPE
from .network_intake import DOMAIN, due_deliveries, lease_delivery
from .network_stock import Book, _command

RECEIVED = ("p2p.goods_received", 1)
DECLINED = ("p2p.purchase_declined", 1)
SOURCE_DOMAIN = "p2p"


def check_purchasing(persistence, network) -> None:
    """Refuse a purchasing network that no P2P job with a population would ever serve.

    ``network.purchasing`` must name an initialized ``p2p`` job with a
    ``population``, and every SKU a supplier replenishes must have at least one
    contract in it: otherwise its reorders would be declined forever.
    """
    state = persistence.job_state(network.purchasing)
    if state is None or state.domain_name != SOURCE_DOMAIN:
        raise ValueError(f"network.purchasing={network.purchasing!r} names no p2p job initialized before "
                         "this one: run it with ProcuredFulfillmentNetwork")
    population = json.loads(state.config_json).get("population")
    if population is None:
        raise ValueError(f"network.purchasing={network.purchasing!r} names a p2p job without a population")
    contracted = {contract["sku"] for contract in population["contracts"]}
    for index, line in enumerate(network.stock):
        if line.replenish_from is None and line.sku not in contracted:
            raise ValueError(f"network.stock[{index}].sku {line.sku!r} is replenished by its supplier, but no "
                             f"contract of p2p job {network.purchasing!r} covers it")


def _open_order(book: Book, payload):
    replenishment_id = payload["replenishment_id"]
    order = book.get(REPLENISHMENT_TYPE, str(replenishment_id))
    if order is None or order.state != "ordered" or order.attributes["applied"]:
        raise ValueError(f"message for replenishment {replenishment_id} finds no open order")
    values = order.attributes
    if values["due_at"] is not None:
        raise ValueError(f"replenishment {replenishment_id} was not purchased through p2p")
    expected = (values["warehouse"], values["sku"], int(values["quantity"]))
    reported = (str(payload["warehouse"]), str(payload["sku"]), int(payload["quantity"]))
    if reported != expected:
        raise ValueError(f"message for replenishment {replenishment_id} reports {reported}, the order is {expected}")
    return order


class _Settle:
    """The boundary handler: settle one purchased replenishment inside the consumption transaction."""

    def __init__(self, engine, event: str) -> None:
        self.engine, self.event = engine, event
        self.transition: DurableScheduledItem | None = None

    def _book(self, book: Book, order, payload) -> None:
        values = order.attributes
        position = book.position(values["warehouse"], values["sku"])
        quantity = int(values["quantity"])
        position.attributes["on_order"] = int(position.attributes["on_order"]) - quantity
        book.touch(position)
        if self.event == "cancel":
            retry_at = payload["retry_at"]
            values.update(cancelled_at=self.engine.context.clock.now.isoformat(), retry_at=retry_at)
            book.ledger.attributes["held"] = {**book.ledger.attributes.get("held", {}), position.id: retry_at}
            return
        received_at = datetime.fromisoformat(str(payload["received_at"]))
        moved_at = book.move(position, quantity, kind="receipt", at=received_at, cause=order)
        values.update(due_at=received_at.isoformat(), received_at=moved_at.isoformat())

    def __call__(self, message, uow) -> str:
        payload = message.payload()
        book = Book(self.engine, uow)
        order = _open_order(book, payload)
        self._book(book, order, payload)
        order.attributes["applied"] = True
        book.touch(order)
        book.ledger.attributes["open_orders"] = [
            pair for pair in book.ledger.attributes["open_orders"] if pair[1] != order.id]
        book.save()
        command = _command(self.engine, order, self.event, self.engine.context.clock.now)
        (work,) = self.engine.scheduler.schedule_in(uow, (command,))
        self.transition = DurableScheduledItem(work=work, command=command)
        return order.id


def due_settlements(persistence, now: datetime) -> list[tuple[datetime, tuple[str, int], object]]:
    """Unconsumed p2p receipt and decline messages for this domain produced by ``now``."""
    return [(at, contract, delivery) for contract in (RECEIVED, DECLINED)
            for at, delivery in due_deliveries(persistence, now, contract=contract, source_domain=SOURCE_DOMAIN)]


def settle_purchase(persistence, engine, config, contract: tuple[str, int], delivery) -> None:
    """Consume one p2p receipt or decline, book it, then fire the replenishment's transition."""
    now = engine.context.clock.now
    handler = _Settle(engine, "receive" if contract == RECEIVED else "cancel")
    registry = BoundaryConsumerRegistry()
    registry.register(destination_domain=DOMAIN, contract_name=contract[0], contract_version=contract[1],
                      source_domain=SOURCE_DOMAIN, handler=handler)
    service = BoundaryService(persistence)
    lease = lease_delivery(service, delivery, owner_id=engine.owner_id, now=now, duration=config.tick_step,
                           contract=contract)
    if lease is None:
        return
    service.consume(lease=lease, registry=registry, now=now)
    if handler.transition is not None:
        engine.dispatch_scheduled(handler.transition)
