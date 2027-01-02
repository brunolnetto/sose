r"""The Sales Pipeline receives the leads the Marketing funnel accepts (#1079, ADR-0006).

Opt-in through ``marketing_intake`` in the configuration. The job then works no
configured case: at each tick it consumes, in acceptance order, every
``marketing_funnel.lead_accepted`` v1 boundary message produced by then, through
the durable boundary protocol (claim, consume, acknowledge). The consumption and
everything it creates commit in one transaction, so a retried or restarted tick
never opens an opportunity twice.

Receiving a lead (at the tick's logical time, never before its acceptance)
creates one ``sales_inbound_opportunity`` with the marketing lead id, its
visitor, the boundary message id, the amount, currency and contract term, and
schedules:

- ``receive`` at the receipt instant (``pending -> open``), so the export carries
  the opportunity from then;
- ``win`` (``open -> closed_won``) or ``lose`` (``open -> closed_lost``, which
  records the ``loss_reason``) at the decision time. A lost opportunity is the
  chain's failure path: nothing is handed on.

Draws are counter draws from ``random_seed``, keyed by the stream
``sales_pipeline/marketing_intake`` and the marketing lead; they never depend on
the tick or on how the run was restarted.
"""

from __future__ import annotations

from statemachine import State, StateChart

from sose.core.randomness import CounterRandomSource
from sose.domain.registry import EntityType

from ..boundary_handoff import consume_due
from ..boundary_intake import IntakeEffects
from .vocabulary import DOMAIN_NAME, LOSS_REASONS

CONTRACT = ("marketing_funnel.lead_accepted", 1)
SOURCE_DOMAIN = "marketing_funnel"
STREAM = "sales_pipeline/marketing_intake"
KEY_PREFIX = "sales-marketing-intake"
INBOUND_OPPORTUNITY = "sales_inbound_opportunity"


class InboundOpportunityChart(StateChart):
    """An accepted lead's opportunity: opened at receipt, then won or lost."""

    allow_event_without_transition = False

    pending = State(initial=True)
    open = State()
    closed_won = State(final=True)
    closed_lost = State(final=True)

    receive = pending.to(open)
    win = open.to(closed_won)
    lose = open.to(closed_lost, cond="has_loss_reason", on="record_loss")

    def has_loss_reason(self, reason: object = None, **_kwargs: object) -> bool:
        return reason in LOSS_REASONS

    def record_loss(self, reason: str, **_kwargs: object) -> None:
        self.model.attributes["loss_reason"] = reason


INTAKE_ENTITY_TYPES = (EntityType(INBOUND_OPPORTUNITY, InboundOpportunityChart),)


def register_intake_types(registry) -> None:
    """Register the intake chart on a freshly built runtime registry."""
    for entity_type in INTAKE_ENTITY_TYPES:
        registry.register(entity_type)


def _uniform(seed: int, lead_id: str, mechanism: str) -> float:
    return CounterRandomSource(root_seed=seed).uniform(stream=STREAM, entity_id=(INBOUND_OPPORTUNITY, lead_id),
                                                       mechanism=mechanism)


def _pick(u: float, count: int) -> int:
    return min(int(u * count), count - 1)


def plan(intake, *, lead_id: str, seed: int) -> dict:
    """The drawn amount, outcome, decision delay and (when lost) loss reason of one lead."""
    span = intake.amount_max_minor - intake.amount_min_minor + 1
    won = _uniform(seed, lead_id, "outcome") < intake.win_probability
    window = intake.decision_delay_max - intake.decision_delay_min
    return {
        "amount_minor": intake.amount_min_minor + _pick(_uniform(seed, lead_id, "amount"), span),
        "won": won,
        "decision_delay": intake.decision_delay_min + window * _uniform(seed, lead_id, "decision_delay"),
        "loss_reason": None if won else LOSS_REASONS[_pick(_uniform(seed, lead_id, "loss_reason"),
                                                           len(LOSS_REASONS))],
    }


class _Receive:
    """The boundary handler: open one accepted lead's opportunity inside the consumption transaction."""

    def __init__(self, engine, config) -> None:
        self.effects = IntakeEffects(engine, KEY_PREFIX)
        self.engine, self.config = engine, config

    def __call__(self, message, uow) -> str:
        payload = message.payload()
        lead_id = str(payload["marketing_lead_id"])
        intake, now = self.config.marketing_intake, self.engine.context.clock.now
        drawn = plan(intake, lead_id=lead_id, seed=self.config.random_seed)
        opportunity = self.effects.create(INBOUND_OPPORTUNITY, (lead_id,), {
            "marketing_lead_id": lead_id, "visitor_id": payload["visitor_id"],
            "message_id": message.message_id, "accepted_at": payload["accepted_at"],
            "received_at": now.isoformat(), "amount_minor": drawn["amount_minor"],
            "currency": self.config.currency, "term_months": intake.term_months, "loss_reason": None})
        correlation, decided_at = message.correlation_id, now + drawn["decision_delay"]
        close = (self.effects.command(opportunity, "win", decided_at, correlation) if drawn["won"] else
                 self.effects.command(opportunity, "lose", decided_at, correlation, reason=drawn["loss_reason"]))
        self.effects.schedule(uow, (opportunity,),
                              (self.effects.command(opportunity, "receive", now, correlation), close))
        return opportunity.id


def reconcile_intake(persistence, engine, config) -> int:
    """Receive every accepted lead due by now; return how many were received."""
    return consume_due(persistence, engine, domain=DOMAIN_NAME, source_domain=SOURCE_DOMAIN,
                       handlers={CONTRACT: _Receive(engine, config)}, duration=config.tick_step,
                       source_owner=config.marketing_intake.source_job_id)
