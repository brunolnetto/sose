"""Cards & Payments authorizes or declines the payments any billing domain requests (#1077, ADR-0006).

Opt-in through ``payment_intake`` in the configuration. The job then has no
reference payment: at each tick it consumes, in production order, every
``billing.payment_requested`` v1 message produced by then, whatever domain sent
it, through the durable boundary protocol (claim, consume, acknowledge). The
consumption creates the request's ``card_payment`` in the same transaction,
``authorization_requested``, with the request's amount and currency, and decides it
at the tick's instant:

- it is declined with ``decline_probability``, by one draw of stream
  ``cards_payments/payment_intake`` (mechanism ``authorization``, keyed by the
  requester and its request), so no draw depends on the tick or on a restart;
- otherwise it is authorized. Capture and settlement are not modeled here.

The decision (``authorize`` or ``decline``) is durable work scheduled in the
consumption transaction and dispatched at once after it; after a crash in between,
the retried tick runs it at the same instant before anything else. The outcome
goes back to the requester as ``billing.payment_outcome``
(:func:`~sose.examples.cards_payments.payment_contract.publish_payment_outcomes`).
"""

from __future__ import annotations

from sose.composition.boundary import BoundaryConsumerRegistry, BoundaryService
from sose.core.durable import DurableScheduledItem
from sose.core.identity import deterministic_id
from sose.core.randomness import CounterRandomSource
from sose.domain.entity import Entity

from ..boundary_handoff import due_deliveries, lease_delivery
from .payment_contract import CONTRACT_VERSION, PAYMENT_TYPE, PAYMENTS_DOMAIN, REQUEST_CONTRACT_NAME

CONTRACT = (REQUEST_CONTRACT_NAME, CONTRACT_VERSION)
DOMAIN = PAYMENTS_DOMAIN
STREAM = "cards_payments/payment_intake"
KEY_PREFIX = "cards-payment-intake"


def payment_id(requester_domain: str, request_id: str) -> str:
    """The id of the card payment of one request; the handler derives the same."""
    return deterministic_id("entity", PAYMENT_TYPE, KEY_PREFIX, requester_domain, request_id)


def decide(intake, *, seed: int, requester_domain: str, request_id: str) -> str:
    """``authorize`` or ``decline``, drawn from the seed and the request alone."""
    drawn = CounterRandomSource(root_seed=seed).uniform(
        stream=STREAM, entity_id=(PAYMENT_TYPE, requester_domain, request_id), mechanism="authorization")
    return "decline" if drawn < intake.decline_probability else "authorize"


class _Request:
    """The boundary handler: create and decide one payment inside the consumption transaction."""

    def __init__(self, engine, config) -> None:
        self.engine, self.config = engine, config
        self.decision: DurableScheduledItem | None = None

    def __call__(self, message, uow) -> str:
        payload = message.payload()
        request_id, amount_minor = str(payload["request_id"]), payload["amount_minor"]
        if type(amount_minor) is not int or amount_minor <= 0:
            raise ValueError(f"payment request {request_id} has no positive amount_minor: {amount_minor!r}")
        now = self.engine.context.clock.now
        payment = self.engine.context.entities.create(
            Entity, key=(KEY_PREFIX, message.source_domain, request_id), entity_type=PAYMENT_TYPE,
            state="authorization_requested",
            attributes={"request_id": request_id, "requester_domain": message.source_domain,
                        "requester_entity_type": str(payload["requester_entity_type"]),
                        "request_message_id": message.message_id, "amount_minor": amount_minor,
                        "currency": str(payload["currency"]), "requested_at": str(payload["requested_at"]),
                        "decided_at": now.isoformat()})
        uow.save_entity(payment)
        event = decide(self.config.payment_intake, seed=self.config.random_seed,
                       requester_domain=message.source_domain, request_id=request_id)
        command = self.engine.context.commands.create(event, target=payment, due_at=now,
                                                      correlation_id=message.correlation_id,
                                                      key=(KEY_PREFIX, payment.id, event))
        (work,) = self.engine.scheduler.schedule_in(uow, (command,))
        self.decision = DurableScheduledItem(work=work, command=command)
        return payment.id


def request_payment(persistence, engine, config, delivery) -> None:
    """Consume one payment request, create its payment, then authorize or decline it."""
    now = engine.context.clock.now
    handler = _Request(engine, config)
    registry = BoundaryConsumerRegistry()
    # Destination-only: the payment does not depend on which domain asked for it.
    registry.register(destination_domain=DOMAIN, contract_name=CONTRACT[0], contract_version=CONTRACT[1],
                      handler=handler)
    service = BoundaryService(persistence)
    lease = lease_delivery(service, delivery, domain=DOMAIN, contract=CONTRACT, owner_id=engine.owner_id,
                           now=now, duration=config.tick_step)
    if lease is None:
        return
    service.consume(lease=lease, registry=registry, now=now)
    if handler.decision is not None:
        engine.dispatch_scheduled(handler.decision)


def reconcile_intake(persistence, engine, config) -> None:
    """One tick of the payment intake: decide every payment requested by now."""
    for _produced_at, delivery in due_deliveries(persistence, engine.context.clock.now, domain=DOMAIN,
                                                 contract=CONTRACT, source_domain=None):
        request_payment(persistence, engine, config, delivery)
