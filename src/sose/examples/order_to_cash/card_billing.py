"""Order to Cash bills its due receivable by card, with bounded retries (#1077, ADR-0006).

Opt-in through ``card_billing`` in the configuration. The receivable that falls
due is paid by card, one ``o2c_payment_attempt`` at a time, instead of being
collected at once:

1. the tick that sees the receivable ``due`` creates attempt 1 and ``request``\\ s
   it at that instant. A composition publishes every attempt's ``request``
   transition as ``billing.payment_requested``
   (:mod:`sose.examples.cards_payments.payment_contract`);
2. while the receivable is ``due``, each tick consumes the
   ``billing.payment_outcome`` v1 messages sent back to ``order_to_cash``,
   whatever payments domain decided them, through the durable boundary protocol
   (claim, consume, acknowledge). The consumption records the outcome on the
   attempt and the receivable (``payment_id``, ``payment_outcome``,
   ``payment_attempts``) and schedules its effects at the tick's instant:

   - ``authorized``: the attempt is ``authorize``\\ d and the receivable
     ``collect``\\ ed;
   - ``declined`` before ``max_attempts``: the attempt is ``decline``\\ d and the
     next attempt is created, its ``request`` scheduled ``retry_after_min`` to
     ``retry_after_max`` later, drawn from stream ``order_to_cash/card_billing``
     (mechanism ``retry``, keyed by the receivable and the attempt), as the P2P
     decline carries a ``retry_at`` (#1028);
   - ``declined`` at ``max_attempts``: the attempt is declined and the receivable
     marked ``overdue``; the canonical collection flow then opens its
     ``collection_case`` (assigned, then contacted). Nothing is written off: Order
     to Cash models no write-off.

Every effect, the next attempt's request included, is durable work scheduled in the
consumption transaction; the ones due now are dispatched at once after it. After a
crash in between, the retried tick runs them at the same instant before anything
else, and a scheduled retry fires at its drawn instant after any restart.
"""

from __future__ import annotations

from datetime import timedelta

from statemachine import State, StateChart

from sose.composition.boundary import BoundaryConsumerRegistry, BoundaryService
from sose.core.durable import DurableScheduledItem
from sose.core.entity_reads import entity_reads_of
from sose.core.identity import deterministic_id
from sose.core.randomness import CounterRandomSource
from sose.domain.entity import Entity
from sose.domain.registry import EntityType
from sose.probability import probabilistic_transitions

from ..boundary_handoff import due_deliveries, lease_delivery
from .records import flow_correlation_id

# The shared contract of Cards & Payments (``cards_payments.payment_contract``).
CONTRACT = ("billing.payment_outcome", 1)
DOMAIN = "order_to_cash"
RECEIVABLE = "receivable"
ATTEMPT = "o2c_payment_attempt"
KEY_PREFIX = "o2c-card-billing"
STREAM = "order_to_cash/card_billing"
# outcome -> attempt transition
DECISIONS = {"authorized": "authorize", "declined": "decline"}


@probabilistic_transitions({}, excluded_events={"request", "authorize", "decline"})
class PaymentAttemptChart(StateChart):
    """One card payment attempt of a receivable; registered only with ``card_billing``."""

    allow_event_without_transition = False

    pending = State(initial=True)
    requested = State()
    authorized = State(final=True)
    declined = State(final=True)

    request = pending.to(requested)
    authorize = requested.to(authorized)
    decline = requested.to(declined)


ATTEMPT_ENTITY_TYPE = EntityType(ATTEMPT, PaymentAttemptChart)


def attempt_id(receivable_id: str, attempt: int) -> str:
    """The id of a receivable's payment attempt ``attempt`` (1-based); ``new_attempt`` derives the same."""
    return deterministic_id("entity", ATTEMPT, KEY_PREFIX, receivable_id, attempt)


def retry_delay(billing, *, seed: int, receivable_id: str, attempt: int) -> timedelta:
    """How long after the decline of ``attempt`` the next one is requested; seeded, never tick-dependent."""
    drawn = CounterRandomSource(root_seed=seed).uniform(
        stream=STREAM, entity_id=(ATTEMPT, receivable_id, attempt), mechanism="retry")
    span = (billing.retry_after_max - billing.retry_after_min).total_seconds()
    return billing.retry_after_min + timedelta(seconds=int(span * drawn))


class _Effects:
    """Builds an outcome's commands and schedules them in one unit of work."""

    def __init__(self, engine, uow, receivable: Entity) -> None:
        self.engine, self.uow = engine, uow
        self.correlation_id = flow_correlation_id(receivable.attributes["order_id"])
        self.commands: list = []

    def add(self, target: Entity, event: str, due_at) -> None:
        self.commands.append(self.engine.context.commands.create(
            event, target=target, due_at=due_at, correlation_id=self.correlation_id,
            key=(KEY_PREFIX, target.id, event)))

    def schedule(self) -> tuple[DurableScheduledItem, ...]:
        """Schedule every command; return the ones due now, in order."""
        works = self.engine.scheduler.schedule_in(self.uow, tuple(self.commands))
        now = self.engine.context.clock.now
        return tuple(DurableScheduledItem(work=work, command=command)
                     for work, command in zip(works, self.commands, strict=True) if command.due_at <= now)


def new_attempt(engine, uow, receivable: Entity, attempt: int, due_at) -> Entity:
    """Save attempt ``attempt`` of the receivable, pending until its ``request`` at ``due_at``."""
    record = engine.context.entities.create(
        Entity, key=(KEY_PREFIX, receivable.id, attempt), entity_type=ATTEMPT, state="pending",
        attributes={"receivable_id": receivable.id, "order_id": receivable.attributes["order_id"],
                    "attempt": attempt, "amount": receivable.attributes["amount"],
                    "currency": receivable.attributes["currency"], "requested_at": due_at.isoformat(),
                    "payment_id": None, "payment_outcome": None})
    uow.save_entity(record)
    return record


class _Outcome:
    """The boundary handler: record one outcome and schedule its effects."""

    def __init__(self, engine, config) -> None:
        self.engine, self.config = engine, config
        self.effects: tuple[DurableScheduledItem, ...] = ()

    @staticmethod
    def _attempt(message, uow) -> Entity:
        payload = message.payload()
        attempt = uow.get_entity(ATTEMPT, str(payload["request_id"]))
        if payload["requester_entity_type"] != ATTEMPT or attempt is None:
            raise ValueError(f"payment outcome {message.message_id} names no payment attempt of this job: "
                             f"{payload['request_id']}")
        if payload["outcome"] not in DECISIONS:
            raise ValueError(f"payment outcome {message.message_id} is neither authorized nor declined: "
                             f"{payload['outcome']}")
        if attempt.state != "requested":
            raise ValueError(f"payment attempt {attempt.id} is {attempt.state}; an outcome needs it requested")
        return attempt

    def __call__(self, message, uow) -> str:
        payload = message.payload()
        attempt = self._attempt(message, uow)
        receivable = uow.get_entity(RECEIVABLE, attempt.attributes["receivable_id"])
        outcome, number = str(payload["outcome"]), int(attempt.attributes["attempt"])
        recorded = {"payment_id": str(payload["payment_id"]), "payment_outcome": outcome}
        attempt.attributes.update(recorded)
        receivable.attributes.update(recorded, payment_attempts=number)
        uow.save_entity(attempt)
        uow.save_entity(receivable)
        now = self.engine.context.clock.now
        effects = _Effects(self.engine, uow, receivable)
        effects.add(attempt, DECISIONS[outcome], now)
        billing = self.config.card_billing
        if outcome == "authorized":
            effects.add(receivable, "collect", now)
        elif number < billing.max_attempts:
            retry_at = now + retry_delay(billing, seed=self.config.random_seed, receivable_id=receivable.id,
                                         attempt=number)
            effects.add(new_attempt(self.engine, uow, receivable, number + 1, retry_at), "request", retry_at)
        else:
            effects.add(receivable, "mark_overdue", now)
        self.effects = effects.schedule()
        return attempt.id


def request_first_attempt(persistence, engine, receivable: Entity) -> None:
    """Create attempt 1 of a due receivable and request it now, once."""
    if entity_reads_of(persistence).entity(ATTEMPT, attempt_id(receivable.id, 1)) is not None:
        return
    with persistence.transaction(owner_id=engine.owner_id) as uow:
        effects = _Effects(engine, uow, receivable)
        now = engine.context.clock.now
        effects.add(new_attempt(engine, uow, receivable, 1, now), "request", now)
        scheduled = effects.schedule()
    for item in scheduled:
        engine.dispatch_scheduled(item)


def settle_payment(persistence, engine, config, delivery) -> None:
    """Consume one payment outcome, then run its effects due now."""
    now = engine.context.clock.now
    handler = _Outcome(engine, config)
    registry = BoundaryConsumerRegistry()
    registry.register(destination_domain=DOMAIN, contract_name=CONTRACT[0], contract_version=CONTRACT[1],
                      handler=handler)
    service = BoundaryService(persistence)
    lease = lease_delivery(service, delivery, domain=DOMAIN, contract=CONTRACT, owner_id=engine.owner_id,
                           now=now, duration=config.tick_step)
    if lease is None:
        return
    service.consume(lease=lease, registry=registry, now=now)
    for item in handler.effects:
        engine.dispatch_scheduled(item)


def reconcile_payments(persistence, engine, config, receivable: Entity) -> None:
    """Request the first attempt of the due receivable, then consume every outcome sent back by now."""
    request_first_attempt(persistence, engine, receivable)
    for _produced_at, delivery in due_deliveries(persistence, engine.context.clock.now, domain=DOMAIN,
                                                 contract=CONTRACT, source_domain=None):
        settle_payment(persistence, engine, config, delivery)
