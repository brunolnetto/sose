"""Constants, identities, runtime construction and durable helpers (#733)."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sose.core.clock import SimulationClock
from sose.core.context import SimulationContext
from sose.core.engine import Engine
from sose.core.entity_reads import entity_reads_of
from sose.core.identity import deterministic_id
from sose.core.randomness import CounterRandomSource
from sose.core.scheduler import Scheduler
from sose.domain.entity import Entity
from sose.domain.registry import DomainRegistry, EntityType

from .entities import MarketingCampaign, MarketingVisitor
from .statecharts import (
    MarketingCampaignChart,
    MarketingConversionChart,
    MarketingEmailChart,
    MarketingLeadChart,
    MarketingSessionChart,
    MarketingVisitorChart,
)

ORIGIN = datetime(2027, 6, 7, 9, tzinfo=UTC)
DAY = timedelta(days=1)
DOMAIN = "marketing_funnel"
NAMESPACE = "marketing-funnel"
DIRECT = "direct"

CAMPAIGN = "marketing_campaign"
VISITOR = "marketing_visitor"
SESSION = "marketing_session"
CONVERSION = "marketing_conversion"
LEAD = "marketing_lead"
EMAIL = "marketing_email"

REGISTERED_ENTITY_TYPES = (
    EntityType(CAMPAIGN, MarketingCampaignChart),
    EntityType(VISITOR, MarketingVisitorChart),
    EntityType(SESSION, MarketingSessionChart),
    EntityType(CONVERSION, MarketingConversionChart),
    EntityType(LEAD, MarketingLeadChart),
    EntityType(EMAIL, MarketingEmailChart),
)


@dataclass(frozen=True, slots=True)
class MarketingFunnelEntities:
    """The canonical visitor and the campaigns seeded for it."""

    visitor_id: str
    campaign_ids: tuple[str, ...]


def _entity_id(entity_type: str, *key: object) -> str:
    return deterministic_id("entity", entity_type, NAMESPACE, *key)


def campaign_id(key: str) -> str:
    return _entity_id(CAMPAIGN, key)


def session_id(visitor_id: str, day: int) -> str:
    """The session of a visitor on day ``day`` after its first-session day (at most one)."""
    return _entity_id(SESSION, visitor_id, day)


def conversion_id(owner_session_id: str) -> str:
    """The one conversion a session can carry."""
    return _entity_id(CONVERSION, owner_session_id)


def lead_id(visitor_id: str) -> str:
    """The one lead of a visitor (a visitor converts at most once)."""
    return _entity_id(LEAD, visitor_id)


def email_id(owner_lead_id: str, ordinal: int) -> str:
    return _entity_id(EMAIL, owner_lead_id, ordinal)


def flow_correlation_id(visitor_id: str) -> str:
    return deterministic_id("marketing-funnel-visitor-flow", visitor_id)


def day_index(start_at: datetime, at: datetime) -> int:
    """The calendar day of ``at``: whole days since ``start_at``."""
    return (at - start_at) // DAY


def day_start(start_at: datetime, day: int) -> datetime:
    return start_at + day * DAY


def parse_time(value: object) -> datetime:
    return datetime.fromisoformat(str(value))


def build_runtime(
    persistence,
    *,
    owner_id: str,
    now: datetime = ORIGIN,
    tick: int = 0,
    step: timedelta = timedelta(hours=1),
    random_seed: int = 7331,
) -> tuple[SimulationContext, Engine]:
    context = SimulationContext(
        clock=SimulationClock(now=now, step=step, tick=tick),
        random=CounterRandomSource(root_seed=random_seed),
        scheduler=Scheduler(),
    )
    registry = DomainRegistry()
    for entity_type in REGISTERED_ENTITY_TYPES:
        registry.register(entity_type)
    return context, Engine(context=context, registry=registry, persistence=persistence,
                           owner_id=owner_id)


def seed_campaigns(persistence, *, owner_id: str, now: datetime, campaigns: Iterable) -> tuple[str, ...]:
    """Create each configured campaign once, ``planned`` until its launch time."""
    context, _ = build_runtime(persistence, owner_id=owner_id, now=now)
    created = [
        context.entities.create(
            MarketingCampaign, key=(NAMESPACE, spec.key), state="planned",
            attributes={"campaign_key": spec.key, "channel": spec.channel,
                        "daily_budget_minor": spec.daily_budget_minor,
                        "launch_at": day_start(now, spec.launch_day).isoformat(),
                        "end_at": None if spec.end_day is None else day_start(now, spec.end_day).isoformat()},
        )
        for spec in campaigns
    ]
    with persistence.transaction() as uow:
        for campaign in created:
            if uow.get_entity(CAMPAIGN, campaign.id) is None:
                uow.save_entity(campaign)
    return tuple(campaign.id for campaign in created)


def seed_reference(
    persistence,
    *,
    owner_id: str,
    now: datetime = ORIGIN,
    visitor_key: str = "visitor-1",
    campaigns: Iterable | None = None,
) -> MarketingFunnelEntities:
    """Seed the campaigns and one canonical visitor who arrives at ``now``."""
    from .config import DEFAULT_CAMPAIGNS

    campaign_ids = seed_campaigns(persistence, owner_id=owner_id, now=now,
                                  campaigns=DEFAULT_CAMPAIGNS if campaigns is None else campaigns)
    context, _ = build_runtime(persistence, owner_id=owner_id, now=now)
    visitor = context.entities.create(
        MarketingVisitor, key=(NAMESPACE, visitor_key), state="anonymous",
        attributes={"visitor_key": visitor_key, "arrived_at": now.isoformat()},
    )
    with persistence.transaction() as uow:
        if uow.get_entity(VISITOR, visitor.id) is None:
            uow.save_entity(visitor)
    return MarketingFunnelEntities(visitor_id=visitor.id, campaign_ids=campaign_ids)


def require(persistence, entity_type: str, entity_id: str) -> Entity:
    persistence = entity_reads_of(persistence)
    entity = persistence.entity(entity_type, entity_id)
    if entity is None:
        raise RuntimeError(f"{entity_type} was not persisted: {entity_id}")
    return entity


def command(engine: Engine, target: Entity, event: str, *, flow: str, due_at=None):
    return engine.context.commands.create(
        event, target=target, due_at=due_at, correlation_id=flow_correlation_id(flow),
        key=(NAMESPACE, target.id, event),
    )


def dispatch(engine: Engine, target: Entity, event: str, *, flow: str) -> None:
    engine.dispatch(command(engine, target, event, flow=flow))


def schedule_once(engine: Engine, target: Entity, event: str, due_at: datetime, *, flow: str) -> None:
    """Schedule ``event`` on ``target`` at ``due_at`` unless it is already pending.

    Callers only call this while ``target`` has not yet taken ``event``, so a
    consumed command (deleted with its work) is never scheduled again. Each
    event happens at most once per entity, so the command key needs no ordinal.
    """
    if due_at <= engine.context.clock.now:
        dispatch(engine, target, event, flow=flow)
        return
    scheduled = command(engine, target, event, flow=flow, due_at=due_at)
    if engine.persistence.command(scheduled.command_id) is None:
        engine.context.schedules.at(due_at, command=scheduled)


def cancel_scheduled(engine: Engine, target: Entity, event: str) -> None:
    engine.scheduler.cancel_pending(entity_type=target.entity_type, entity_id=target.id, name=event)
