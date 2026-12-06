"""#731: the Product usage StateCharts and their registration."""
from __future__ import annotations

import pytest

from sose.examples.catalog import metric_domain_catalog
from sose.examples.product_usage.entities import ProductSession
from sose.examples.product_usage.foundation import REGISTERED_ENTITY_TYPES, build_runtime, dispatch
from sose.examples.product_usage.statecharts import (
    ProductActivationChart,
    ProductFeatureUseChart,
    ProductOnboardingChart,
    ProductSessionChart,
    ProductTrialChart,
    ProductUserChart,
)
from sose.examples.product_usage.workload import ProductUsageWorkloadUserChart
from sose.persistence.memory import MemoryPersistence
from sose.statecharts.topology import graph_from_statechart


def _edges(chart):
    return {(e.source, e.event, t) for e in graph_from_statechart(chart()).edges for t in e.targets}


def test_the_domain_registers_every_canonical_chart_and_no_workload_chart():
    definition = metric_domain_catalog().get("product_usage")
    names = {entry.name for entry in definition.registered_entity_types}
    assert names == {entry.name for entry in REGISTERED_ENTITY_TYPES}
    assert "product_usage_workload_user" not in names
    assert definition.workload.case_entity_type.name == "product_usage_workload_user"


@pytest.mark.parametrize(("chart", "edges"), [
    (ProductUserChart, {("active", "close", "closed")}),
    (ProductTrialChart, {("active", "purchase", "converted"), ("expired", "purchase", "upgraded"),
                         ("active", "expire", "expired"), ("active", "cancel", "cancelled"),
                         ("expired", "cancel", "cancelled")}),
    (ProductOnboardingChart, {("in_progress", "complete", "completed"), ("in_progress", "lapse", "lapsed"),
                              ("in_progress", "cancel", "cancelled")}),
    (ProductActivationChart, {("tracking", "activate", "activated"), ("tracking", "miss", "missed"),
                              ("tracking", "cancel", "cancelled")}),
    (ProductSessionChart, {("scheduled", "start", "open"), ("open", "end", "ended"),
                           ("scheduled", "cancel", "cancelled")}),
    (ProductFeatureUseChart, {("planned", "use", "used"), ("planned", "discard", "void")}),
])
def test_each_chart_has_exactly_its_specified_transitions(chart, edges):
    assert _edges(chart) == edges


def test_the_workload_user_chart_samples_only_its_decision_events():
    edges = _edges(ProductUsageWorkloadUserChart)
    assert ("pending", "sign_up", "active") in edges
    assert ("active", "abandon", "abandoned") in edges
    assert {e for _, e, _ in edges} == {"sign_up", "return_visit", "stay_away", "abandon", "buy",
                                        "defer_purchase"}
    policy = ProductUsageWorkloadUserChart.sose_transition_policy
    assert not policy.is_probabilistically_eligible("sign_up")


@pytest.mark.parametrize(("chart", "first", "illegal"), [
    (ProductTrialChart, "purchase", "cancel"),
    (ProductSessionChart, "cancel", "start"),
    (ProductFeatureUseChart, "discard", "use"),
    (ProductActivationChart, "activate", "miss"),
    (ProductOnboardingChart, "lapse", "complete"),
])
def test_a_terminal_record_ignores_later_events(chart, first, illegal):
    machine = chart()
    machine.send(first)
    reached = machine.current_state_value
    machine.send(illegal)
    assert machine.current_state_value == reached


def test_an_illegal_command_leaves_the_entity_and_the_event_log_unchanged():
    persistence = MemoryPersistence()
    context, engine = build_runtime(persistence, owner_id="charts")
    session = context.entities.create(ProductSession, key=("charts",), state="scheduled", attributes={})
    with persistence.transaction() as uow:
        uow.save_entity(session)
    dispatch(engine, session, "end", user="charts")
    assert persistence.entity("product_session", session.id).state == "scheduled"
    assert persistence.events() == ()
