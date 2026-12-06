"""#737: the storefront configuration and the static check of scripted sessions."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from sose.examples.storefront.config import StorefrontConfig
from sose.examples.storefront.script import Action, parse_action, parse_after_purchase


def _session(*actions, after="keep", key="s"):
    return {"key": key, "start_offset": "PT10M", "actions": list(actions), "after_purchase": after}


def test_the_default_configuration_is_valid_and_scripts_six_sessions():
    config = StorefrontConfig()
    assert [s.key for s in config.sessions] == ["browser", "abandoner", "buyer", "collector", "latecomer",
                                                "canceller"]
    assert config.sku("poster").allocation == 1
    assert StorefrontConfig(tick_step="PT1M").tick_step.total_seconds() == 60


@pytest.mark.parametrize(("text", "action"), [
    ("view:tee", Action("view", "tee")),
    ("add:tee", Action("add", "tee", 1)),
    ("add:tee:3", Action("add", "tee", 3)),
    ("remove:tee", Action("remove", "tee")),
    ("checkout", Action("checkout")),
    ("leave", Action("leave")),
    ("pay:authorize", Action("authorize")),
    ("pay:decline:card_expired", Action("decline", reason="card_expired")),
])
def test_actions_parse(text, action):
    assert parse_action(text) == action


@pytest.mark.parametrize(("text", "message"), [
    ("jump", "unknown scripted action"), ("add:tee:0", "positive integer"), ("add:tee:x", "positive integer"),
    ("pay:decline:broke", "unknown decline reason"), ("pay", "unknown scripted action"),
    ("view", "unknown scripted action"),
])
def test_malformed_actions_are_refused(text, message):
    with pytest.raises(ValueError, match=message):
        parse_action(text)


def test_after_purchase_intentions_parse():
    assert parse_after_purchase("keep") == Action("keep")
    assert parse_after_purchase("cancel:changed_mind") == Action("cancel", reason="changed_mind")
    assert parse_after_purchase("return:damaged") == Action("return", reason="damaged")
    with pytest.raises(ValueError, match="unknown return reason"):
        parse_after_purchase("return:bored")
    with pytest.raises(ValueError, match="after_purchase must be"):
        parse_after_purchase("exchange:wrong_size")


@pytest.mark.parametrize(("sessions", "message"), [
    ([_session("add:tee")], "must start with a product view"),
    ([_session("view:tee", "add:mug")], "added before it is viewed"),
    ([_session("view:tee", "remove:tee")], "removed but not in the cart"),
    ([_session("view:sock")], "unknown SKU"),
    ([_session("view:tee", "checkout")], "non-empty cart"),
    ([_session("view:tee", "add:tee", "checkout", "checkout")], "non-empty cart and no open checkout"),
    ([_session("view:tee", "pay:authorize")], "needs an open checkout"),
    ([_session("view:tee", "add:tee", "checkout", "view:mug")], "not possible during a checkout"),
    ([_session("view:tee", "add:tee", "checkout", "pay:authorize", "leave")], "acts after it has ended"),
    ([_session("view:tee", "leave", "view:mug")], "acts after it has ended"),
    ([_session("view:tee", after="return:damaged")], "never places"),
    ([_session("view:tee"), _session("view:mug")], "unique"),
    ([_session(*["view:tee"] * 31)], "longer than session_timeout_steps"),
])
def test_scripts_no_shopper_could_follow_are_refused(sessions, message):
    with pytest.raises(ValidationError, match=message):
        StorefrontConfig(sessions=sessions)


def test_a_declined_payment_lets_the_shopper_check_out_again():
    config = StorefrontConfig(sessions=[_session("view:tee", "add:tee", "checkout", "pay:decline:card_expired",
                                                 "checkout", "pay:authorize", after="cancel:changed_mind")])
    assert config.sessions[0].after_purchase == "cancel:changed_mind"


@pytest.mark.parametrize(("fields", "message"), [
    ({"tick_step": "PT2M"}, "tick_step must divide step_interval"),
    ({"tick_step": "PT10M"}, "tick_step must divide step_interval"),
    ({"skus": []}, "non-empty set of unique keys"),
    ({"skus": [{"key": "a", "unit_price_minor": 1, "allocation": 1}] * 2}, "unique keys"),
    ({"skus": [{"key": "a", "unit_price_minor": 1, "allocation": 1, "weight": 0}], "sessions": []},
     "positive view weight"),
    ({"cancel_after": "PT1H"}, "inside the cancellation window"),
    ({"return_after": "P14D"}, "inside the return window"),
    ({"cancel_reasons": {"bored": 1.0}}, "unknown reasons"),
    ({"return_reasons": {"damaged": 0.0}}, "positive total"),
    ({"decline_reasons": {}}, "positive total"),
    ({"decline_reasons": {"card_expired": -1.0}}, "positive total"),
])
def test_inconsistent_configurations_are_refused(fields, message):
    with pytest.raises(ValidationError, match=message):
        StorefrontConfig(**fields)
