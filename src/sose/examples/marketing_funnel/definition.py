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


def _id(entity_type: str, name: str, meaning: str) -> AttributeColumn:
    return AttributeColumn(entity_type, name, "string", value_kind="identifier", meaning=meaning)


def _category(entity_type: str, name: str, meaning: str) -> AttributeColumn:
    return AttributeColumn(entity_type, name, "string", value_kind="category", meaning=meaning)


def _nullable_id(entity_type: str, name: str, meaning: str) -> AttributeColumn:
    return AttributeColumn(entity_type, name, "string", nullable=True, value_kind="identifier", meaning=meaning)


def _text(entity_type: str, name: str, meaning: str, *, nullable: bool = False) -> AttributeColumn:
    return AttributeColumn(entity_type, name, "string", nullable=nullable, value_kind="text", meaning=meaning)


def _count(entity_type: str, name: str, value_kind: str, meaning: str) -> AttributeColumn:
    return AttributeColumn(entity_type, name, "integer", value_kind=value_kind, meaning=meaning)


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
        # A workload attribute, carried only when the workload samples it (#1068).
        AttributeColumn(CASE_TYPE, "source", "string", nullable=True, value_kind="category",
                        meaning="Campaign key that brought the visitor, or direct", emit="when_observed"),
        _category(CAMPAIGN, "channel", "Marketing channel of the campaign"),
        AttributeColumn(CAMPAIGN, "daily_budget_minor", "integer", value_kind="quantity",
                        meaning="Configured daily budget in minor currency units (assumed)"),
        # Declared in the order inference gave them, so a cut that exported before keeps its
        # columns; the nullable ones are null on every entity of an early cut (or of a run
        # whose campaigns never end), which inference cannot type (#1068).
        _category(CAMPAIGN, "campaign_key", "Configured key of the campaign"),
        _text(CAMPAIGN, "end_at", "End of the campaign (ISO 8601 text); null for an open-ended one",
              nullable=True),
        _id(SESSION, "visitor_id", "Visitor that held the session"),
        _nullable_id(SESSION, "campaign_id", "Campaign the session is attributed to; null for direct"),
        _count(SESSION, "calendar_day", "ordinal", "Day of the session after the run's start"),
        _nullable_id(SESSION, "conversion_id", "Conversion of the session; null when it converted none"),
        _id(CONVERSION, "session_id", "Session in which the conversion happened"),
        _category(CONVERSION, "kind", "lead (form submission) or signup (product signup)"),
        _nullable_id(CONVERSION, "campaign_id", "Campaign of the converting session; null for direct"),
        _id(LEAD, "visitor_id", "Visitor identified by the lead"),
        _nullable_id(LEAD, "first_touch_campaign_id", "Campaign of the visitor's first session; null for direct"),
        _nullable_id(LEAD, "converting_campaign_id", "Campaign of the converting session; null for direct"),
        _count(LEAD, "capture_day", "ordinal", "Day the lead was captured, after the run's start"),
        _text(LEAD, "captured_at", "Capture time of the lead (ISO 8601 text)"),
        _id(LEAD, "conversion_id", "Conversion that captured the lead"),
        _text(LEAD, "deadline_at", "End of the lead's nurture window (ISO 8601 text)"),
        _count(LEAD, "next_fold_day", "ordinal", "Next day whose nurture emails the lead's score takes in"),
        _count(LEAD, "score", "quantity", "Lead score"),
        _count(LEAD, "threshold", "quantity", "Score that qualifies the lead as an MQL"),
        _text(LEAD, "threshold_at", "When the score reached the threshold (ISO 8601 text); null before",
              nullable=True),
        _text(LEAD, "unsubscribed_at", "When the lead unsubscribed (ISO 8601 text); null while subscribed",
              nullable=True),
        _id(EMAIL, "lead_id", "Lead the nurture email was sent to"),
        _id(EMAIL, "campaign_id", "Nurture campaign of the email"),
    ),
)
