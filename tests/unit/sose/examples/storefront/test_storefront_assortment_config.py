"""#1022: the opt-in brand and category tree of the storefront catalog configuration."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from sose.examples.storefront.assortment import parents_first
from sose.examples.storefront.config import DEFAULT_SKUS, StorefrontConfig
from sose.examples.storefront.statecharts import StorefrontSkuChart


def _skus(**categories):
    return [{**sku.model_dump(), **({"category": categories[sku.key]} if sku.key in categories else {})}
            for sku in DEFAULT_SKUS]


def test_an_unset_catalog_leaves_the_serialized_configuration_unchanged():
    config = StorefrontConfig()
    dumped = config.model_dump(mode="json")
    assert "categories" not in dumped
    assert all(set(sku) == {"key", "unit_price_minor", "allocation", "weight"} for sku in dumped["skus"])
    assert not config.catalogued


def test_branches_of_different_depths_and_uncategorized_skus_are_accepted():
    config = StorefrontConfig(
        categories=[{"key": "apparel"}, {"key": "tops", "parent": "apparel"},
                    {"key": "tees", "parent": "tops"}, {"key": "home"}],
        skus=_skus(tee="tees", mug="home"))
    assert config.catalogued and config.sku("poster").category is None
    assert config.model_dump(mode="json")["categories"][1] == {"key": "tops", "parent": "apparel"}
    assert [c.key for c in parents_first(config.categories)] == ["apparel", "home", "tops", "tees"]


def test_a_brand_alone_opts_in():
    skus = [{**DEFAULT_SKUS[0].model_dump(), "brand": "Acme"}, *(s.model_dump() for s in DEFAULT_SKUS[1:])]
    config = StorefrontConfig(skus=skus)
    assert config.catalogued and config.model_dump(mode="json")["skus"][0]["brand"] == "Acme"


@pytest.mark.parametrize(("categories", "skus", "message"), [
    ([{"key": "a"}, {"key": "a"}], None, r"categories\[1\]\.key: duplicate category 'a'"),
    ([{"key": "a", "parent": "ghost"}], None, r"categories\[0\]\.parent: unknown category 'ghost'"),
    ([{"key": "a", "parent": "a"}], None, r"categories\[0\]\.parent: the category tree has a cycle"),
    ([{"key": "root"}, {"key": "a", "parent": "b"}, {"key": "b", "parent": "a"}], None,
     r"categories\[1\]\.parent: the category tree has a cycle through 'a'"),
    ([{"key": "x", "parent": "a"}, {"key": "a", "parent": "b"}, {"key": "b", "parent": "a"}], None,
     r"categories\[1\]\.parent: the category tree has a cycle"),
    ([{"key": "home"}], {"tee": "apparel"}, r"skus\[0\]\.category: unknown category 'apparel'"),
    ([], {"mug": "home"}, r"skus\[1\]\.category: unknown category 'home'"),
])
def test_unknown_categories_and_cycles_are_refused_naming_the_field(categories, skus, message):
    with pytest.raises(ValidationError, match=message):
        StorefrontConfig(categories=categories, skus=_skus(**(skus or {})))


def test_a_classification_writes_only_the_values_it_is_given():
    machine = StorefrontSkuChart()
    machine.model.attributes = {"sku_key": "tee"}
    machine.send("classify", brand=None, category_id="c")
    assert machine.model.attributes == {"sku_key": "tee", "category_id": "c"}
