"""Constants, identities, runtime construction and durable helpers (#731)."""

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

from .entities import ProductFeature, ProductUser
from .statecharts import (
    ProductActivationChart,
    ProductFeatureChart,
    ProductFeatureUseChart,
    ProductOnboardingChart,
    ProductSessionChart,
    ProductTrialChart,
    ProductUserChart,
)

ORIGIN = datetime(2027, 5, 3, 9, tzinfo=UTC)
DAY = timedelta(days=1)
DOMAIN = "product_usage"
NAMESPACE = "product-usage"

USER = "product_user"
FEATURE = "product_feature"
TRIAL = "product_trial"
ONBOARDING = "product_onboarding"
ACTIVATION = "product_activation"
SESSION = "product_session"
FEATURE_USE = "product_feature_use"

REGISTERED_ENTITY_TYPES = (
    EntityType(USER, ProductUserChart),
    EntityType(FEATURE, ProductFeatureChart),
    EntityType(TRIAL, ProductTrialChart),
    EntityType(ONBOARDING, ProductOnboardingChart),
    EntityType(ACTIVATION, ProductActivationChart),
    EntityType(SESSION, ProductSessionChart),
    EntityType(FEATURE_USE, ProductFeatureUseChart),
)


@dataclass(frozen=True, slots=True)
class ProductUsageEntities:
    """The canonical user and the feature catalogue seeded for it."""

    user_id: str
    feature_ids: tuple[str, ...]


def _entity_id(entity_type: str, *key: object) -> str:
    return deterministic_id("entity", entity_type, NAMESPACE, *key)


def feature_id(key: str) -> str:
    return _entity_id(FEATURE, key)


def companion_id(entity_type: str, owner_user_id: str) -> str:
    """The one trial, onboarding or activation record of a user."""
    return _entity_id(entity_type, owner_user_id)


def session_id(owner_user_id: str, day: int) -> str:
    """The session of a user on day ``day`` after its first-session day (at most one)."""
    return _entity_id(SESSION, owner_user_id, day)


def flow_correlation_id(owner_user_id: str) -> str:
    return deterministic_id("product-usage-user-flow", owner_user_id)


def day_index(start_at: datetime, at: datetime) -> int:
    """The product day of ``at``: whole days since ``start_at``."""
    return (at - start_at) // DAY


def day_start(start_at: datetime, day: int) -> datetime:
    return start_at + day * DAY


def build_runtime(
    persistence,
    *,
    owner_id: str,
    now: datetime = ORIGIN,
    tick: int = 0,
    step: timedelta = timedelta(hours=1),
    random_seed: int = 7311,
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


def feature_entities(context: SimulationContext, features: Iterable) -> list[ProductFeature]:
    return [
        context.entities.create(
            ProductFeature, key=(NAMESPACE, feature.key), state="available",
            attributes={"feature_key": feature.key, "onboarding_step": feature.onboarding_step,
                        "key_feature": feature.key_feature},
        )
        for feature in features
    ]


def seed_features(persistence, *, owner_id: str, now: datetime, features: Iterable) -> tuple[str, ...]:
    context, _ = build_runtime(persistence, owner_id=owner_id, now=now)
    created = feature_entities(context, features)
    with persistence.transaction() as uow:
        for feature in created:
            if uow.get_entity(FEATURE, feature.id) is None:
                uow.save_entity(feature)
    return tuple(feature.id for feature in created)


def seed_reference(
    persistence,
    *,
    owner_id: str,
    now: datetime = ORIGIN,
    user_key: str = "user-1",
    features: Iterable | None = None,
) -> ProductUsageEntities:
    """Seed the feature catalogue and one canonical user who signs up at ``now``."""
    from .config import DEFAULT_FEATURES

    feature_ids = seed_features(persistence, owner_id=owner_id, now=now,
                                features=DEFAULT_FEATURES if features is None else features)
    context, _ = build_runtime(persistence, owner_id=owner_id, now=now)
    user = context.entities.create(
        ProductUser, key=(NAMESPACE, user_key), state="active",
        attributes={"user_key": user_key, "signed_up_at": now.isoformat()},
    )
    with persistence.transaction() as uow:
        if uow.get_entity(USER, user.id) is None:
            uow.save_entity(user)
    return ProductUsageEntities(user_id=user.id, feature_ids=feature_ids)


def require(persistence, entity_type: str, entity_id: str) -> Entity:
    persistence = entity_reads_of(persistence)
    entity = persistence.entity(entity_type, entity_id)
    if entity is None:
        raise RuntimeError(f"{entity_type} was not persisted: {entity_id}")
    return entity


def command(engine: Engine, target: Entity, event: str, *, user: str, due_at=None, key=()):
    return engine.context.commands.create(
        event, target=target, due_at=due_at, correlation_id=flow_correlation_id(user),
        key=(NAMESPACE, target.id, event, *key),
    )


def dispatch(engine: Engine, target: Entity, event: str, *, user: str, key=()) -> None:
    engine.dispatch(command(engine, target, event, user=user, key=key))


def schedule_once(engine: Engine, target: Entity, event: str, due_at: datetime, *, user: str) -> None:
    """Schedule ``event`` on ``target`` at ``due_at`` unless it is already pending.

    Callers only call this while the target is still in the state the event
    leaves, so a consumed command (deleted with its work) is never re-scheduled.
    """
    if due_at <= engine.context.clock.now:
        dispatch(engine, target, event, user=user)
        return
    scheduled = command(engine, target, event, user=user, due_at=due_at)
    if engine.persistence.command(scheduled.command_id) is None:
        engine.context.schedules.at(due_at, command=scheduled)


def cancel_scheduled(engine: Engine, target: Entity, event: str) -> None:
    engine.scheduler.cancel_pending(entity_type=target.entity_type, entity_id=target.id, name=event)
