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
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    model_serializer,
    model_validator,
)

from sose.domain.config import DomainConfig

from .contact_config import CampaignContacts
from .script import ScriptedSession, check_script
from .vocabulary import CANCEL_REASONS, DECLINE_REASONS, REGIONS, RETURN_REASONS, SEGMENTS

ORIGIN = datetime(2027, 6, 7, 9, tzinfo=UTC)


KEY = r"^[a-z][a-z0-9_]*$"


class CategorySpec(BaseModel):
    """One node of the catalog's category tree (#1022): a root when ``parent`` is unset."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    key: str = Field(pattern=KEY, max_length=64)
    parent: str | None = Field(default=None, pattern=KEY, max_length=64)


class SkuSpec(BaseModel):
    """One listing: its price in minor units, its sellable allocation and its view weight.

    ``brand`` and ``category`` are opt-in catalog data of the catalog owner
    (#1022), omitted from the serialized configuration when unset.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    key: str = Field(pattern=KEY, max_length=64)
    unit_price_minor: int = Field(gt=0)
    allocation: int = Field(ge=0)
    weight: float = Field(default=1.0, ge=0, allow_inf_nan=False)
    brand: str | None = Field(default=None, min_length=1, max_length=64)
    category: str | None = Field(default=None, pattern=KEY, max_length=64)

    @model_serializer(mode="wrap")
    def _omit_unset_catalog_data(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data = handler(self)
        for name in ("brand", "category"):
            if getattr(self, name) is None:
                data.pop(name, None)
        return data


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


# Opt-in fields of the account population, omitted from the serialized configuration when unset.
_ACCOUNT_OPTIONS = ("closure_probability", "checkout_change_probability", "closed_account_visits")


class AccountPopulation(BaseModel):
    """Opt-in customer accounts of workload mode (#1021).

    ``size`` accounts may sign in to the sampled visits: a visit is linked with
    ``link_probability`` to one account drawn uniformly, so an account can return
    and buy again. An account is registered by its first linked visit, with a
    region and a segment drawn from ``regions`` and ``segments`` and a birth year
    in ``birth_years`` (inclusive), missing with ``birth_year_missing_probability``.
    A later visit changes the account's region (share ``region_change_share``) or
    segment with ``change_probability``. With the opt-in ``closure_probability``
    (#1061) a returning visit closes its account when nothing of it is still open
    (a session, an order or a return). With the opt-in
    ``checkout_change_probability`` an order placed by a signed-in visit changes
    the account's region (share ``region_change_share``) or segment at its
    placement. With ``closed_account_visits`` ``"leave"`` a visit that picks a
    closed account leaves at its first step instead of shopping as a guest
    (``"guest"``, the behaviour when unset). Every number is an assumed model parameter
    (EvidenceClass ``assumed``); the labels carry no behaviour. An unset opt-in
    field is omitted from the serialized configuration.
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
    closure_probability: float | None = Field(default=None, gt=0.0, le=1.0, allow_inf_nan=False)
    checkout_change_probability: float | None = Field(default=None, gt=0.0, le=1.0, allow_inf_nan=False)
    # What a visit that picks a closed account does: ``"guest"`` (unset) shops without an
    # account, ``"leave"`` leaves at its first step without buying (#1061).
    closed_account_visits: Literal["guest", "leave"] | None = None

    @model_serializer(mode="wrap")
    def _omit_unset_options(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data = handler(self)
        for name in _ACCOUNT_OPTIONS:
            if getattr(self, name) is None:
                data.pop(name, None)
        return data

    @model_validator(mode="after")
    def _consistent(self) -> AccountPopulation:
        for name in ("regions", "segments"):
            _check_labels(name, getattr(self, name))
        low, high = self.birth_years
        if not 1900 <= low <= high <= 2100:
            raise ValueError("birth_years must be an ordered pair of years in 1900..2100")
        for name in _ACCOUNT_OPTIONS:
            if getattr(self, name) is not None and self.link_probability == 0:
                raise ValueError(f"{name}: no visit signs in with link_probability 0, so it would do nothing")
        if self.closed_account_visits == "leave" and self.closure_probability is None:
            raise ValueError("closed_account_visits: 'leave' needs closure_probability, or no account closes")
        if self.checkout_change_probability is not None and not self._changeable():
            raise ValueError("checkout_change_probability: no dimension it may change has a second label "
                             "(regions, segments and region_change_share)")
        return self

    def _changeable(self) -> bool:
        """Whether a change can pick a dimension with two labels of positive weight."""
        def labels(mix: dict[str, float]) -> int:
            return sum(1 for weight in mix.values() if weight > 0)

        return ((self.region_change_share > 0 and labels(self.regions) > 1)
                or (self.region_change_share < 1 and labels(self.segments) > 1))


class DeliveryPromise(BaseModel):
    """Opt-in promised delivery date of workload mode (#1023).

    At placement an order is promised for delivery a whole number of ``days``
    later, drawn uniformly in the inclusive range; with ``missing_probability``
    the order gets no promise (its ``promised_delivery_at`` stays null, never a
    default). Assumed model parameters (EvidenceClass ``assumed``).
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    days: tuple[int, int] = (3, 6)
    missing_probability: float = Field(default=0.1, ge=0.0, le=1.0, allow_inf_nan=False)

    @model_validator(mode="after")
    def _ordered(self) -> DeliveryPromise:
        low, high = self.days
        if not 0 <= low <= high <= 365:
            raise ValueError("days must be an ordered pair of whole days in 0..365")
        return self


class ItemReturns(BaseModel):
    """Opt-in returns by order item of workload mode (#1023).

    A visit that decides ``return_order`` requests a return of some of its order's
    items ``return_after`` the delivery and, with ``second_return_probability``,
    a second one ``second_return_after`` later, of units not yet returned. Each
    item still open joins a return with ``line_probability`` (at least one does),
    with a quantity drawn uniformly among its units not yet returned. Its refund
    due is the price of the returned units, or ``partial_refund_share`` of it
    with ``partial_refund_probability``; its reason is drawn from
    ``return_reasons`` or missing (null) with ``reason_missing_probability``.
    Assumed model parameters (EvidenceClass ``assumed``). The refund itself is
    paid by ``cards_payments``: the storefront records only the amount due.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    line_probability: float = Field(default=0.6, ge=0.0, le=1.0, allow_inf_nan=False)
    second_return_probability: float = Field(default=0.25, ge=0.0, le=1.0, allow_inf_nan=False)
    second_return_after: timedelta = Field(default=timedelta(days=3), gt=timedelta(0))
    partial_refund_probability: float = Field(default=0.15, ge=0.0, le=1.0, allow_inf_nan=False)
    partial_refund_share: float = Field(default=0.5, ge=0.0, le=1.0, allow_inf_nan=False)
    reason_missing_probability: float = Field(default=0.2, ge=0.0, le=1.0, allow_inf_nan=False)


class StorefrontConfig(DomainConfig):
    start_at: datetime = ORIGIN
    tick_step: timedelta = Field(default=5 * M, gt=timedelta(0))
    random_seed: int = 7371

    skus: tuple[SkuSpec, ...] = DEFAULT_SKUS
    # Opt-in category tree of the catalog (#1022); omitted from the serialized
    # configuration when empty, so existing configurations are unchanged.
    categories: tuple[CategorySpec, ...] = ()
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
    # Opt-in promised delivery dates and item returns (#1023), read by workload mode
    # only; omitted from the serialized configuration when unset.
    delivery_promise: DeliveryPromise | None = None
    item_returns: ItemReturns | None = None
    # Opt-in campaign contacts linked to the orders (#1024), read by workload mode only;
    # omitted from the serialized configuration when unset.
    campaign_contacts: CampaignContacts | None = None

    @model_serializer(mode="wrap")
    def _omit_unset_options(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data = handler(self)
        if not self.categories:
            data.pop("categories", None)
        for name in ("accounts", "delivery_promise", "item_returns", "campaign_contacts"):
            if getattr(self, name) is None:
                data.pop(name, None)
        return data

    @model_validator(mode="after")
    def _consistent(self) -> StorefrontConfig:
        if self.tick_step > self.step_interval or self.step_interval % self.tick_step:
            raise ValueError("tick_step must divide step_interval so every shopper step is a planning boundary")
        _check_skus(self.skus)
        _check_categories(self.categories, self.skus)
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

    @property
    def catalogued(self) -> bool:
        """Whether the catalog data of #1022 is configured (categories or a brand)."""
        return bool(self.categories) or any(sku.brand or sku.category for sku in self.skus)


def _check_skus(skus: tuple[SkuSpec, ...]) -> None:
    keys = [sku.key for sku in skus]
    if not keys or len(set(keys)) != len(keys):
        raise ValueError("skus must be a non-empty set of unique keys")
    if not any(sku.weight > 0 for sku in skus):
        raise ValueError("at least one SKU needs a positive view weight")


def _check_categories(categories: tuple[CategorySpec, ...], skus: tuple[SkuSpec, ...]) -> None:
    """Unique keys, known parents and SKU categories, and no cycle; errors name the field."""
    parents = _category_parents(categories)
    _check_known_parents(categories, parents)
    _check_acyclic(categories, parents)
    for index, sku in enumerate(skus):
        if sku.category is not None and sku.category not in parents:
            raise ValueError(f"skus[{index}].category: unknown category {sku.category!r}")


def _category_parents(categories: tuple[CategorySpec, ...]) -> dict[str, str | None]:
    parents: dict[str, str | None] = {}
    for index, category in enumerate(categories):
        if category.key in parents:
            raise ValueError(f"categories[{index}].key: duplicate category {category.key!r}")
        parents[category.key] = category.parent
    return parents


def _check_known_parents(categories: tuple[CategorySpec, ...],
                         parents: dict[str, str | None]) -> None:
    for index, category in enumerate(categories):
        if category.parent is not None and category.parent not in parents:
            raise ValueError(f"categories[{index}].parent: unknown category {category.parent!r}")


def _check_acyclic(categories: tuple[CategorySpec, ...], parents: dict[str, str | None]) -> None:
    on_cycle = _cycle_nodes(parents)
    for index, category in enumerate(categories):
        if category.key in on_cycle:
            raise ValueError(f"categories[{index}].parent: the category tree has a cycle "
                             f"through {category.key!r}")


def _cycle_nodes(parents: dict[str, str | None]) -> set[str]:
    """The keys that lie on a cycle; each node is walked once (linear in the tree size)."""
    done: set[str] = set()
    on_cycle: set[str] = set()
    for start in parents:
        path: list[str] = []
        node: str | None = start
        while node is not None and node not in done and node not in path:
            path.append(node)
            node = parents[node]
        if node is not None and node in path:
            on_cycle.update(path[path.index(node):])
        done.update(path)
    return on_cycle


def _check_windows(config: StorefrontConfig) -> None:
    if config.cancel_after >= config.cancellation_window:
        raise ValueError("cancel_after must fall inside the cancellation window")
    if config.return_after >= config.return_window:
        raise ValueError("return_after must fall inside the return window")
    if config.item_returns is not None:
        _check_item_return_times(config, config.item_returns)


def _check_item_return_times(config: StorefrontConfig, returns: ItemReturns) -> None:
    """Both returns are requested at a planning boundary before the return window ends."""
    if returns.second_return_after < config.tick_step:
        raise ValueError("item_returns.second_return_after must be at least one tick_step")
    if config.return_after + returns.second_return_after + config.tick_step > config.return_window:
        raise ValueError("item_returns: return_after + second_return_after + tick_step must fit in the "
                         "return window")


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
