"""Persistent entities of the Marketing funnel domain (#733)."""

from __future__ import annotations

from dataclasses import dataclass

from sose.domain.entity import Entity


@dataclass(slots=True)
class MarketingCampaign(Entity):
    entity_type: str = "marketing_campaign"


@dataclass(slots=True)
class MarketingVisitor(Entity):
    entity_type: str = "marketing_visitor"


@dataclass(slots=True)
class MarketingSession(Entity):
    entity_type: str = "marketing_session"


@dataclass(slots=True)
class MarketingConversion(Entity):
    entity_type: str = "marketing_conversion"


@dataclass(slots=True)
class MarketingLead(Entity):
    entity_type: str = "marketing_lead"


@dataclass(slots=True)
class MarketingEmail(Entity):
    entity_type: str = "marketing_email"
