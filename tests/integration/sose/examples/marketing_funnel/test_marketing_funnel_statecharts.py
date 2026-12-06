"""#733: the charts, their registration and the domain's admission."""
from __future__ import annotations

import pytest

from sose.examples.catalog import builtin_catalog, metric_domain_catalog
from sose.examples.marketing_funnel.definition import definition
from sose.examples.marketing_funnel.foundation import REGISTERED_ENTITY_TYPES
from sose.examples.marketing_funnel.statecharts import (
    MarketingCampaignChart,
    MarketingConversionChart,
    MarketingEmailChart,
    MarketingLeadChart,
    MarketingSessionChart,
    MarketingVisitorChart,
)
from sose.examples.marketing_funnel.workload import MarketingFunnelWorkloadVisitorChart
from sose.statecharts.topology import graph_from_statechart
from sose.workload.decisions import chart_policy


def _edges(chart):
    return {(e.source, e.event, t) for e in graph_from_statechart(chart()).edges for t in e.targets}


def test_the_domain_is_admitted_by_the_metric_domain_catalog_and_not_the_builtin_one():
    assert metric_domain_catalog().get("marketing_funnel") is definition
    assert "marketing_funnel" in metric_domain_catalog().names(kind="domain")
    assert "marketing_funnel" not in builtin_catalog().names()


def test_every_canonical_chart_is_registered_and_no_workload_chart():
    names = {entry.name for entry in definition.registered_entity_types}
    assert names == {entry.name for entry in REGISTERED_ENTITY_TYPES}
    assert "marketing_funnel_workload_visitor" not in names
    assert definition.workload.case_entity_type.name == "marketing_funnel_workload_visitor"


CHARTS = {
    MarketingCampaignChart: {("planned", "launch", "live"), ("live", "end", "ended"),
                             ("planned", "cancel", "cancelled")},
    MarketingVisitorChart: {("anonymous", "identify", "identified")},
    MarketingSessionChart: {("scheduled", "start", "open"), ("open", "end", "ended"),
                            ("scheduled", "cancel", "cancelled")},
    MarketingConversionChart: {("planned", "record", "recorded"), ("planned", "discard", "void")},
    MarketingLeadChart: {("nurturing", "qualify", "mql"), ("nurturing", "recycle", "recycled"),
                         ("mql", "accept", "sql"), ("mql", "reject", "rejected")},
    MarketingEmailChart: {("queued", "deliver", "delivered"), ("queued", "bounce", "bounced"),
                          ("delivered", "open", "opened"), ("opened", "click", "clicked"),
                          ("delivered", "unsubscribe", "unsubscribed"), ("queued", "discard", "void")},
}


@pytest.mark.parametrize(("chart", "edges"), CHARTS.items(), ids=lambda c: getattr(c, "__name__", ""))
def test_each_chart_has_exactly_its_specified_transitions_and_samples_none(chart, edges):
    assert _edges(chart) == edges
    policy = chart_policy(chart)
    assert not [event for _, event, _ in edges if policy.is_probabilistically_eligible(event)]


def test_the_workload_visitor_chart_samples_only_its_decision_events():
    edges = _edges(MarketingFunnelWorkloadVisitorChart)
    assert {("pending", "arrive", "anonymous"), ("anonymous", "identify", "identified"),
            ("anonymous", "abandon", "abandoned"), ("identified", "complete", "completed")} <= edges
    policy = chart_policy(MarketingFunnelWorkloadVisitorChart)
    sampled = {event for _, event, _ in edges if policy.is_probabilistically_eligible(event)}
    assert sampled == {event for _, event, _ in edges} - {"arrive", "identify", "complete"}
    assert {event for source, event, _ in edges if source == "identified"} == {
        "complete", "ignore_email", "open_email", "click_email", "unsubscribe_email", "bounce_email",
        "accept_lead", "reject_lead"}
