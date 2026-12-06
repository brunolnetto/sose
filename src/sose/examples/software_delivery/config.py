"""Configuration of the Software delivery domain (#735).

Every duration, capacity and scripted outcome here is an assumed model
parameter (EvidenceClass ``assumed``), not an empirical fact; the
specification lists them. Canonical mode runs the configured ``changes``, each
with a scripted path; workload mode ignores ``changes`` and samples each path.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from sose.domain.config import DomainConfig

ORIGIN = datetime(2027, 3, 1, 9, tzinfo=UTC)

Review = Literal["approve", "request_changes", "abandon"]
Build = Literal["pass", "fail"]
Rollout = Literal["complete", "abort"]
Bake = Literal["pass", "fail"]
Recovery = Literal["rollback", "hotfix"]
_POSITIVE = {"gt": timedelta(0)}


class ChangeSpec(BaseModel):
    """One canonical change and the path it takes.

    ``reviews``, ``builds`` and ``rollouts`` give one outcome per review round,
    CI run and rollout attempt; the last entry repeats once the tuple is used up.
    The hotfix fields script the hotfix change written when ``recovery`` is
    ``hotfix``; a failed hotfix falls back to a rollback.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    key: str = Field(pattern=r"^[a-z][a-z0-9_-]*$", max_length=64)
    submit_after: timedelta = Field(default=timedelta(0), ge=timedelta(0))
    reviews: tuple[Review, ...] = ("approve",)
    builds: tuple[Build, ...] = ("pass",)
    rollouts: tuple[Rollout, ...] = ("complete",)
    bake: Bake = "pass"
    recovery: Recovery = "rollback"
    hotfix_build: Build = "pass"
    hotfix_rollouts: tuple[Rollout, ...] = ("complete",)
    hotfix_bake: Bake = "pass"

    @model_validator(mode="after")
    def _terminates(self) -> ChangeSpec:
        if not self.reviews or not self.builds or not self.rollouts or not self.hotfix_rollouts:
            raise ValueError("every scripted outcome tuple needs at least one entry")
        if self.reviews[-1] == "request_changes":
            raise ValueError("the last review outcome repeats, so it cannot be request_changes")
        if self.builds[-1] == "fail" and self.reviews[-1] == "approve":
            raise ValueError("the last build outcome repeats, so an approved change needs a passing one")
        return self


DEFAULT_CHANGES = (
    ChangeSpec(key="checkout-retry"),
    ChangeSpec(key="search-filters"),
)


class SoftwareDeliveryConfig(DomainConfig):
    start_at: datetime = ORIGIN
    tick_step: timedelta = timedelta(minutes=15)
    random_seed: int = 7351

    # Finite resources (specification section 1).
    ci_runners: int = Field(default=1, ge=1, le=64)
    deploy_slots: int = Field(default=1, ge=1, le=8)
    responders: int = Field(default=1, ge=1, le=16)

    # Durations of the delivery path (assumed).
    review_time: timedelta = Field(default=timedelta(hours=4), **_POSITIVE)
    revision_time: timedelta = Field(default=timedelta(hours=6), **_POSITIVE)
    ci_time: timedelta = Field(default=timedelta(minutes=30), **_POSITIVE)
    rollout_time: timedelta = Field(default=timedelta(minutes=20), **_POSITIVE)
    bake_time: timedelta = Field(default=timedelta(hours=2), **_POSITIVE)
    rollback_time: timedelta = Field(default=timedelta(minutes=10), **_POSITIVE)
    hotfix_time: timedelta = Field(default=timedelta(hours=1), **_POSITIVE)
    max_rollout_attempts: int = Field(default=2, ge=1, le=10)

    # Canonical changes (workload mode samples its own).
    changes: tuple[ChangeSpec, ...] = DEFAULT_CHANGES
    auto_progress: bool = True

    @model_validator(mode="after")
    def _consistent(self) -> SoftwareDeliveryConfig:
        if self.tick_step <= timedelta(0):
            raise ValueError("tick_step must be positive")
        if self.bake_time < self.tick_step:
            # A bake outcome is planned at the boundary after go_live; it must fall after it.
            raise ValueError("bake_time must be at least one tick_step")
        keys = [change.key for change in self.changes]
        if len(set(keys)) != len(keys):
            raise ValueError("change keys must be unique")
        return self

    def change(self, key: str) -> ChangeSpec:
        return next(change for change in self.changes if change.key == key)
