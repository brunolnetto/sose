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

from .account_chart import ACCOUNT, ACCOUNT_REVISION
from .config import StorefrontConfig
from .contact_chart import CONTACT, ORDER_CONTACT
from .foundation import (
    CART,
    CATEGORY,
    CHECKOUT,
    DOMAIN,
    ORDER,
    PAYMENT,
    REGISTERED_ENTITY_TYPES,
    RESERVATION,
    SESSION,
    build_runtime,
)
from .return_chart import RETURN, RETURN_LINE
from .simulation import reconcile_reference, seed_reference
from .workload import workload_support
from .workload_chart import CASE_TYPE


def _build(persistence: Persistence, config: StorefrontConfig, now: datetime, tick: int, owner_id: str):
    return build_runtime(persistence, owner_id=owner_id, now=now, tick=tick, step=config.tick_step,
                         random_seed=config.random_seed, accounts=config.accounts is not None,
                         item_returns=config.item_returns is not None,
                         campaign_contacts=config.campaign_contacts is not None)


def _id(entity_type: str, name: str, meaning: str) -> AttributeColumn:
    return AttributeColumn(entity_type, name, "string", value_kind="identifier", meaning=meaning)


def _minor(entity_type: str, name: str, meaning: str) -> AttributeColumn:
    return AttributeColumn(entity_type, name, "integer", value_kind="quantity", meaning=meaning)


def _observed(entity_type: str, name: str, column_type: str, value_kind: str, meaning: str) -> AttributeColumn:
    """An opt-in feature's column: emitted by runs that configure the feature (#1041, #1067)."""
    return AttributeColumn(entity_type, name, column_type, nullable=True, value_kind=value_kind,
                           meaning=meaning, emit="when_observed")


def _campaign(entity_type: str) -> tuple[AttributeColumn, ...]:
    return (AttributeColumn(entity_type, "campaign_key", "string", value_kind="category",
                            meaning="Campaign of the contact, as marketing_funnel exports marketing_campaign"),
            AttributeColumn(entity_type, "channel", "string", value_kind="category",
                            meaning="Marketing channel of the campaign, as marketing_funnel exports it"),
            AttributeColumn(entity_type, "contacted_at", "string", value_kind="text",
                            meaning="Instant of the contact (ISO 8601 text), never after its order"))



def _configured_columns(config: StorefrontConfig, workload: bool) -> tuple[tuple[str, str], ...]:
    """The opt-in columns a run of ``config`` exports at every cut, all null before the
    feature writes them (#1067). The features are read by workload mode only, so a
    canonical run turns on none, whatever it configures."""
    if not workload:
        return ()
    columns = [(ORDER, "promised_delivery_at")] if config.delivery_promise is not None else []
    if config.accounts is not None:
        columns += [(ORDER, "account_id"), (SESSION, "account_id")]
        if config.accounts.closed_account_visits == "leave":
            columns.append((SESSION, "closed_account_id"))
    return tuple(columns)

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
    configured_columns=_configured_columns,
    export_attributes=(
        *case_export_columns(CASE_TYPE),
        _id(CART, "session_id", "Session whose shopper filled the cart"),
        # Declared in the order inference gave them, so a cut that exported before keeps
        # its columns; open_checkout_id and order_id are null on every cart of an early
        # cut, which inference cannot type (#1068).
        AttributeColumn(CART, "checkout_ids", "json", value_kind="document",
                        meaning="Checkouts opened for the cart, in opening order"),
        AttributeColumn(CART, "last_removal", "json", nullable=True, value_kind="document",
                        emit="when_observed", meaning="Step and SKU of the cart's latest item removal; only carts that "
                                "removed an item carry it"),
        AttributeColumn(CART, "lines", "json", value_kind="document",
                        meaning="SKU and quantity of each line in the cart"),
        AttributeColumn(CART, "open_checkout_id", "string", nullable=True, value_kind="identifier",
                        meaning="Checkout the cart has open; null when none is open"),
        AttributeColumn(CART, "order_id", "string", nullable=True, value_kind="identifier",
                        meaning="Order the cart's checkout placed; null until one is placed"),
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
        # Opt-in promised delivery date (#1023) and customer accounts (#1021) on orders and
        # sessions: columns only of runs that configure the feature (``_configured_columns``,
        # #1067), at every cut; a run without the feature exports what it exported before
        # the feature (#1041).
        _observed(ORDER, "promised_delivery_at", "string", "text",
                  "Promised delivery instant (ISO 8601 text), never before placed_at; null when the "
                  "order was placed without a promise"),
        _observed(ORDER, "account_id", "string", "identifier",
                  "Account the order's session signed in to; null for a guest order"),
        _observed(SESSION, "account_id", "string", "identifier",
                  "Account the session signed in to; null for a guest session"),
        _observed(SESSION, "closed_account_id", "string", "identifier",
                  "Closed account the visit picked and left at its first step without buying "
                  "(accounts.closed_account_visits = \"leave\"); null otherwise"),
        # Opt-in customer accounts (#1021): exported only by runs that register accounts.
        AttributeColumn(ACCOUNT, "account_number", "integer", value_kind="ordinal",
                        meaning="0-based number of the account in the configured population"),
        AttributeColumn(ACCOUNT, "birth_year", "integer", nullable=True, value_kind="quantity",
                        meaning="Birth year of the account holder; null when the account gave none"),
        _id(ACCOUNT_REVISION, "account_id", "Account whose region and segment the revision holds"),
        AttributeColumn(ACCOUNT_REVISION, "revision", "integer", value_kind="ordinal",
                        meaning="1-based number of the revision within its account"),
        AttributeColumn(ACCOUNT_REVISION, "region", "string", value_kind="category",
                        meaning="Region of the account from the revision's take_effect until its supersede"),
        AttributeColumn(ACCOUNT_REVISION, "segment", "string", value_kind="category",
                        meaning="Segment of the account from the revision's take_effect until its supersede"),
        AttributeColumn(ACCOUNT_REVISION, "cause", "string", value_kind="category",
                        meaning="registration, region_change or segment_change (at a visit's first step), or "
                                "checkout_region_change or checkout_segment_change (at the placement "
                                "of the visit's order)"),
        _id(ACCOUNT_REVISION, "visit_id", "Workload visit that registered or changed the account"),
        # Opt-in item returns (#1023): exported only by runs that request item returns.
        _id(RETURN, "order_id", "Order whose items the return takes back"),
        AttributeColumn(RETURN, "return_number", "integer", value_kind="ordinal",
                        meaning="1-based number of the return within its order"),
        _id(RETURN_LINE, "return_id", "Return the line belongs to"),
        _id(RETURN_LINE, "order_id", "Order of the returned item; with line, the order item"),
        AttributeColumn(RETURN_LINE, "line", "integer", value_kind="ordinal",
                        meaning="0-based position of the returned item in its order's lines (as in "
                                "storefront.order_released)"),
        AttributeColumn(RETURN_LINE, "sku", "string", value_kind="category", meaning="SKU key of the item"),
        AttributeColumn(RETURN_LINE, "quantity", "integer", value_kind="count", meaning="Units returned"),
        _minor(RETURN_LINE, "unit_price_minor", "Unit price the item was ordered at, minor units"),
        _minor(RETURN_LINE, "refund_due_minor", "Refund due for the returned units, at most their price, "
                                                "minor units"),
        AttributeColumn(RETURN_LINE, "reason", "string", nullable=True, value_kind="category",
                        meaning="Why the item was returned; null when no reason was given"),
        # Opt-in campaign contacts (#1024): exported only by runs that record contacts.
        _id(CONTACT, "visit_id", "Workload visit the contact led to"),
        _id(CONTACT, "session_id", "Session of the visit the contact led to"),
        AttributeColumn(CONTACT, "account_id", "string", nullable=True, value_kind="identifier",
                        meaning="Account the visit signed in to; null for a guest visit"),
        AttributeColumn(CONTACT, "sequence", "integer", value_kind="ordinal",
                        meaning="1-based number of the contact within its visit, in time order"),
        AttributeColumn(CONTACT, "touch", "string", value_kind="category",
                        meaning="arrival (the contact that brought the visit, at its session start) or prior"),
        *_campaign(CONTACT),
        _id(ORDER_CONTACT, "order_id", "Order the contact preceded"),
        _id(ORDER_CONTACT, "contact_id", "Campaign contact that preceded the order"),
        *_campaign(ORDER_CONTACT),
        AttributeColumn(CATEGORY, "category_key", "string", value_kind="category",
                        meaning="Configured key of the catalog category"),
        AttributeColumn(CATEGORY, "parent_category_id", "string", nullable=True, value_kind="identifier",
                        meaning="Parent category in the catalog tree; null for a root category"),
    ),
)
