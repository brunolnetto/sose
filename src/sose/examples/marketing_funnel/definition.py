"""The Marketing funnel ``DomainDefinition`` (#733).

It is admitted by ``sose.examples.catalog.metric_domain_catalog``, not by
``builtin_catalog``, whose domains the #702 canonical byte-identity baseline pins.
"""

from __future__ import annotations

from datetime import datetime

from sose.domain.config import DomainDefinition
from sose.export.attributes import AttributeColumn
from sose.persistence.base import Persistence
from sose.workload.support import case_export_columns

from .config import MarketingFunnelConfig
from .foundation import (
    CAMPAIGN,
    CONVERSION,
    DOMAIN,
    EMAIL,
    LEAD,
    REGISTERED_ENTITY_TYPES,
    SESSION,
    build_runtime,
    seed_reference,
)
from .simulation import reconcile_reference
from .workload import CASE_TYPE, workload_support


def _build(persistence: Persistence, config: MarketingFunnelConfig, now: datetime, tick: int, owner_id: str):
    return build_runtime(persistence, owner_id=owner_id, now=now, tick=tick, step=config.tick_step,
                         random_seed=config.random_seed)


def _seed(persistence: Persistence, config: MarketingFunnelConfig, owner_id: str):
    return seed_reference(persistence, owner_id=owner_id, now=config.start_at,
                          visitor_key=config.visitor_key, campaigns=config.campaigns)


def _id(entity_type: str, name: str, meaning: str, *, nullable: bool = False) -> AttributeColumn:
    return AttributeColumn(entity_type, name, "string", nullable=nullable, value_kind="identifier", meaning=meaning)


def _time(entity_type: str, name: str, meaning: str) -> AttributeColumn:
    return AttributeColumn(entity_type, name, "timestamp", nullable=True, value_kind="timestamp", meaning=meaning)


def _category(entity_type: str, name: str, meaning: str) -> AttributeColumn:
    return AttributeColumn(entity_type, name, "string", value_kind="category", meaning=meaning)


definition = DomainDefinition(
    name=DOMAIN,
    description="Marketing funnel reference domain: campaigns, website sessions, lead-form and "
                "signup conversions, email nurture, lead scoring, MQL and SQL.",
    config_model=MarketingFunnelConfig,
    build_runtime=_build,
    seed=_seed,
    reconcile_tick=reconcile_reference,
    registered_entity_types=REGISTERED_ENTITY_TYPES,
    runtime_mutable_fields=frozenset({"tick_step", "random_seed", "auto_progress"}),
    workload=workload_support,
    export_attributes=(
        *case_export_columns(CASE_TYPE),
        _category(CASE_TYPE, "source", "Campaign key that brought the visitor, or direct"),
        _category(CAMPAIGN, "channel", "Marketing channel of the campaign"),
        AttributeColumn(CAMPAIGN, "daily_budget_minor", "integer", value_kind="quantity",
                        meaning="Configured daily budget in minor currency units (assumed)"),
        _id(SESSION, "visitor_id", "Visitor that held the session"),
        _id(SESSION, "campaign_id", "Campaign the session is attributed to; null for direct", nullable=True),
        # #1079: the nullable attributes are declared, so a direct-traffic run exports.
        _id(SESSION, "conversion_id", "Conversion made in the session; null if none", nullable=True),
        _time(CAMPAIGN, "end_at", "Start of the campaign's end day; null for an open-ended campaign"),
        _id(CONVERSION, "session_id", "Session in which the conversion happened"),
        _id(CONVERSION, "campaign_id", "Campaign of the converting session; null for direct", nullable=True),
        _category(CONVERSION, "kind", "lead (form submission) or signup (product signup)"),
        _id(LEAD, "visitor_id", "Visitor identified by the lead"),
        _id(LEAD, "first_touch_campaign_id", "Campaign of the visitor's first session; null for direct",
            nullable=True),
        _id(LEAD, "converting_campaign_id", "Campaign of the converting session; null for direct", nullable=True),
        _time(LEAD, "threshold_at", "When the lead's score reached the MQL threshold; null until then"),
        _time(LEAD, "unsubscribed_at", "When the lead unsubscribed from nurture; null unless it did"),
        _id(EMAIL, "lead_id", "Lead the nurture email was sent to"),
        _id(EMAIL, "campaign_id", "Nurture campaign of the email"),
    ),
)
