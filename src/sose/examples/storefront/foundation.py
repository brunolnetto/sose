"""Constants, identities, runtime construction and durable helpers (#737)."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timedelta

from sose.core.clock import SimulationClock
from sose.core.context import SimulationContext
from sose.core.engine import Engine
from sose.core.entity_reads import entity_reads_of
from sose.core.identity import deterministic_id
from sose.core.randomness import CounterRandomSource
from sose.core.scheduler import Scheduler
from sose.domain.entity import Entity
from sose.domain.registry import DomainRegistry, EntityType

from .account_chart import (
    ACCOUNT,
    ACCOUNT_REVISION,
    StorefrontAccountChart,
    StorefrontAccountRevisionChart,
)
from .contact_chart import (
    CONTACT,
    ORDER_CONTACT,
    StorefrontCampaignContactChart,
    StorefrontOrderContactChart,
)
from .entities import StorefrontSku
from .return_chart import RETURN, RETURN_LINE, StorefrontReturnChart, StorefrontReturnLineChart
from .statecharts import (
    StorefrontCartChart,
    StorefrontCategoryChart,
    StorefrontCheckoutChart,
    StorefrontOrderChart,
    StorefrontPaymentChart,
    StorefrontReservationChart,
    StorefrontSessionChart,
    StorefrontSkuChart,
)

DOMAIN = "storefront"
NAMESPACE = "storefront"

SKU = "storefront_sku"
CATEGORY = "storefront_category"
SESSION = "storefront_session"
CART = "storefront_cart"
CHECKOUT = "storefront_checkout"
RESERVATION = "storefront_reservation"
PAYMENT = "storefront_payment"
ORDER = "storefront_order"

REGISTERED_ENTITY_TYPES = (
    EntityType(SKU, StorefrontSkuChart),
    EntityType(SESSION, StorefrontSessionChart),
    EntityType(CART, StorefrontCartChart),
    EntityType(CHECKOUT, StorefrontCheckoutChart),
    EntityType(RESERVATION, StorefrontReservationChart),
    EntityType(PAYMENT, StorefrontPaymentChart),
    EntityType(ORDER, StorefrontOrderChart),
    EntityType(CATEGORY, StorefrontCategoryChart),
)

# Registered only when the opt-in accounts are configured (#1021).
ACCOUNT_ENTITY_TYPES = (
    EntityType(ACCOUNT, StorefrontAccountChart),
    EntityType(ACCOUNT_REVISION, StorefrontAccountRevisionChart),
)

# Registered only when the opt-in item returns are configured (#1023).
RETURN_ENTITY_TYPES = (
    EntityType(RETURN, StorefrontReturnChart),
    EntityType(RETURN_LINE, StorefrontReturnLineChart),
)

# Registered only when the opt-in campaign contacts are configured (#1024).
CONTACT_ENTITY_TYPES = (
    EntityType(CONTACT, StorefrontCampaignContactChart),
    EntityType(ORDER_CONTACT, StorefrontOrderContactChart),
)


def entity_id(entity_type: str, *key: object) -> str:
    return deterministic_id("entity", entity_type, NAMESPACE, *key)


def sku_id(key: str) -> str:
    return entity_id(SKU, key)


def category_id(key: str) -> str:
    return entity_id(CATEGORY, key)


def session_id(shopper: str) -> str:
    """The session of one scripted shopper (canonical) or one workload visit."""
    return entity_id(SESSION, shopper)


def cart_id(session: str) -> str:
    return entity_id(CART, session)


def checkout_id(session: str, step: int) -> str:
    """The checkout a session began at shopper step ``step`` (at most one a step)."""
    return entity_id(CHECKOUT, session, step)


def payment_id(checkout: str) -> str:
    return entity_id(PAYMENT, checkout)


def reservation_id(checkout: str, sku: str) -> str:
    return entity_id(RESERVATION, checkout, sku)


def order_id(checkout: str) -> str:
    return entity_id(ORDER, checkout)


def flow_correlation_id(session: str) -> str:
    return deterministic_id("storefront-session-flow", session)


def build_runtime(
    persistence,
    *,
    owner_id: str,
    now: datetime,
    tick: int = 0,
    step: timedelta = timedelta(minutes=5),
    random_seed: int = 7371,
    accounts: bool = False,
    item_returns: bool = False,
    campaign_contacts: bool = False,
) -> tuple[SimulationContext, Engine]:
    context = SimulationContext(
        clock=SimulationClock(now=now, step=step, tick=tick),
        random=CounterRandomSource(root_seed=random_seed),
        scheduler=Scheduler(),
    )
    registry = DomainRegistry()
    optional = (*(ACCOUNT_ENTITY_TYPES if accounts else ()), *(RETURN_ENTITY_TYPES if item_returns else ()),
                *(CONTACT_ENTITY_TYPES if campaign_contacts else ()))
    for entity_type in (*REGISTERED_ENTITY_TYPES, *optional):
        registry.register(entity_type)
    return context, Engine(context=context, registry=registry, persistence=persistence, owner_id=owner_id)


def seed_listings(persistence, *, owner_id: str, now: datetime, skus: Iterable) -> tuple[str, ...]:
    """List every configured SKU with its price and sellable allocation (idempotent)."""
    context, _ = build_runtime(persistence, owner_id=owner_id, now=now)
    listings = [
        context.entities.create(StorefrontSku, key=(NAMESPACE, sku.key), state="listed", attributes={
            "sku_key": sku.key, "unit_price_minor": sku.unit_price_minor, "allocation": sku.allocation})
        for sku in skus
    ]
    with persistence.transaction(owner_id=owner_id) as uow:
        for listing in listings:
            if uow.get_entity(SKU, listing.id) is None:
                uow.save_entity(listing)
    return tuple(listing.id for listing in listings)


def require(persistence, entity_type: str, entity_id_: str) -> Entity:
    persistence = entity_reads_of(persistence)
    entity = persistence.entity(entity_type, entity_id_)
    if entity is None:
        raise RuntimeError(f"{entity_type} was not persisted: {entity_id_}")
    return entity


def save_new(persistence, owner_id: str, *entities: Entity) -> None:
    """Save records that do not exist yet, in one transaction; existing ones are kept."""
    with persistence.transaction(owner_id=owner_id) as uow:
        for entity in entities:
            if uow.get_entity(entity.entity_type, entity.id) is None:
                uow.save_entity(entity)


def act(engine: Engine, target: Entity, event: str, *, session: str, step: int, **payload) -> Entity:
    """Run ``event`` on ``target`` now, at most once per (target, event, session step)."""
    command = engine.context.commands.create(
        event, target=target, correlation_id=flow_correlation_id(session), payload=payload,
        key=(NAMESPACE, target.id, event, step),
    )
    engine.dispatch(command, once=True)
    return require(engine.persistence, target.entity_type, target.id)


def schedule(engine: Engine, target: Entity, event: str, due_at: datetime, *, session: str, **payload) -> None:
    """Schedule ``event`` on ``target`` at ``due_at`` unless it is already scheduled.

    Callers schedule only in the step that creates the target, before any of its
    scheduled work can be due, so a consumed command is never scheduled again.
    """
    command = engine.context.commands.create(
        event, target=target, due_at=due_at, correlation_id=flow_correlation_id(session),
        payload=payload, key=(NAMESPACE, target.id, event),
    )
    if engine.persistence.command(command.command_id) is None:
        engine.context.schedules.at(due_at, command=command)

