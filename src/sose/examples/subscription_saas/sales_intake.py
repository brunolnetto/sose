r"""Subscription / SaaS receives the contracts the Sales Pipeline wins (#1079, ADR-0006).

Opt-in through ``sales_intake`` in the configuration. The job then has no
configured customer: at each tick it consumes, in win order, every
``sales_pipeline.contract_won`` v1 boundary message produced by then, through the
durable boundary protocol (claim, consume, acknowledge), in one transaction with
everything it creates.

Receiving a won contract (at the tick's logical time) creates one
``saas_inbound_subscription`` with the opportunity and marketing lead ids, the
boundary message id, the plan and the contract's amount, currency and term, and
schedules:

- ``receive`` (``pending -> provisioning``) at the receipt instant, so the export
  carries the subscription from then;
- ``activate`` (``provisioning -> active``) ``provisioning_time`` after receipt;
- with probability ``churn_probability``, drawn per opportunity, ``churn``
  (``active -> churned``) a tenure drawn in ``[tenure_min, tenure_max]`` after
  the activation. A churn is the chain's compensation path: Product usage revokes
  the entitlement it granted.

Draws are counter draws from ``random_seed``, keyed by the stream
``subscription_saas/sales_intake`` and the opportunity.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator
from statemachine import State, StateChart

from sose.core.randomness import CounterRandomSource
from sose.domain.registry import EntityType

from ..boundary_handoff import consume_due
from ..boundary_intake import IntakeEffects

CONTRACT = ("sales_pipeline.contract_won", 1)
SOURCE_DOMAIN = "sales_pipeline"
DOMAIN = "subscription_saas"
STREAM = "subscription_saas/sales_intake"
KEY_PREFIX = "saas-sales-intake"
INBOUND_SUBSCRIPTION = "saas_inbound_subscription"
DAY = timedelta(days=1)


class SalesIntake(BaseModel):
    """Subscribe the customers of the contracts the Sales Pipeline wins (assumed parameters)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    # The job whose messages this intake consumes (#1079): consumption is scoped to
    # one producer, so another organization's job on the same store is never read.
    source_job_id: str = Field(min_length=1, max_length=128)
    plan_code: str = Field(default="pro", pattern=r"^[a-z][a-z0-9_-]*$", max_length=64)
    provisioning_time: timedelta = Field(default=timedelta(hours=2), gt=timedelta(0))
    churn_probability: float = Field(default=0.3, ge=0, le=1, allow_inf_nan=False)
    tenure_min: timedelta = Field(default=7 * DAY, gt=timedelta(0))
    tenure_max: timedelta = Field(default=30 * DAY, gt=timedelta(0))

    @model_validator(mode="after")
    def _ordered(self) -> SalesIntake:
        if self.tenure_min > self.tenure_max:
            raise ValueError("tenure_min must not exceed tenure_max")
        return self


class InboundSubscriptionChart(StateChart):
    """A won contract's subscription: activated after provisioning, possibly churned later."""

    allow_event_without_transition = False

    pending = State(initial=True)
    provisioning = State()
    active = State()
    churned = State(final=True)

    receive = pending.to(provisioning)
    activate = provisioning.to(active)
    churn = active.to(churned)


INTAKE_ENTITY_TYPES = (EntityType(INBOUND_SUBSCRIPTION, InboundSubscriptionChart),)


def register_intake_types(registry) -> None:
    """Register the intake chart on a freshly built runtime registry."""
    for entity_type in INTAKE_ENTITY_TYPES:
        registry.register(entity_type)


def _uniform(seed: int, opportunity_id: str, mechanism: str) -> float:
    return CounterRandomSource(root_seed=seed).uniform(
        stream=STREAM, entity_id=(INBOUND_SUBSCRIPTION, opportunity_id), mechanism=mechanism)


def tenure(intake: SalesIntake, *, opportunity_id: str, seed: int) -> timedelta | None:
    """How long the subscription stays active before it churns; ``None`` when it does not churn."""
    if _uniform(seed, opportunity_id, "churn") >= intake.churn_probability:
        return None
    return intake.tenure_min + (intake.tenure_max - intake.tenure_min) * _uniform(seed, opportunity_id, "tenure")


class _Receive:
    """The boundary handler: subscribe one won contract inside the consumption transaction."""

    def __init__(self, engine, intake: SalesIntake, seed: int) -> None:
        self.effects = IntakeEffects(engine, KEY_PREFIX)
        self.engine, self.intake, self.seed = engine, intake, seed

    def __call__(self, message, uow) -> str:
        payload: dict[str, Any] = message.payload()
        opportunity_id = str(payload["opportunity_id"])
        now = self.engine.context.clock.now
        subscription = self.effects.create(INBOUND_SUBSCRIPTION, (opportunity_id,), {
            "opportunity_id": opportunity_id, "marketing_lead_id": payload["marketing_lead_id"],
            "message_id": message.message_id, "received_at": now.isoformat(),
            "plan_code": self.intake.plan_code, "contract_amount_minor": payload["amount_minor"],
            "currency": payload["currency"], "term_months": payload["term_months"]})
        correlation, activated_at = message.correlation_id, now + self.intake.provisioning_time
        commands = [self.effects.command(subscription, "receive", now, correlation),
                    self.effects.command(subscription, "activate", activated_at, correlation)]
        stays = tenure(self.intake, opportunity_id=opportunity_id, seed=self.seed)
        if stays is not None:
            commands.append(self.effects.command(subscription, "churn", activated_at + stays, correlation))
        self.effects.schedule(uow, (subscription,), commands)
        return subscription.id


def reconcile_intake(persistence, engine, config) -> int:
    """Receive every won contract due by now; return how many were received."""
    return consume_due(persistence, engine, domain=DOMAIN, source_domain=SOURCE_DOMAIN,
                       handlers={CONTRACT: _Receive(engine, config.sales_intake, config.random_seed)},
                       duration=config.tick_step, source_owner=config.sales_intake.source_job_id)
