from __future__ import annotations

from datetime import datetime

from sose.domain.config import DomainDefinition
from sose.export.attributes import AttributeColumn
from sose.persistence.base import Persistence
from sose.workload.support import case_export_columns

from .config import ProductUsageConfig
from .foundation import DOMAIN, REGISTERED_ENTITY_TYPES, build_runtime, seed_reference
from .simulation import reconcile_reference
from .subscription_intake import ENTITLED_USE, ENTITLEMENT, reconcile_intake, register_intake_types
from .workload import CASE_TYPE, workload_support


def _build(persistence: Persistence, config: ProductUsageConfig, now: datetime, tick: int, owner_id: str):
    context, engine = build_runtime(persistence, owner_id=owner_id, now=now, tick=tick, step=config.tick_step,
                                    random_seed=config.random_seed)
    if config.subscription_intake is not None:
        register_intake_types(engine.registry)
    return context, engine


def _seed(persistence: Persistence, config: ProductUsageConfig, owner_id: str):
    if config.subscription_intake is not None:
        # Users come from Subscription / SaaS (#1079): no configured user or feature.
        return None
    return seed_reference(persistence, owner_id=owner_id, now=config.start_at,
                          user_key=config.user_key, features=config.features)


def _reconcile(persistence, engine, backend, config: ProductUsageConfig, entities) -> None:
    if config.subscription_intake is not None:
        reconcile_intake(persistence, engine, config)
        return
    reconcile_reference(persistence, engine, backend, config, entities)


def _id(entity_type: str, name: str, meaning: str) -> AttributeColumn:
    return AttributeColumn(entity_type, name, "string", value_kind="identifier", meaning=meaning)


definition = DomainDefinition(
    name=DOMAIN,
    description="Product usage reference domain: signup, trial, onboarding, sessions, "
                "feature use, activation and paid conversion.",
    config_model=ProductUsageConfig,
    build_runtime=_build,
    seed=_seed,
    reconcile_tick=_reconcile,
    registered_entity_types=REGISTERED_ENTITY_TYPES,
    runtime_mutable_fields=frozenset({"tick_step", "random_seed", "auto_progress"}),
    workload=workload_support,
    export_attributes=(
        AttributeColumn(CASE_TYPE, "signed_up_at", "string", value_kind="text",
                        meaning="Signup time (ISO 8601 text), equal to the case's arrival"),
        *case_export_columns(CASE_TYPE),
        # Only the opt-in subscription intake (#1079) writes these types (declared apart from
        # the reference columns below, which #1081 extends).
        _id(ENTITLEMENT, "subscription_id", "Subscription / SaaS subscription the entitlement was granted for"),
        _id(ENTITLEMENT, "opportunity_id", "Sales Pipeline opportunity the subscription came from"),
        _id(ENTITLEMENT, "marketing_lead_id", "Marketing funnel lead the opportunity came from"),
        AttributeColumn(ENTITLEMENT, "revocation_message_id", "string", nullable=True, value_kind="identifier",
                        meaning="subscription_churned boundary message that revoked it; null unless revoked"),
        AttributeColumn(ENTITLEMENT, "revoked_at", "timestamp", nullable=True, value_kind="timestamp",
                        meaning="churned_at of the churn that revoked it; null unless revoked"),
        _id(ENTITLED_USE, "entitlement_id", "Entitlement the use happened under"),
        AttributeColumn(ENTITLED_USE, "used_at", "timestamp", value_kind="timestamp",
                        meaning="When the product was used; the use is booked one tick later"),
        AttributeColumn(ENTITLED_USE, "uses", "integer", value_kind="count",
                        meaning="Uses of the product that day"),
        _id("product_session", "user_id", "User that held the session"),
        AttributeColumn("product_session", "day", "integer", value_kind="ordinal",
                        meaning="Day of the session after the user's first-session day"),
        _id("product_feature_use", "user_id", "User that used the feature"),
        _id("product_feature_use", "session_id", "Session in which the feature was used"),
        AttributeColumn("product_feature_use", "feature_key", "string", value_kind="category",
                        meaning="Key of the product feature used"),
        _id("product_trial", "user_id", "User whose trial this is"),
        _id("product_onboarding", "user_id", "User whose onboarding this is"),
        _id("product_activation", "user_id", "User whose activation this is"),
    ),
)
