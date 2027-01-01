"""Order to Cash collects its receivable on the card outcome it receives (#1077, ADR-0006).

Opt-in through ``card_billing`` in the configuration. The receivable that falls
due asks for a card payment: a composition publishes its ``mark_due`` transition
as ``billing.payment_requested``
(:mod:`sose.examples.cards_payments.payment_contract`). The job then no longer
collects at once: while the receivable is ``due``, each tick consumes the
``billing.payment_outcome`` v1 message sent back to ``order_to_cash``, whatever
payments domain decided it, through the durable boundary protocol (claim,
consume, acknowledge). The consumption records the outcome on the receivable
(``payment_id``, ``payment_outcome``) in the same transaction and schedules its
effect at the tick's instant:

- ``authorized``: the receivable is ``collect``\\ ed;
- ``declined``: the receivable is marked ``overdue`` and stays so; no collection
  case is opened.

The effect is durable work scheduled in the consumption transaction and
dispatched at once after it; after a crash in between, the retried tick runs it at
the same instant before anything else.
"""

from __future__ import annotations

from sose.composition.boundary import BoundaryConsumerRegistry, BoundaryService
from sose.core.durable import DurableScheduledItem

from ..boundary_handoff import due_deliveries, lease_delivery
from .records import flow_correlation_id

# The shared contract of Cards & Payments (``cards_payments.payment_contract``).
CONTRACT = ("billing.payment_outcome", 1)
DOMAIN = "order_to_cash"
RECEIVABLE = "receivable"
# outcome -> receivable transition
EFFECTS = {"authorized": "collect", "declined": "mark_overdue"}


class _Outcome:
    """The boundary handler: record one outcome on its receivable and schedule its effect."""

    def __init__(self, engine) -> None:
        self.engine = engine
        self.effect: DurableScheduledItem | None = None

    def __call__(self, message, uow) -> str:
        payload = message.payload()
        request_id, outcome = str(payload["request_id"]), str(payload["outcome"])
        receivable = uow.get_entity(RECEIVABLE, request_id)
        if payload["requester_entity_type"] != RECEIVABLE or receivable is None:
            raise ValueError(f"payment outcome {message.message_id} names no receivable of this job: {request_id}")
        if outcome not in EFFECTS:
            raise ValueError(f"payment outcome {message.message_id} is neither authorized nor declined: {outcome}")
        if receivable.state != "due":
            raise ValueError(f"receivable {request_id} is {receivable.state}; a payment outcome needs it due")
        receivable.attributes.update(payment_id=str(payload["payment_id"]), payment_outcome=outcome)
        uow.save_entity(receivable)
        now = self.engine.context.clock.now
        command = self.engine.context.commands.create(
            EFFECTS[outcome], target=receivable, due_at=now,
            correlation_id=flow_correlation_id(receivable.attributes["order_id"]),
            key=("o2c-card-billing", receivable.id, EFFECTS[outcome]))
        (work,) = self.engine.scheduler.schedule_in(uow, (command,))
        self.effect = DurableScheduledItem(work=work, command=command)
        return receivable.id


def settle_payment(persistence, engine, config, delivery) -> None:
    """Consume one payment outcome, then collect the receivable or mark it overdue."""
    now = engine.context.clock.now
    handler = _Outcome(engine)
    registry = BoundaryConsumerRegistry()
    registry.register(destination_domain=DOMAIN, contract_name=CONTRACT[0], contract_version=CONTRACT[1],
                      handler=handler)
    service = BoundaryService(persistence)
    lease = lease_delivery(service, delivery, domain=DOMAIN, contract=CONTRACT, owner_id=engine.owner_id,
                           now=now, duration=config.tick_step)
    if lease is None:
        return
    service.consume(lease=lease, registry=registry, now=now)
    if handler.effect is not None:
        engine.dispatch_scheduled(handler.effect)


def reconcile_payments(persistence, engine, config) -> None:
    """Consume every payment outcome sent back to this domain by now."""
    for _produced_at, delivery in due_deliveries(persistence, engine.context.clock.now, domain=DOMAIN,
                                                 contract=CONTRACT, source_domain=None):
        settle_payment(persistence, engine, config, delivery)
