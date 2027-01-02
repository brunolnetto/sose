r"""Product usage grants and revokes the entitlements of Subscription / SaaS (#1079, ADR-0006).

Opt-in through ``subscription_intake`` in the configuration. The job then has no
configured user: at each tick it consumes every
``subscription_saas.subscription_activated`` v1 and
``subscription_saas.subscription_churned`` v1 boundary message produced by then,
both contracts merged in production order, through the durable boundary protocol
(claim, consume, acknowledge), in one transaction with everything it writes.

An activation (received at the tick's logical time) creates one
``product_entitlement`` with the subscription, opportunity and marketing lead
ids, the plan and the boundary message id, and schedules its ``grant``
(``pending -> active``) at the receipt instant. For each day ``1..usage_days``
after the grant, with probability ``daily_use_probability`` drawn per day, it
creates one ``product_entitled_use`` with the number of uses drawn in
``[uses_min, uses_max]`` and its ``used_at`` (the grant plus that many days). A
use is booked (``pending -> recorded``) one tick after ``used_at``: the job learns
of a churn only at the end of the tick the churn falls in, after that tick's due
work ran, so a use is booked only once any churn before it can have been read.

A churn is the compensation, as of its ``churned_at``: the entitlement's
``revoke`` (``active -> revoked``, or ``pending -> revoked`` when the grant has
not run yet) at the receipt instant records the churn's message id and
``revoked_at`` (``churned_at``), and every use with ``used_at`` after
``churned_at`` is withdrawn in the same transaction (a use between ``churned_at``
and the receipt is not booked yet, so it is withdrawn too). No use after a churn
is ever recorded. A churn whose entitlement was never granted breaks causal order
and fails the tick.

Draws are counter draws from ``random_seed``, keyed by the stream
``product_usage/subscription_intake``, the subscription and the day.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator
from statemachine import State, StateChart

from sose.core.randomness import CounterRandomSource
from sose.domain.registry import EntityType

from ..boundary_handoff import consume_due
from ..boundary_intake import IntakeEffects
from .foundation import DAY, DOMAIN

ACTIVATED = ("subscription_saas.subscription_activated", 1)
CHURNED = ("subscription_saas.subscription_churned", 1)
SOURCE_DOMAIN = "subscription_saas"
STREAM = "product_usage/subscription_intake"
KEY_PREFIX = "product-subscription-intake"
ENTITLEMENT = "product_entitlement"
ENTITLED_USE = "product_entitled_use"


class SubscriptionIntake(BaseModel):
    """Grant the product to the subscriptions Subscription / SaaS activates (assumed parameters)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    # The job whose messages this intake consumes (#1079): consumption is scoped to
    # one producer, so another organization's job on the same store is never read.
    source_job_id: str = Field(min_length=1, max_length=128)
    usage_days: int = Field(default=14, ge=1, le=366)
    daily_use_probability: float = Field(default=0.7, ge=0, le=1, allow_inf_nan=False)
    uses_min: int = Field(default=1, ge=1)
    uses_max: int = Field(default=8, ge=1)

    @model_validator(mode="after")
    def _ordered(self) -> SubscriptionIntake:
        if self.uses_min > self.uses_max:
            raise ValueError("uses_min must not exceed uses_max")
        return self


class EntitlementChart(StateChart):
    """A subscription's right to use the product: granted at activation, revoked at churn."""

    allow_event_without_transition = False

    pending = State(initial=True)
    active = State()
    revoked = State(final=True)

    grant = pending.to(active)
    revoke = (pending.to(revoked, cond="has_cause", on="record_revocation")
              | active.to(revoked, cond="has_cause", on="record_revocation"))

    def has_cause(self, message_id: object = None, revoked_at: object = None, **_kwargs: object) -> bool:
        return isinstance(message_id, str) and bool(message_id) and isinstance(revoked_at, str)

    def record_revocation(self, message_id: str, revoked_at: str, **_kwargs: object) -> None:
        self.model.attributes["revocation_message_id"] = message_id
        self.model.attributes["revoked_at"] = revoked_at


class EntitledUseChart(StateChart):
    """One day's use of the product under an entitlement."""

    allow_event_without_transition = False

    pending = State(initial=True)
    recorded = State(final=True)

    record = pending.to(recorded)


INTAKE_ENTITY_TYPES = (EntityType(ENTITLEMENT, EntitlementChart), EntityType(ENTITLED_USE, EntitledUseChart))


def register_intake_types(registry) -> None:
    """Register the intake charts on a freshly built runtime registry."""
    for entity_type in INTAKE_ENTITY_TYPES:
        registry.register(entity_type)


def _uniform(seed: int, subscription_id: str, day: int, mechanism: str) -> float:
    return CounterRandomSource(root_seed=seed).uniform(
        stream=STREAM, entity_id=(ENTITLED_USE, subscription_id, day), mechanism=mechanism)


def usage_plan(intake: SubscriptionIntake, *, subscription_id: str, seed: int) -> list[tuple[int, int]]:
    """The ``(day, uses)`` of every day the entitlement is used."""
    span = intake.uses_max - intake.uses_min + 1
    days = []
    for day in range(1, intake.usage_days + 1):
        if _uniform(seed, subscription_id, day, "active_day") < intake.daily_use_probability:
            uses = intake.uses_min + min(int(_uniform(seed, subscription_id, day, "uses") * span), span - 1)
            days.append((day, uses))
    return days


class _Intake:
    """The two boundary handlers: grant an entitlement, or revoke it."""

    def __init__(self, engine, config) -> None:
        self.effects = IntakeEffects(engine, KEY_PREFIX)
        self.engine, self.intake, self.seed = engine, config.subscription_intake, config.random_seed
        self.booking_lag = config.tick_step

    def grant(self, message, uow) -> str:
        payload = message.payload()
        subscription_id = str(payload["subscription_id"])
        now, correlation = self.engine.context.clock.now, message.correlation_id
        entitlement = self.effects.create(ENTITLEMENT, (subscription_id,), {
            "subscription_id": subscription_id, "opportunity_id": payload["opportunity_id"],
            "marketing_lead_id": payload["marketing_lead_id"], "plan_code": payload["plan_code"],
            "message_id": message.message_id, "received_at": now.isoformat(), "revocation_message_id": None,
            "revoked_at": None})
        entities, commands = [entitlement], [self.effects.command(entitlement, "grant", now, correlation)]
        for day, uses in usage_plan(self.intake, subscription_id=subscription_id, seed=self.seed):
            used_at = now + day * DAY
            use = self.effects.create(ENTITLED_USE, (subscription_id, day), {
                "entitlement_id": entitlement.id, "subscription_id": subscription_id, "day": day, "uses": uses,
                "used_at": used_at.isoformat()})
            entities.append(use)
            commands.append(self.effects.command(use, "record", used_at + self.booking_lag, correlation))
        self.effects.schedule(uow, entities, commands)
        return entitlement.id

    def revoke(self, message, uow) -> str:
        payload = message.payload()
        subscription_id, churned_at = str(payload["subscription_id"]), datetime.fromisoformat(payload["churned_at"])
        entitlement = uow.get_entity(ENTITLEMENT, self.effects.entity_id(ENTITLEMENT, (subscription_id,)))
        if entitlement is None:
            raise RuntimeError(f"subscription {subscription_id} churned before its entitlement was granted: "
                               "causal order broken")
        self.effects.withdraw(uow, entitlement.id, "grant")
        for day in range(1, self.intake.usage_days + 1):
            use = uow.get_entity(ENTITLED_USE, self.effects.entity_id(ENTITLED_USE, (subscription_id, day)))
            if use is not None and datetime.fromisoformat(use.attributes["used_at"]) > churned_at:
                self.effects.withdraw(uow, use.id, "record")
        revoke = self.effects.command(entitlement, "revoke", self.engine.context.clock.now, message.correlation_id,
                                      message_id=message.message_id, revoked_at=churned_at.isoformat())
        self.effects.schedule(uow, (), (revoke,))
        return entitlement.id


def reconcile_intake(persistence, engine, config) -> int:
    """Grant and revoke every entitlement due by now; return how many messages were consumed."""
    intake = _Intake(engine, config)
    return consume_due(persistence, engine, domain=DOMAIN, source_domain=SOURCE_DOMAIN,
                       handlers={ACTIVATED: intake.grant, CHURNED: intake.revoke}, duration=config.tick_step,
                       source_owner=config.subscription_intake.source_job_id)
