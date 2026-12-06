"""Audit, finding, complaint and CAPA StateCharts: topology, every guard, recorded facts (#738).

Each guard is exercised with a missing and an invalid argument (both refused, state
unchanged) and with a valid one (taken, its fact recorded).
"""

from __future__ import annotations

import pytest
from statemachine.exceptions import TransitionNotAllowed

from sose.domain.entity import Entity
from sose.examples.audit_capa_complaints import vocabulary as v
from sose.examples.audit_capa_complaints.statecharts import (
    AuditChart,
    CapaChart,
    ComplaintChart,
    FindingChart,
)
from sose.examples.audit_capa_complaints.workload_chart import (
    DECISION_POINTS,
    WEIGHTS,
    WorkloadComplaintChart,
)

CHARTS = (
    (AuditChart, v.AUDIT_STATES, {"closed", "cancelled"}, v.AUDIT_EVENTS),
    (FindingChart, v.FINDING_STATES, {"observation", "withdrawn", "closed"}, v.FINDING_EVENTS),
    (ComplaintChart, v.COMPLAINT_STATES, {"merged", "closed"}, v.COMPLAINT_EVENTS),
    (CapaChart, v.CAPA_STATES, {"closed", "cancelled"}, v.CAPA_EVENTS),
)


@pytest.mark.parametrize(("chart", "states", "finals", "events"), CHARTS)
def test_each_chart_matches_the_vocabulary(chart, states, finals, events) -> None:
    assert tuple(state.id for state in chart.states) == states
    assert {state.id for state in chart.states if state.final} == set(finals)
    assert {event.id for event in chart.events} == set(events)
    assert chart.allow_event_without_transition is False


def _machine(chart, state: str, **attributes):
    entity = Entity(id="x", entity_type="t", state=state, attributes=dict(attributes))
    return chart(model=entity, state_field="state"), entity


COMPLAINT_CHARTS = (ComplaintChart, WorkloadComplaintChart)
# (chart, from state, event, refused keyword sets, accepted keywords, to state, recorded facts)
GUARDS = [
    (AuditChart, "planned", "start", [{}, {"lead_auditor": ""}, {"lead_auditor": 7}],
     {"lead_auditor": "ana"}, "fieldwork", {"lead_auditor": "ana"}),
    (AuditChart, "fieldwork", "report",
     [{}, {"requirements_audited": 0}, {"requirements_audited": "12"},
      {"requirements_audited": True}],
     {"requirements_audited": 12}, "reported", {"requirements_audited": 12}),
    (AuditChart, "reported", "close", [{}, {"open_nonconformities": 1},
                                        {"open_nonconformities": "0"}],
     {"open_nonconformities": 0}, "closed", {}),
    (AuditChart, "planned", "cancel", [{}, {"reason": "bored"}],
     {"reason": "scope_change"}, "cancelled", {"cancel_reason": "scope_change"}),
    (FindingChart, "raised", "confirm",
     [{}, {"capa_id": "c-1"}, {"grade": "critical", "capa_id": "c-1"}, {"grade": "major"},
      {"grade": "minor", "capa_id": ""}],
     {"grade": "major", "capa_id": "c-1"}, "nonconformity", {"grade": "major", "capa_id": "c-1"}),
    (FindingChart, "raised", "note", [{}, {"rationale": ""}],
     {"rationale": "good practice gap"}, "observation", {"rationale": "good practice gap"}),
    (FindingChart, "nonconformity", "withdraw", [{}, {"reason": "auditee disagrees"}],
     {"reason": "evidence_misread"}, "withdrawn", {"withdrawal_reason": "evidence_misread"}),
    (FindingChart, "nonconformity", "close", [{}, {"verification": ""}],
     {"verification": "v-1"}, "closed", {"verification": "v-1"}),
    *[(chart, "received", "merge", [{}, {"duplicate_of": ""}, {"duplicate_of": 3}],
       {"duplicate_of": "c-0"}, "merged", {"duplicate_of": "c-0"}) for chart in COMPLAINT_CHARTS],
    *[(chart, "received", "assign",
       [{}, {"engineer_request": "r-1"}, {"engineer_request": "r-1", "engineer_reserved": "yes"},
        {"engineer_request": "", "engineer_reserved": True}],
       {"engineer_request": "r-1", "engineer_reserved": True}, "investigating",
       {"engineer_request": "r-1"}) for chart in COMPLAINT_CHARTS],
    *[(chart, "investigating", "substantiate",
       [{}, {"capa_id": "c-1"}, {"root_cause": ""}, {"root_cause": "seal", "capa_id": ""}],
       {"root_cause": "seal", "capa_id": "c-1"}, "substantiated",
       {"root_cause": "seal", "capa_id": "c-1"}) for chart in COMPLAINT_CHARTS],
    *[(chart, "investigating", "dismiss", [{}, {"reason": "customer wrong"}],
       {"reason": "misuse"}, "unsubstantiated", {"dismissal_reason": "misuse"})
      for chart in COMPLAINT_CHARTS],
    *[(chart, "unsubstantiated", "close", [{}, {"resolution": "corrected"},
                                           {"resolution": "capa_closed"}],
       {"resolution": "response_sent"}, "closed", {"resolution": "response_sent"})
      for chart in COMPLAINT_CHARTS],
    *[(chart, "substantiated", "close", [{}, {"resolution": "response_sent"},
                                         {"resolution": "fixed"}],
       {"resolution": "capa_closed"}, "closed", {"resolution": "capa_closed"})
      for chart in COMPLAINT_CHARTS],
    (CapaChart, "investigating", "approve_plan",
     [{}, {"root_cause": "seal"}, {"action_plan": "replace"},
      {"root_cause": "", "action_plan": "replace"}],
     {"root_cause": "seal", "action_plan": "replace"}, "implementing",
     {"root_cause": "seal", "action_plan": "replace"}),
    (CapaChart, "implementing", "submit", [{}, {"evidence": ""}],
     {"evidence": "e-1"}, "verifying", {"evidence": "e-1"}),
    (CapaChart, "verifying", "confirm_effective", [{}, {"verification": None}],
     {"verification": "v-1"}, "closed", {"verification": "v-1"}),
    (CapaChart, "verifying", "reopen", [{}, {"gap": ""}],
     {"gap": "g-1"}, "implementing", {"rounds": 1, "last_gap": "g-1"}),
    *[(CapaChart, state, "cancel", [{}, {"reason": "budget"}], {"reason": "superseded"},
       "cancelled", {"cancel_reason": "superseded"})
      for state in ("investigating", "implementing", "verifying")],
]


@pytest.mark.parametrize(("chart", "state", "event", "refused", "accepted", "target", "facts"),
                         GUARDS, ids=lambda item: getattr(item, "__name__", None))
def test_every_guard_refuses_a_missing_or_invalid_argument(chart, state, event, refused, accepted,
                                                           target, facts) -> None:
    for kwargs in refused:
        machine, entity = _machine(chart, state)
        with pytest.raises(TransitionNotAllowed):
            machine.send(event, **kwargs)
        assert (entity.state, entity.attributes) == (state, {}), kwargs
    machine, entity = _machine(chart, state)
    machine.send(event, **accepted)
    assert (entity.state, entity.attributes) == (target, facts)


@pytest.mark.parametrize(("chart", "state", "event", "kwargs"), [
    (AuditChart, "planned", "report", {"requirements_audited": 3}),
    (AuditChart, "fieldwork", "cancel", {"reason": "scope_change"}),
    (FindingChart, "observation", "withdraw", {"reason": "evidence_misread"}),
    (FindingChart, "raised", "close", {"verification": "v"}),
    (ComplaintChart, "investigating", "merge", {"duplicate_of": "c-0"}),
    (ComplaintChart, "received", "close", {"resolution": "response_sent"}),
    (CapaChart, "investigating", "submit", {"evidence": "e"}),
    (CapaChart, "closed", "cancel", {"reason": "superseded"}),
    (CapaChart, "implementing", "confirm_effective", {"verification": "v"}),
])
def test_an_event_its_state_does_not_allow_is_refused(chart, state, event, kwargs) -> None:
    machine, entity = _machine(chart, state)
    with pytest.raises(TransitionNotAllowed):
        machine.send(event, **kwargs)
    assert entity.state == state


def test_a_reopened_capa_counts_each_failed_check() -> None:
    machine, capa = _machine(CapaChart, "investigating", rounds=0)
    machine.send("approve_plan", root_cause="seal", action_plan="replace")
    for number in (1, 2):
        machine.send("submit", evidence=f"e-{number}")
        machine.send("reopen", gap=f"g-{number}")
    machine.send("submit", evidence="e-3")
    machine.send("confirm_effective", verification="v-3")
    assert capa.state == "closed"
    assert (capa.attributes["rounds"], capa.attributes["last_gap"]) == (2, "g-2")


def test_an_upheld_complaint_may_open_no_capa() -> None:
    machine, complaint = _machine(ComplaintChart, "investigating")
    machine.send("substantiate", root_cause="seal")
    assert complaint.attributes == {"root_cause": "seal", "capa_id": None}
    machine.send("close", resolution="corrected")
    assert complaint.state == "closed"


def test_the_workload_complaint_records_each_decision() -> None:
    machine, case = _machine(WorkloadComplaintChart, "pending", checks=0)
    with pytest.raises(TransitionNotAllowed):
        machine.send("uphold")
    machine.send("arrive")
    machine.send("assign", engineer_request="r-1", engineer_reserved=True)
    machine.send("reject")
    machine.send("uphold")
    machine.send("correct")
    machine.send("raise_capa")
    with pytest.raises(TransitionNotAllowed):
        machine.send("effective")
    machine.send("substantiate", root_cause="seal", capa_id="c-1")
    machine.send("ineffective")
    machine.send("effective")
    with pytest.raises(TransitionNotAllowed):
        machine.send("uphold")
    machine.send("close", resolution="capa_closed")
    assert case.state == "closed"
    assert case.attributes == {
        "checks": 2, "engineer_request": "r-1", "verdict": "uphold", "action": "raise_capa",
        "root_cause": "seal", "capa_id": "c-1", "last_effectiveness": "effective",
        "resolution": "capa_closed"}


def test_the_decision_points_are_weighted_and_always_enabled() -> None:
    assert {name: sorted(point.candidates) for name, point in DECISION_POINTS.items()} == {
        "verdict": ["reject", "uphold"], "action": ["correct", "raise_capa"],
        "effectiveness": ["effective", "ineffective"]}
    assert all(point.always_enabled for point in DECISION_POINTS.values())
    for point in DECISION_POINTS.values():
        assert sum(WEIGHTS[event] for event in point.candidates) == pytest.approx(1.0)
