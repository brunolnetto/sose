from __future__ import annotations

from datetime import datetime

from sose.domain.config import DomainDefinition
from sose.export.attributes import AttributeColumn
from sose.persistence.base import Persistence
from sose.workload.support import case_export_columns

from .config import ProductUsageConfig
from .foundation import DOMAIN, REGISTERED_ENTITY_TYPES, build_runtime, seed_reference
from .simulation import reconcile_reference
from .workload import CASE_TYPE, workload_support


def _build(persistence: Persistence, config: ProductUsageConfig, now: datetime, tick: int, owner_id: str):
    return build_runtime(persistence, owner_id=owner_id, now=now, tick=tick, step=config.tick_step,
                         random_seed=config.random_seed)


def _seed(persistence: Persistence, config: ProductUsageConfig, owner_id: str):
    return seed_reference(persistence, owner_id=owner_id, now=config.start_at,
                          user_key=config.user_key, features=config.features)


def _id(entity_type: str, name: str, meaning: str) -> AttributeColumn:
    return AttributeColumn(entity_type, name, "string", value_kind="identifier", meaning=meaning)


definition = DomainDefinition(
    name=DOMAIN,
    description="Product usage reference domain: signup, trial, onboarding, sessions, "
                "feature use, activation and paid conversion.",
    config_model=ProductUsageConfig,
    build_runtime=_build,
    seed=_seed,
    reconcile_tick=reconcile_reference,
    registered_entity_types=REGISTERED_ENTITY_TYPES,
    runtime_mutable_fields=frozenset({"tick_step", "random_seed", "auto_progress"}),
    workload=workload_support,
    export_attributes=(
        AttributeColumn(CASE_TYPE, "signed_up_at", "string", value_kind="text",
                        meaning="Signup time (ISO 8601 text), equal to the case's arrival"),
        *case_export_columns(CASE_TYPE),
        _id("product_session", "user_id", "User that held the session"),
        AttributeColumn("product_session", "day", "integer", value_kind="ordinal",
                        meaning="Day of the session after the user's first-session day"),
        _id("product_feature_use", "user_id", "User that used the feature"),
        _id("product_feature_use", "session_id", "Session in which the feature was used"),
        AttributeColumn("product_feature_use", "feature_key", "string", value_kind="category",
                        meaning="Key of the product feature used"),
        _id("product_trial", "user_id", "User whose trial this is"),
        _id("product_onboarding", "user_id", "User whose onboarding this is"),
        # Declared in the order inference gave them, so a cut that exported before keeps its
        # columns; the nullable ones are null on every entity of an early cut, which
        # inference cannot type (#1068).
        AttributeColumn("product_onboarding", "completed_at", "string", nullable=True, value_kind="text",
                        meaning="When the user completed the required steps (ISO 8601 text); null before"),
        _id("product_activation", "user_id", "User whose activation this is"),
        AttributeColumn("product_activation", "first_day", "integer", value_kind="ordinal",
                        meaning="Day of the user's first session after the run's start"),
        AttributeColumn("product_activation", "key_uses", "integer", value_kind="count",
                        meaning="Key feature uses counted toward activation"),
        AttributeColumn("product_activation", "milestone_at", "string", nullable=True, value_kind="text",
                        meaning="When the user reached the activation milestone (ISO 8601 text); null before"),
        AttributeColumn("product_activation", "milestone_use_id", "string", nullable=True,
                        value_kind="identifier",
                        meaning="Feature use that reached the milestone; null before"),
    ),
)
