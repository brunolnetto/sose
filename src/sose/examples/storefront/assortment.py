"""Brand and category tree of the SKU catalog (#1022), opt-in.

Master product data belongs to the catalog owner, as the allocation belongs to
the inventory owner: the storefront lists what it is given. When the catalog is
configured, seeding publishes every category, parents before children, and then
classifies every listing with its brand and category. Both are transitions of
the run, so the export carries the category tree (``storefront_category``, each
row with its ``parent_category_id``) and the classified listings
(``storefront_sku``, with ``brand`` and ``category_id`` when set). Nothing is
sampled. A configuration without categories or brands records nothing here.
"""

from __future__ import annotations

from .config import CategorySpec, StorefrontConfig
from .entities import StorefrontCategory
from .foundation import (
    CATEGORY,
    NAMESPACE,
    SKU,
    act,
    build_runtime,
    category_id,
    require,
    save_new,
    sku_id,
)


def _depth(category: CategorySpec, parents: dict[str, str | None]) -> int:
    depth, node = 0, category.parent
    while node is not None:
        depth, node = depth + 1, parents[node]
    return depth


def parents_first(categories: tuple[CategorySpec, ...]) -> list[CategorySpec]:
    """The categories by depth, in configuration order within a depth."""
    parents = {category.key: category.parent for category in categories}
    return sorted(categories, key=lambda category: _depth(category, parents))


def seed_assortment(persistence, *, owner_id: str, config: StorefrontConfig) -> None:
    """Publish the category tree and classify the listings (idempotent)."""
    if not config.catalogued:
        return
    context, engine = build_runtime(persistence, owner_id=owner_id, now=config.start_at)
    for spec in parents_first(config.categories):
        node = context.entities.create(StorefrontCategory, key=(NAMESPACE, spec.key), state="drafted", attributes={
            "category_key": spec.key,
            "parent_category_id": None if spec.parent is None else category_id(spec.parent)})
        save_new(persistence, owner_id, node)
        act(engine, require(persistence, CATEGORY, node.id), "publish", session=node.id, step=0)
    for sku in config.skus:
        listing = require(persistence, SKU, sku_id(sku.key))
        act(engine, listing, "classify", session=listing.id, step=0, brand=sku.brand,
            category_id=None if sku.category is None else category_id(sku.category))
