"""Storefront domain definition (#737).

Admitted by ``sose.examples.catalog.metric_domain_catalog()``, not by
``builtin_catalog()``, whose domain set the canonical byte-identity baseline
(#702) pins.
"""

from __future__ import annotations

from datetime import datetime

from sose.domain.config import DomainDefinition
from sose.export.attributes import AttributeColumn
from sose.persistence.base import Persistence
from sose.workload.support import case_export_columns

from .config import StorefrontConfig
from .foundation import (
    CART,
    CATEGORY,
    CHECKOUT,
    DOMAIN,
    ORDER,
    PAYMENT,
    REGISTERED_ENTITY_TYPES,
    RESERVATION,
    build_runtime,
)
from .simulation import reconcile_reference, seed_reference
from .workload import workload_support
from .workload_chart import CASE_TYPE


def _build(persistence: Persistence, config: StorefrontConfig, now: datetime, tick: int, owner_id: str):
    return build_runtime(persistence, owner_id=owner_id, now=now, tick=tick, step=config.tick_step,
                         random_seed=config.random_seed)


def _id(entity_type: str, name: str, meaning: str) -> AttributeColumn:
    return AttributeColumn(entity_type, name, "string", value_kind="identifier", meaning=meaning)


def _minor(entity_type: str, name: str, meaning: str) -> AttributeColumn:
    return AttributeColumn(entity_type, name, "integer", value_kind="quantity", meaning=meaning)


definition = DomainDefinition(
    name=DOMAIN,
    description="Storefront reference domain: sessions, product views, carts, checkout with "
                "stock reservation and payment authorization, orders, cancellations and returns.",
    config_model=StorefrontConfig,
    build_runtime=_build,
    seed=seed_reference,
    reconcile_tick=reconcile_reference,
    registered_entity_types=REGISTERED_ENTITY_TYPES,
    runtime_mutable_fields=frozenset({"tick_step", "random_seed"}),
    workload=workload_support,
    export_attributes=(
        *case_export_columns(CASE_TYPE),
        _id(CART, "session_id", "Session whose shopper filled the cart"),
        _id(CHECKOUT, "session_id", "Session that opened the checkout"),
        _id(CHECKOUT, "cart_id", "Cart the checkout was opened for"),
        _minor(CHECKOUT, "merchandise_value_minor", "Quoted merchandise value of the checkout, minor units"),
        _id(RESERVATION, "checkout_id", "Checkout whose line the reservation holds"),
        AttributeColumn(RESERVATION, "sku", "string", value_kind="category", meaning="SKU key reserved"),
        AttributeColumn(RESERVATION, "quantity", "integer", value_kind="count", meaning="Units reserved"),
        _id(PAYMENT, "checkout_id", "Checkout the payment attempt authorizes"),
        _minor(PAYMENT, "amount_minor", "Amount submitted for authorization, minor units"),
        _id(ORDER, "session_id", "Session that placed the order"),
        _id(ORDER, "checkout_id", "Checkout that placed the order"),
        _minor(ORDER, "merchandise_value_minor", "Merchandise value of the order at placement, minor units"),
        AttributeColumn(ORDER, "units", "integer", value_kind="count", meaning="Units in the order"),
        AttributeColumn(ORDER, "placed_at", "string", value_kind="text",
                        meaning="Placement time (ISO 8601 text), the checkout's complete transition"),
        AttributeColumn(CATEGORY, "category_key", "string", value_kind="category",
                        meaning="Configured key of the catalog category"),
        AttributeColumn(CATEGORY, "parent_category_id", "string", nullable=True, value_kind="identifier",
                        meaning="Parent category in the catalog tree; null for a root category"),
    ),
)
