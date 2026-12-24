"""Configuration of the Storefront domain (#737).

Every behavioural number here is an assumed model parameter (EvidenceClass
``assumed``), not an empirical fact; the specification lists them. A SKU's
``allocation`` is an exogenous input: the units of stock the inventory owner
(``warehouse_management``) makes sellable on the storefront.

A shopper acts once per ``step_interval`` from the start of its session, so
``tick_step`` must divide ``step_interval``: every step is a planning boundary.
"""

from __future__ import annotations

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
from .vocabulary import CANCEL_REASONS, DECLINE_REASONS, RETURN_REASONS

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

    @model_serializer(mode="wrap")
    def _omit_unset_categories(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data = handler(self)
        if not self.categories:
            data.pop("categories", None)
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


def _check_mix(name: str, mix: dict[str, float], vocabulary: tuple[str, ...]) -> None:
    unknown = sorted(set(mix) - set(vocabulary))
    if unknown:
        raise ValueError(f"{name} names unknown reasons: {unknown}")
    if not mix or any(weight < 0 for weight in mix.values()) or not sum(mix.values()) > 0:
        raise ValueError(f"{name} needs non-negative weights with a positive total")
