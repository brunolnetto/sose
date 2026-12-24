"""Configuration of the Storefront domain (#737).

Every behavioural number here is an assumed model parameter (EvidenceClass
``assumed``), not an empirical fact; the specification lists them. A SKU's
``allocation`` is an exogenous input: the units of stock the inventory owner
(``warehouse_management``) makes sellable on the storefront.

A shopper acts once per ``step_interval`` from the start of its session, so
``tick_step`` must divide ``step_interval``: every step is a planning boundary.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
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

from .script import ScriptedSession, check_script
from .vocabulary import CANCEL_REASONS, DECLINE_REASONS, REGIONS, RETURN_REASONS, SEGMENTS

ORIGIN = datetime(2027, 6, 7, 9, tzinfo=UTC)


class SkuSpec(BaseModel):
    """One listing: its price in minor units, its sellable allocation and its view weight."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    key: str = Field(pattern=r"^[a-z][a-z0-9_]*$", max_length=64)
    unit_price_minor: int = Field(gt=0)
    allocation: int = Field(ge=0)
    weight: float = Field(default=1.0, ge=0, allow_inf_nan=False)


DEFAULT_SKUS = (
    SkuSpec(key="tee", unit_price_minor=2500, allocation=500, weight=4.0),
    SkuSpec(key="mug", unit_price_minor=1200, allocation=500, weight=3.0),
    SkuSpec(key="hoodie", unit_price_minor=6000, allocation=200, weight=2.0),
    # A limited edition: its allocation is what binds checkouts.
    SkuSpec(key="poster", unit_price_minor=3000, allocation=1, weight=1.0),
)

M = timedelta(minutes=1)

DEFAULT_SCRIPT = (
    ScriptedSession(key="browser", start_offset=10 * M, actions=("view:tee", "view:mug", "leave")),
    ScriptedSession(key="abandoner", start_offset=10 * M, actions=(
        "view:tee", "add:tee", "view:mug", "add:mug", "remove:mug", "leave")),
    ScriptedSession(key="buyer", start_offset=15 * M, after_purchase="return:wrong_size", actions=(
        "view:hoodie", "add:hoodie:2", "view:tee", "add:tee", "checkout",
        "pay:decline:insufficient_funds", "checkout", "pay:authorize")),
    ScriptedSession(key="collector", start_offset=20 * M, actions=(
        "view:poster", "add:poster", "checkout", "pay:authorize")),
    ScriptedSession(key="latecomer", start_offset=25 * M, actions=(
        "view:poster", "add:poster", "checkout", "pay:authorize")),
    ScriptedSession(key="canceller", start_offset=30 * M, after_purchase="cancel:found_cheaper", actions=(
        "view:mug", "add:mug:3", "checkout", "pay:authorize")),
)


def _weights(vocabulary: tuple[str, ...]) -> dict[str, float]:
    return dict.fromkeys(vocabulary, 1.0)


class AccountPopulation(BaseModel):
    """Opt-in customer accounts of workload mode (#1021).

    ``size`` accounts may sign in to the sampled visits: a visit is linked with
    ``link_probability`` to one account drawn uniformly, so an account can return
    and buy again. An account is registered by its first linked visit, with a
    region and a segment drawn from ``regions`` and ``segments`` and a birth year
    in ``birth_years`` (inclusive), missing with ``birth_year_missing_probability``.
    A later visit changes the account's region (share ``region_change_share``) or
    segment with ``change_probability``. Every number is an assumed model
    parameter (EvidenceClass ``assumed``); the labels carry no behaviour.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    size: int = Field(default=40, ge=1, le=1_000_000)
    link_probability: float = Field(default=0.7, ge=0.0, le=1.0, allow_inf_nan=False)
    regions: dict[str, float] = Field(default_factory=lambda: _weights(REGIONS))
    segments: dict[str, float] = Field(default_factory=lambda: _weights(SEGMENTS))
    birth_years: tuple[int, int] = (1950, 2007)
    birth_year_missing_probability: float = Field(default=0.15, ge=0.0, le=1.0, allow_inf_nan=False)
    change_probability: float = Field(default=0.2, ge=0.0, le=1.0, allow_inf_nan=False)
    region_change_share: float = Field(default=0.5, ge=0.0, le=1.0, allow_inf_nan=False)

    @model_validator(mode="after")
    def _consistent(self) -> AccountPopulation:
        for name in ("regions", "segments"):
            _check_labels(name, getattr(self, name))
        low, high = self.birth_years
        if not 1900 <= low <= high <= 2100:
            raise ValueError("birth_years must be an ordered pair of years in 1900..2100")
        return self


class StorefrontConfig(DomainConfig):
    start_at: datetime = ORIGIN
    tick_step: timedelta = Field(default=5 * M, gt=timedelta(0))
    random_seed: int = 7371

    skus: tuple[SkuSpec, ...] = DEFAULT_SKUS
    step_interval: timedelta = Field(default=5 * M, gt=timedelta(0), le=timedelta(hours=1))
    session_timeout_steps: int = Field(default=30, ge=2, le=1000)

    cancellation_window: timedelta = Field(default=timedelta(hours=1), gt=timedelta(0))
    cancel_after: timedelta = Field(default=20 * M, gt=timedelta(0))
    delivery_lead_time: timedelta = Field(default=timedelta(days=3), gt=timedelta(0))
    return_window: timedelta = Field(default=timedelta(days=14), gt=timedelta(0))
    return_after: timedelta = Field(default=timedelta(days=5), gt=timedelta(0))
    return_transit: timedelta = Field(default=timedelta(days=4), gt=timedelta(0))

    # Reason mixes of workload mode (labels only; see vocabulary.py).
    decline_reasons: dict[str, float] = Field(default_factory=lambda: _weights(DECLINE_REASONS))
    cancel_reasons: dict[str, float] = Field(default_factory=lambda: _weights(CANCEL_REASONS))
    return_reasons: dict[str, float] = Field(default_factory=lambda: _weights(RETURN_REASONS))

    # Canonical sessions (workload mode samples instead).
    sessions: tuple[ScriptedSession, ...] = DEFAULT_SCRIPT

    # Opt-in customer accounts (#1021), read by workload mode only; omitted from the
    # serialized configuration when unset, so canonical configurations are unchanged.
    accounts: AccountPopulation | None = None

    @model_serializer(mode="wrap")
    def _omit_unset_accounts(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data = handler(self)
        if self.accounts is None:
            data.pop("accounts", None)
        return data

    @model_validator(mode="after")
    def _consistent(self) -> StorefrontConfig:
        if self.tick_step > self.step_interval or self.step_interval % self.tick_step:
            raise ValueError("tick_step must divide step_interval so every shopper step is a planning boundary")
        _check_skus(self.skus)
        _check_windows(self)
        for name, vocabulary in (("decline_reasons", DECLINE_REASONS), ("cancel_reasons", CANCEL_REASONS),
                                 ("return_reasons", RETURN_REASONS)):
            _check_mix(name, getattr(self, name), vocabulary)
        keys = [session.key for session in self.sessions]
        if len(set(keys)) != len(keys):
            raise ValueError("scripted session keys must be unique")
        for session in self.sessions:
            check_script(session, {sku.key for sku in self.skus}, self.session_timeout_steps)
        return self

    def sku(self, key: str) -> SkuSpec:
        return next(sku for sku in self.skus if sku.key == key)


def _check_skus(skus: tuple[SkuSpec, ...]) -> None:
    keys = [sku.key for sku in skus]
    if not keys or len(set(keys)) != len(keys):
        raise ValueError("skus must be a non-empty set of unique keys")
    if not any(sku.weight > 0 for sku in skus):
        raise ValueError("at least one SKU needs a positive view weight")


def _check_windows(config: StorefrontConfig) -> None:
    if config.cancel_after >= config.cancellation_window:
        raise ValueError("cancel_after must fall inside the cancellation window")
    if config.return_after >= config.return_window:
        raise ValueError("return_after must fall inside the return window")


_LABEL = re.compile(r"[a-z][a-z0-9_]{0,63}")


def _check_labels(name: str, mix: dict[str, float]) -> None:
    for label in mix:
        if not _LABEL.fullmatch(label):
            raise ValueError(f"{name} label {label!r} must be a lower-case snake_case word")
    if not mix or any(weight < 0 for weight in mix.values()) or not 0 < sum(mix.values()) < float("inf"):
        raise ValueError(f"{name} needs non-negative weights with a positive, finite total")


def _check_mix(name: str, mix: dict[str, float], vocabulary: tuple[str, ...]) -> None:
    unknown = sorted(set(mix) - set(vocabulary))
    if unknown:
        raise ValueError(f"{name} names unknown reasons: {unknown}")
    if not mix or any(weight < 0 for weight in mix.values()) or not sum(mix.values()) > 0:
        raise ValueError(f"{name} needs non-negative weights with a positive total")
