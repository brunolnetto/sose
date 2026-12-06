"""#735: the Software delivery configuration refuses paths that cannot end."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from sose.examples.software_delivery.config import ChangeSpec, SoftwareDeliveryConfig


def test_the_default_configuration_has_two_changes_competing_for_one_runner():
    config = SoftwareDeliveryConfig()
    assert [c.key for c in config.changes] == ["checkout-retry", "search-filters"]
    assert config.ci_runners == config.deploy_slots == config.responders == 1
    assert config.change("search-filters").bake == "pass"


@pytest.mark.parametrize("spec, message", [
    ({"key": "a", "reviews": ()}, "at least one entry"),
    ({"key": "a", "reviews": ("request_changes",)}, "cannot be request_changes"),
    ({"key": "a", "builds": ("fail",)}, "needs a passing one"),
    ({"key": "Bad Key"}, "pattern"),
])
def test_a_change_whose_scripted_path_cannot_end_is_refused(spec, message):
    with pytest.raises(ValidationError, match=message):
        ChangeSpec.model_validate(spec)


def test_a_change_abandoned_after_failing_builds_is_a_valid_path():
    spec = ChangeSpec(key="a", reviews=("approve", "abandon"), builds=("fail",))
    assert spec.builds == ("fail",)


@pytest.mark.parametrize("config, message", [
    ({"changes": [{"key": "a"}, {"key": "a"}]}, "unique"),
    ({"tick_step": "PT0S"}, "tick_step must be positive"),
    ({"ci_runners": 0}, "greater than or equal to 1"),
    ({"bake_time": "PT0S"}, "greater than 0"),
    ({"tick_step": "PT1H", "bake_time": "PT30M"}, "bake_time must be at least one tick_step"),
])
def test_an_inconsistent_configuration_is_refused(config, message):
    with pytest.raises(ValidationError, match=message):
        SoftwareDeliveryConfig.model_validate(config)
