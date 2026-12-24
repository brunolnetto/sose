"""#1022: the category tree and the classified listings, from seeding to the export."""
from __future__ import annotations

import json

import pytest

from sose.examples.storefront.config import DEFAULT_SKUS
from sose.examples.storefront.foundation import CATEGORY, SKU, category_id, sku_id
from sose.examples.storefront.invariants import violations
from sose.persistence.memory import MemoryPersistence
from sose.sinks.canonical_export.producer import export_job
from tests.support.storefront import WORKLOAD, data, of_type, run, transitions

CATEGORIES = [{"key": "apparel"}, {"key": "tees", "parent": "tops"}, {"key": "tops", "parent": "apparel"},
              {"key": "home"}]
_CLASSIFIED = {"tee": {"brand": "acme", "category": "tees"}, "mug": {"category": "home"},
               "hoodie": {"brand": "acme", "category": "tops"}}
CATALOG = {"categories": CATEGORIES,
           "skus": [{**sku.model_dump(), **_CLASSIFIED.get(sku.key, {})} for sku in DEFAULT_SKUS]}


def _rows(root, name: str) -> list[dict]:
    (path,) = root.rglob(f"{name}.jsonl")
    return [json.loads(line) for line in path.read_text().splitlines()]


@pytest.mark.parametrize("workload", [None, WORKLOAD])
def test_the_export_rebuilds_the_tree_with_no_orphan_and_links_each_listing(tmp_path, workload):
    store = MemoryPersistence()
    export_job(run(store, config=CATALOG, ticks=20, workload=workload), tmp_path)
    categories = {row["entity_id"]: row for row in _rows(tmp_path, f"entity.{CATEGORY}")}
    assert {row["category_key"] for row in categories.values()} == {"apparel", "tees", "tops", "home"}
    assert all(row["state"] == "published" for row in categories.values())
    parents = {row["category_key"]: row["parent_category_id"] for row in categories.values()}
    assert all(parent is None or parent in categories for parent in parents.values())
    assert parents == {"apparel": None, "home": None, "tops": category_id("apparel"), "tees": category_id("tops")}
    skus = {row["sku_key"]: row for row in _rows(tmp_path, f"entity.{SKU}")}
    assert {key: (row["brand"], row["category_id"]) for key, row in skus.items()} == {
        "tee": ("acme", category_id("tees")), "mug": (None, category_id("home")),
        "hoodie": ("acme", category_id("tops")), "poster": (None, None)}
    assert all(row["category_id"] is None or row["category_id"] in categories for row in skus.values())
    assert violations(store) == []


def test_parents_are_published_before_their_children():
    store = MemoryPersistence()
    run(store, config=CATALOG, ticks=1)
    published = [e.entity_id for e in store.events()
                 if e.name == "entity.state_transition" and e.entity_type == CATEGORY]
    assert len(published) == len(CATEGORIES)
    position = {entity: index for index, entity in enumerate(published)}
    assert position[category_id("apparel")] < position[category_id("tops")] < position[category_id("tees")]
    assert transitions(store, sku_id("tee"))[0][0] == "classify"


def test_a_run_without_catalog_data_records_no_category_and_no_classification():
    store = MemoryPersistence()
    run(store, ticks=10)
    assert of_type(store, CATEGORY) == []
    assert all(transitions(store, sku_id(sku.key)) == [] for sku in DEFAULT_SKUS)
    assert all(set(e.attributes) == {"sku_key", "unit_price_minor", "allocation"} for e in of_type(store, SKU))


def test_a_restarted_catalogued_run_equals_a_continuous_one():
    continuous, restarted = MemoryPersistence(), MemoryPersistence()
    run(continuous, config=CATALOG, ticks=12, workload=WORKLOAD)
    run(restarted, config=CATALOG, ticks=12, workload=WORKLOAD, restart=True)
    assert data(continuous) == data(restarted)
