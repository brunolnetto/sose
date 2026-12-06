"""#733: the configuration refuses inconsistent journeys, campaigns and windows."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from sose.examples.catalog import metric_domain_catalog
from sose.examples.marketing_funnel.config import CampaignSpec, MarketingFunnelConfig

NURTURE = {"key": "lifecycle_nurture", "channel": "email", "daily_budget_minor": 0}


def test_the_default_configuration_is_valid_and_reachable_from_the_catalog():
    config = metric_domain_catalog().get("marketing_funnel").default_config()
    assert isinstance(config, MarketingFunnelConfig)
    assert config.campaign("paid_search_spring").channel == "paid_search"
    assert config.campaign_keys() == {"paid_search_spring", "lifecycle_nurture"}
    assert config.session_duration.total_seconds() == 360


@pytest.mark.parametrize(("changes", "message"), [
    ({"tick_step": "PT7H"}, "tick_step must divide one day"),
    ({"campaigns": [NURTURE, NURTURE]}, "campaign keys must be unique"),
    ({"nurture_campaign": "paid_search_spring"}, "nurture_campaign must name"),
    ({"nurture_email_days": [3, 1, 5, 8]}, "strictly increasing days >= 1"),
    ({"nurture_email_days": [0, 3, 5, 8]}, "strictly increasing days >= 1"),
    ({"nurture_email_days": [1, 3, 5, 14]}, "before the nurture window ends"),
    ({"email_open_after": "PT4H"}, "opened before it is clicked"),
    ({"email_send_offset": "PT22H"}, "within its send day"),
    ({"visit_days": [1, 2]}, "start with day 0"),
    ({"visit_sources": ["direct"]}, "one source per visit day"),
    ({"visit_sources": ["tv", "direct"]}, r"unknown campaigns: \['tv'\]"),
    ({"conversion_day": 0}, "conversion_day must be the last visit day"),
    ({"email_responses": ["open"]}, "one response per nurture email"),
    ({"session_start_offset": "PT23H55M"}, "must end within its day"),
])
def test_inconsistent_configurations_are_refused(changes, message):
    with pytest.raises(ValidationError, match=message):
        MarketingFunnelConfig.model_validate(changes)


def test_a_journey_without_conversion_is_valid():
    assert MarketingFunnelConfig.model_validate({"conversion_day": None}).conversion_day is None


@pytest.mark.parametrize(("spec", "message"), [
    ({"key": "direct", "channel": "display", "daily_budget_minor": 1}, "reserved"),
    ({"key": "x", "channel": "display", "daily_budget_minor": 1, "launch_day": 3, "end_day": 3},
     "end after it launches"),
    ({"key": "x", "channel": "tv", "daily_budget_minor": 1}, "channel"),
])
def test_inconsistent_campaigns_are_refused(spec, message):
    with pytest.raises(ValidationError, match=message):
        CampaignSpec.model_validate(spec)
