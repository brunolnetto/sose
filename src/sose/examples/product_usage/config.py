"""Configuration of the Product usage domain (#731).

Every behavioural number here is an assumed model parameter (EvidenceClass
``assumed``), not an empirical fact; the specification lists them. Day-based
windows count whole product days from the user's first-session day, so the day
grid must line up with the tick grid: ``tick_step`` must divide one day.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    model_serializer,
    model_validator,
)

from sose.domain.config import DomainConfig

from .foundation import DAY, ORIGIN
from .subscription_intake import SubscriptionIntake


class FeatureSpec(BaseModel):
    """One product feature: its mix weight and its role in onboarding and activation."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    key: str = Field(pattern=r"^[a-z][a-z0-9_]*$", max_length=64)
    weight: float = Field(default=1.0, ge=0, allow_inf_nan=False)
    onboarding_step: bool = False
    key_feature: bool = False


DEFAULT_FEATURES = (
    FeatureSpec(key="create_project", weight=3.0, onboarding_step=True),
    FeatureSpec(key="invite_teammate", weight=1.0, onboarding_step=True),
    FeatureSpec(key="run_report", weight=4.0, key_feature=True),
    FeatureSpec(key="export_data", weight=2.0),
)


class ProductUsageConfig(DomainConfig):
    start_at: datetime = ORIGIN
    tick_step: timedelta = timedelta(hours=1)
    random_seed: int = 7311

    features: tuple[FeatureSpec, ...] = DEFAULT_FEATURES
    trial_duration: timedelta = Field(default=timedelta(days=14), gt=timedelta(0))
    onboarding_days: int = Field(default=14, ge=1, le=366)
    activation_days: int = Field(default=7, ge=1, le=366)
    activation_threshold: int = Field(default=3, ge=1)
    uses_per_session: int = Field(default=3, ge=1, le=50)
    session_minutes: float = Field(default=20.0, gt=0, lt=24 * 60, allow_inf_nan=False)

    # Canonical journey of the one configured user (workload mode samples instead).
    user_key: str = "user-1"
    visit_days: tuple[int, ...] = (1, 2, 4, 8)
    session_start_offset: timedelta = Field(default=timedelta(hours=1), ge=timedelta(0))
    session_features: tuple[str, ...] = ("create_project", "invite_teammate", "run_report")
    purchase_day: int | None = 8
    auto_progress: bool = True
    # Opt-in (#1079): grant and revoke the entitlements of the subscriptions
    # Subscription / SaaS activates and churns, received by boundary message,
    # instead of the configured user. Omitted from the serialized configuration
    # when unset, so canonical configurations are unchanged.
    subscription_intake: SubscriptionIntake | None = None

    @model_validator(mode="after")
    def _consistent(self) -> ProductUsageConfig:
        if self.tick_step > DAY or DAY % self.tick_step:
            raise ValueError("tick_step must divide one day so day boundaries are tick boundaries")
        _check_features(self.features, self.session_features)
        _check_schedule(self)
        if self.subscription_intake is not None and not self.auto_progress:
            raise ValueError("subscription_intake requires auto_progress=true: a paused job would "
                             "receive no subscription")
        return self

    @model_serializer(mode="wrap")
    def _omit_unset_intake(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data = handler(self)
        if self.subscription_intake is None:
            data.pop("subscription_intake", None)
        return data

    @property
    def session_duration(self) -> timedelta:
        return timedelta(minutes=self.session_minutes)

    def feature(self, key: str) -> FeatureSpec:
        return next(feature for feature in self.features if feature.key == key)


def _check_features(features: tuple[FeatureSpec, ...], session_features: tuple[str, ...]) -> None:
    keys = [feature.key for feature in features]
    if not keys or len(set(keys)) != len(keys):
        raise ValueError("features must be a non-empty set of unique keys")
    if not any(feature.weight > 0 for feature in features):
        raise ValueError("at least one feature needs a positive weight")
    if not any(feature.key_feature for feature in features):
        raise ValueError("activation needs at least one key feature")
    unknown = sorted(set(session_features) - set(keys))
    if unknown:
        raise ValueError(f"session_features names unknown features: {unknown}")


def _check_schedule(config: ProductUsageConfig) -> None:
    visit_days = config.visit_days
    if any(day < 1 for day in visit_days) or list(visit_days) != sorted(set(visit_days)):
        raise ValueError("visit_days must be strictly increasing days >= 1")
    if config.purchase_day is not None and config.purchase_day not in (0, *visit_days):
        raise ValueError("purchase_day must be 0 or one of visit_days")
    if config.session_start_offset + config.session_duration > DAY:
        raise ValueError("a canonical session must end within its day")
