"""Persistent entities of the Storefront domain (#737)."""

from __future__ import annotations

from dataclasses import dataclass

from sose.domain.entity import Entity


@dataclass(slots=True)
class StorefrontSku(Entity):
    entity_type: str = "storefront_sku"


@dataclass(slots=True)
class StorefrontCategory(Entity):
    entity_type: str = "storefront_category"


@dataclass(slots=True)
class StorefrontSession(Entity):
    entity_type: str = "storefront_session"


@dataclass(slots=True)
class StorefrontCart(Entity):
    entity_type: str = "storefront_cart"


@dataclass(slots=True)
class StorefrontCheckout(Entity):
    entity_type: str = "storefront_checkout"


@dataclass(slots=True)
class StorefrontReservation(Entity):
    entity_type: str = "storefront_reservation"


@dataclass(slots=True)
class StorefrontPayment(Entity):
    entity_type: str = "storefront_payment"


@dataclass(slots=True)
class StorefrontOrder(Entity):
    entity_type: str = "storefront_order"


@dataclass(slots=True)
class StorefrontAccount(Entity):
    entity_type: str = "storefront_account"


@dataclass(slots=True)
class StorefrontAccountRevision(Entity):
    entity_type: str = "storefront_account_revision"


@dataclass(slots=True)
class StorefrontReturn(Entity):
    entity_type: str = "storefront_return"


@dataclass(slots=True)
class StorefrontReturnLine(Entity):
    entity_type: str = "storefront_return_line"


@dataclass(slots=True)
class StorefrontCampaignContact(Entity):
    entity_type: str = "storefront_campaign_contact"


@dataclass(slots=True)
class StorefrontOrderContact(Entity):
    entity_type: str = "storefront_order_contact"
