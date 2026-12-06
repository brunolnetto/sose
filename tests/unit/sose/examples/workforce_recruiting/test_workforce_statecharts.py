"""#734: topology, strictness and invariants of the workforce recruiting StateCharts."""

from __future__ import annotations

import pytest
from statemachine.exceptions import TransitionNotAllowed

from sose.domain.entity import Entity
from sose.examples.workforce_recruiting.entities import (
    ABSENCE,
    APPLICATION,
    EMPLOYEE,
    OFFER,
    REQUISITION,
    SEPARATION,
    Absence,
    Application,
    Employee,
    JobRequisition,
    Offer,
    Separation,
)
from sose.examples.workforce_recruiting.foundation import REGISTERED_ENTITY_TYPES, build_registry
from sose.examples.workforce_recruiting.statecharts import (
    ABSENCE_EVENTS,
    APPLICATION_EVENTS,
    EMPLOYED_STATES,
    EMPLOYEE_EVENTS,
    OFFER_EVENTS,
    REQUISITION_EVENTS,
    SEPARATION_EVENTS,
    AbsenceChart,
    ApplicationChart,
    EmployeeChart,
    JobRequisitionChart,
    OfferChart,
    SeparationChart,
)
from sose.statecharts.topology import graph_from_statechart, policy_from_statechart

CHARTS = {
    JobRequisitionChart: REQUISITION_EVENTS,
    ApplicationChart: APPLICATION_EVENTS,
    OfferChart: OFFER_EVENTS,
    EmployeeChart: EMPLOYEE_EVENTS,
    AbsenceChart: ABSENCE_EVENTS,
    SeparationChart: SEPARATION_EVENTS,
}


def _edges(chart_type) -> set[tuple[str, str, tuple[str, ...]]]:
    graph = graph_from_statechart(chart_type())
    return {(edge.source, edge.event, edge.targets) for edge in graph.edges}


def _finals(chart_type) -> set[str]:
    return {state.id for state in chart_type.states if state.final}


def test_entity_types_are_stable_and_registered_once():
    assert [JobRequisition(id="r").entity_type, Application(id="a").entity_type,
            Offer(id="o").entity_type, Employee(id="e").entity_type,
            Absence(id="x").entity_type, Separation(id="s").entity_type] == [
        REQUISITION, APPLICATION, OFFER, EMPLOYEE, ABSENCE, SEPARATION]
    registry = build_registry()
    assert [entry.name for entry in REGISTERED_ENTITY_TYPES] == [
        REQUISITION, APPLICATION, OFFER, EMPLOYEE, ABSENCE, SEPARATION]
    for entry in REGISTERED_ENTITY_TYPES:
        assert registry.supports(entry.name)


@pytest.mark.parametrize("chart_type, events", CHARTS.items())
def test_every_declared_event_is_a_chart_event_and_none_is_sampled(chart_type, events):
    assert {edge[1] for edge in _edges(chart_type)} == set(events)
    assert policy_from_statechart(chart_type()).events == ()
    assert chart_type.allow_event_without_transition is False


def test_requisition_has_at_most_one_outstanding_offer_and_two_ends():
    assert _edges(JobRequisitionChart) == {
        ("open", "extend_offer", ("offer_pending",)),
        ("offer_pending", "reopen", ("open",)),
        ("offer_pending", "fill", ("filled",)),
        ("open", "cancel", ("cancelled",)),
    }
    assert _finals(JobRequisitionChart) == {"filled", "cancelled"}


def test_application_reaches_hire_only_through_screening_interview_and_offer():
    edges = _edges(ApplicationChart)
    into_hired = {edge for edge in edges if edge[2] == ("hired",)}
    assert into_hired == {("offered", "hire", ("hired",))}
    assert ("shortlisted", "extend_offer", ("offered",)) in edges
    assert ("interviewing", "complete_interview", ("shortlisted",)) in edges
    assert ("screening", "pass_screening", ("interview_scheduled",)) in edges
    # An offered candidate is never rejected or withdrawn: the offer ends first.
    assert not {edge for edge in edges if edge[0] == "offered"
                and edge[1] in {"reject", "withdraw"}}
    assert _finals(ApplicationChart) == {
        "hired", "rejected", "withdrawn", "no_show", "offer_declined", "offer_expired"}


def test_offer_ends_exactly_once():
    assert _edges(OfferChart) == {
        ("extended", "accept", ("accepted",)),
        ("extended", "decline", ("declined",)),
        ("extended", "expire", ("expired",)),
    }


def test_employee_lifecycle_counts_every_employed_state_and_exits_once():
    edges = _edges(EmployeeChart)
    assert ("active", "change_role", ("active",)) in edges
    assert {edge for edge in edges if edge[2] == ("serving_notice",)} == {
        ("active", "resign", ("serving_notice",)),
        ("active", "dismiss", ("serving_notice",)),
    }
    assert {state.id for state in EmployeeChart.states} - _finals(EmployeeChart) == EMPLOYED_STATES
    assert _finals(EmployeeChart) == {"exited"}
    assert _edges(AbsenceChart) == {("ongoing", "close", ("closed",))}
    assert _edges(SeparationChart) == {("notice_period", "complete", ("completed",))}


@pytest.mark.parametrize("chart_type, state, event", [
    (ApplicationChart, "applied", "hire"),
    (ApplicationChart, "offered", "reject"),
    (JobRequisitionChart, "filled", "reopen"),
    (OfferChart, "accepted", "decline"),
    (EmployeeChart, "on_leave", "resign"),
    (EmployeeChart, "exited", "complete_onboarding"),
])
def test_an_illegal_event_raises_instead_of_being_ignored(chart_type, state, event):
    model = Entity(id="x", entity_type="t", state=state)
    chart = chart_type(model=model)
    with pytest.raises(TransitionNotAllowed):
        chart.send(event)
    assert model.state == state


def test_a_role_change_is_a_recorded_self_transition():
    model = Entity(id="e", entity_type=EMPLOYEE, state="active")
    chart = EmployeeChart(model=model)
    chart.send("change_role")
    assert model.state == "active"
