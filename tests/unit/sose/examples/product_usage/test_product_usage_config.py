"""#731: the Product usage configuration refuses inconsistent values."""
from __future__ import annotations

from datetime import timedelta

import pytest
from pydantic import ValidationError

from sose.examples.catalog import builtin_catalog, metric_domain_catalog
from sose.examples.product_usage.config import DEFAULT_FEATURES, ProductUsageConfig

STEP_ONLY = [{"key": "a", "onboarding_step": True}]


def test_the_default_configuration_round_trips_and_names_its_features():
    config = metric_domain_catalog().get("product_usage").default_config()
    assert ProductUsageConfig.model_validate_json(config.model_dump_json()) == config
    assert config.features == DEFAULT_FEATURES
    assert config.feature("run_report").key_feature
    assert config.session_duration == timedelta(minutes=20)


@pytest.mark.parametrize(("change", "message"), [
    ({"tick_step": "PT7H"}, "tick_step must divide one day"),
    ({"tick_step": "P2D"}, "tick_step must divide one day"),
    ({"features": []}, "non-empty set of unique keys"),
    ({"features": [{"key": "a", "key_feature": True}, {"key": "a"}]}, "unique keys"),
    ({"features": [{"key": "a", "weight": 0, "key_feature": True}]}, "positive weight"),
    ({"features": STEP_ONLY, "session_features": ["a"]}, "at least one key feature"),
    ({"session_features": ["missing"]}, "unknown features"),
    ({"visit_days": [2, 1]}, "strictly increasing"),
    ({"visit_days": [0, 1]}, "strictly increasing"),
    ({"purchase_day": 3}, "purchase_day must be 0 or one of visit_days"),
    ({"session_start_offset": "PT23H50M"}, "must end within its day"),
    ({"session_minutes": 1440}, "less than 1440"),
])
def test_inconsistent_configuration_is_refused(change, message):
    with pytest.raises(ValidationError, match=message):
        ProductUsageConfig(**change)


def test_a_purchase_on_the_signup_day_is_allowed():
    assert ProductUsageConfig(purchase_day=0).purchase_day == 0
    assert ProductUsageConfig(purchase_day=None).purchase_day is None


def test_the_domain_is_admitted_outside_the_pinned_builtin_catalog():
    assert "product_usage" in metric_domain_catalog().names(kind="domain")
    assert "product_usage" not in builtin_catalog().names(kind="domain")
