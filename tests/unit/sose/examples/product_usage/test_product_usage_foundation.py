"""#731: seeding is idempotent and a missing record is a loud error."""
from __future__ import annotations

import pytest

from sose.examples.product_usage.foundation import FEATURE, USER, require, seed_reference
from sose.persistence.memory import MemoryPersistence


def test_seeding_twice_creates_each_record_once():
    store = MemoryPersistence()
    first = seed_reference(store, owner_id="product-usage")
    assert seed_reference(store, owner_id="product-usage") == first
    assert len([e for e in store.entities() if e.entity_type == FEATURE]) == len(first.feature_ids)
    assert [e.id for e in store.entities() if e.entity_type == USER] == [first.user_id]


def test_requiring_a_missing_record_raises():
    with pytest.raises(RuntimeError, match="product_user was not persisted: nobody"):
        require(MemoryPersistence(), USER, "nobody")
