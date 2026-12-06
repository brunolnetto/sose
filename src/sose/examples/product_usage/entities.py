"""Persistent entities of the Product usage domain (#731)."""

from __future__ import annotations

from dataclasses import dataclass

from sose.domain.entity import Entity


@dataclass(slots=True)
class ProductUser(Entity):
    entity_type: str = "product_user"


@dataclass(slots=True)
class ProductFeature(Entity):
    entity_type: str = "product_feature"


@dataclass(slots=True)
class ProductTrial(Entity):
    entity_type: str = "product_trial"


@dataclass(slots=True)
class ProductOnboarding(Entity):
    entity_type: str = "product_onboarding"


@dataclass(slots=True)
class ProductActivation(Entity):
    entity_type: str = "product_activation"


@dataclass(slots=True)
class ProductSession(Entity):
    entity_type: str = "product_session"


@dataclass(slots=True)
class ProductFeatureUse(Entity):
    entity_type: str = "product_feature_use"
