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
  request message, which is owner-qualified), so no draw depends on the tick or on
  a restart;
- otherwise it is authorized. Capture and settlement are not modeled here.

The decision (``authorize`` or ``decline``) is durable work scheduled in the
consumption transaction and dispatched at once after it; after a crash in between,
the retried tick runs it at the same instant before anything else. The outcome
goes back to the requester as ``billing.payment_outcome``
(:func:`~sose.examples.cards_payments.payment_contract.publish_payment_outcomes`).
"""

from __future__ import annotations

from sose.core.durable import DurableScheduledItem
from sose.core.identity import deterministic_id
from sose.core.randomness import CounterRandomSource
from sose.domain.entity import Entity

from ..boundary_handoff import consume_delivery, due_deliveries
from . import payment_contract
from .payment_contract import PAYMENT_TYPE, PAYMENTS_DOMAIN

# Module-qualified, so the inventory (#1076) reads this module as a consumer, not a producer.
CONTRACT = (payment_contract.REQUEST_CONTRACT_NAME, payment_contract.CONTRACT_VERSION)
DOMAIN = PAYMENTS_DOMAIN
STREAM = "cards_payments/payment_intake"
KEY_PREFIX = "cards-payment-intake"


def payment_id(request_message_id: str) -> str:
    """The id of the card payment of one request message; the handler derives the same."""
    return deterministic_id("entity", PAYMENT_TYPE, KEY_PREFIX, request_message_id)


def decide(intake, *, seed: int, request_message_id: str) -> str:
    """``authorize`` or ``decline``, drawn from the seed and the request alone."""
    drawn = CounterRandomSource(root_seed=seed).uniform(
        stream=STREAM, entity_id=(PAYMENT_TYPE, request_message_id), mechanism="authorization")
    return "decline" if drawn < intake.decline_probability else "authorize"


class _Request:
    """The boundary handler: create and decide one payment inside the consumption transaction."""

    def __init__(self, engine, config) -> None:
        self.engine, self.config = engine, config
        self.announcements: tuple[DurableScheduledItem, ...] = ()

    def __call__(self, message, uow) -> str:
        payload = message.payload()
        request_id, amount_minor = str(payload["request_id"]), payload["amount_minor"]
        if type(amount_minor) is not int or amount_minor <= 0:
            raise ValueError(f"payment request {request_id} has no positive amount_minor: {amount_minor!r}")
        now = self.engine.context.clock.now
        payment = self.engine.context.entities.create(
            Entity, key=(KEY_PREFIX, message.message_id), entity_type=PAYMENT_TYPE,
            state="authorization_requested",
            attributes={"request_id": request_id, "requester_domain": message.source_domain,
                        "requester_entity_type": str(payload["requester_entity_type"]),
                        "request_message_id": message.message_id, "amount_minor": amount_minor,
                        "currency": str(payload["currency"]), "requested_at": str(payload["requested_at"]),
                        "decided_at": now.isoformat()})
        uow.save_entity(payment)
        event = decide(self.config.payment_intake, seed=self.config.random_seed,
                       request_message_id=message.message_id)
        command = self.engine.context.commands.create(event, target=payment, due_at=now,
                                                      correlation_id=message.correlation_id,
                                                      key=(KEY_PREFIX, payment.id, event))
        (work,) = self.engine.scheduler.schedule_in(uow, (command,))
        self.announcements = (DurableScheduledItem(work=work, command=command),)
        return payment.id


def request_payment(persistence, engine, config, delivery) -> None:
    """Consume one payment request, create its payment, then authorize or decline it."""
    # Any producer: the payment does not depend on which domain asked for it.
    consume_delivery(persistence, engine, delivery, domain=DOMAIN, contract=CONTRACT, source_domain=None,
                     handler=_Request(engine, config), duration=config.tick_step)


def reconcile_intake(persistence, engine, config) -> None:
    """One tick of the payment intake: decide every payment requested by now."""
    for _produced_at, delivery in due_deliveries(persistence, engine.context.clock.now, domain=DOMAIN,
                                                 contract=CONTRACT, source_domain=None):
        request_payment(persistence, engine, config, delivery)
