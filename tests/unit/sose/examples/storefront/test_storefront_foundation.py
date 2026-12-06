"""#737: storefront identities, seeding and the mechanistic expectations."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from sose.examples.storefront.config import DEFAULT_SKUS, ORIGIN
from sose.examples.storefront.foundation import SKU, require, seed_listings, sku_id
from sose.examples.storefront.ground_truth import expectations, expected_cart_add
from sose.examples.storefront.workload_chart import StorefrontVisitChart
from sose.persistence.memory import MemoryPersistence


def test_seeding_lists_every_sku_once_and_keeps_existing_listings():
    store = MemoryPersistence()
    ids = seed_listings(store, owner_id="seed", now=ORIGIN, skus=DEFAULT_SKUS)
    poster = store.entity(SKU, sku_id("poster"))
    assert poster.attributes == {"sku_key": "poster", "unit_price_minor": 3000, "allocation": 1}
    assert seed_listings(store, owner_id="seed", now=ORIGIN, skus=DEFAULT_SKUS) == ids
    assert len([e for e in store.entities() if e.entity_type == SKU]) == 4


def test_require_names_a_missing_record():
    with pytest.raises(RuntimeError, match="storefront_sku was not persisted"):
        require(MemoryPersistence(), SKU, sku_id("sock"))


def test_expectations_follow_the_normalized_weights_and_their_overrides():
    default = expectations(SimpleNamespace(decisions={}), StorefrontVisitChart, 30)
    assert default["ecommerce.cart_add_rate"] == pytest.approx(0.25 / 0.45 * (1 - 0.55 ** 29))
    assert default["ecommerce.return_rate"] == pytest.approx(0.12 / 0.94)
    assert default["storefront.order_cancellation_rate"] == pytest.approx(0.06)
    assert default["storefront.payment_authorization_rate"] == pytest.approx(0.9)
    # Only cancellations: no order is ever delivered, so the return rate has no expectation.
    only_cancel = SimpleNamespace(decisions={"after_purchase": {"keep_order": 0, "return_order": 0}})
    assert expectations(only_cancel, StorefrontVisitChart, 30)["ecommerce.return_rate"] is None
    # The timeout truncates the chance to add: with two steps, one browse decision.
    assert expected_cart_add({"add_to_cart": 0.2, "leave": 0.3, "view_product": 0.5}, 2) == pytest.approx(0.2)
