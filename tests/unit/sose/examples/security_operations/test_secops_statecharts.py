"""Security Operations StateCharts: topology, guards and recorded attributes (#736)."""

from __future__ import annotations

import pytest
from statemachine.exceptions import TransitionNotAllowed

from sose.domain.entity import Entity
from sose.examples.security_operations import vocabulary as v
from sose.examples.security_operations.statecharts import (
    ControlTestChart,
    DetectionChart,
    IncidentChart,
    ThreatChart,
    VulnerabilityChart,
)
from sose.examples.security_operations.workload_chart import (
    DECISION_POINTS,
    SecurityWorkloadThreatChart,
)

EXPIRES = "2027-06-01T09:00:00+00:00"
CHARTS = (
    (ThreatChart, v.THREAT_STATES, {"eradicated"}, v.THREAT_EVENTS),
    (DetectionChart, v.DETECTION_STATES, v.DETECTION_FINAL_STATES, v.DETECTION_EVENTS),
    (IncidentChart, v.INCIDENT_STATES, {"closed"}, v.INCIDENT_EVENTS),
    (VulnerabilityChart, v.VULNERABILITY_STATES, v.VULNERABILITY_FINAL_STATES,
     v.VULNERABILITY_EVENTS),
    (ControlTestChart, v.CONTROL_TEST_STATES, {"passed", "failed"}, v.CONTROL_TEST_EVENTS),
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


def test_a_threat_is_contained_and_eradicated_only_by_an_incident() -> None:
    machine, threat = _machine(ThreatChart, "pending")
    with pytest.raises(TransitionNotAllowed):
        machine.send("contain", incident_id="i-1")
    machine.send("onset")
    with pytest.raises(TransitionNotAllowed):
        machine.send("contain", incident_id=None)
    machine.send("contain", incident_id="i-1")
    with pytest.raises(TransitionNotAllowed):
        machine.send("eradicate")
    machine.send("eradicate", incident_id="i-1")
    assert (threat.state, threat.attributes) == ("eradicated", {"incident_id": "i-1"})


def test_triage_needs_an_analyst_and_a_verdict_with_its_evidence() -> None:
    machine, detection = _machine(DetectionChart, "new")
    with pytest.raises(TransitionNotAllowed):
        machine.send("assign", analyst_request="r-1", analyst_reserved=False)
    with pytest.raises(TransitionNotAllowed):
        machine.send("assign", analyst_request="", analyst_reserved=True)
    with pytest.raises(TransitionNotAllowed):
        machine.send("confirm", incident_id="i-1")
    machine.send("assign", analyst_request="r-1", analyst_reserved=True)
    with pytest.raises(TransitionNotAllowed):
        machine.send("dismiss", reason="looked fine")
    with pytest.raises(TransitionNotAllowed):
        machine.send("confirm", incident_id=None)
    machine.send("confirm", incident_id="i-1")
    assert (detection.state, detection.attributes) == (
        "confirmed", {"analyst_request": "r-1", "incident_id": "i-1"})
    machine, dismissed = _machine(DetectionChart, "triaging")
    machine.send("dismiss", reason="duplicate")
    assert dismissed.attributes == {"dismissal_reason": "duplicate"}
    with pytest.raises(TransitionNotAllowed):
        machine.send("confirm", incident_id="i-2")


def test_an_incident_is_contained_with_a_known_action_in_order() -> None:
    machine, incident = _machine(IncidentChart, "investigating")
    for event in ("eradicate", "close"):
        with pytest.raises(TransitionNotAllowed):
            machine.send(event)
    with pytest.raises(TransitionNotAllowed):
        machine.send("contain", action="reboot")
    machine.send("contain", action="disable_account")
    machine.send("eradicate")
    machine.send("close")
    assert (incident.state, incident.attributes) == ("closed",
                                                     {"containment_action": "disable_account"})


def test_a_vulnerability_needs_a_verified_fix_or_an_approved_exception() -> None:
    machine, item = _machine(VulnerabilityChart, "open")
    with pytest.raises(TransitionNotAllowed):
        machine.send("remediate", scan_id="s-1")
    machine.send("start_remediation")
    with pytest.raises(TransitionNotAllowed):
        machine.send("remediate", scan_id=None)
    machine.send("remediate", scan_id="s-1")
    assert (item.state, item.attributes) == ("remediated", {"verification_scan_id": "s-1"})
    for state in ("open", "remediating"):
        machine, item = _machine(VulnerabilityChart, state)
        for bad in ({"approver": "ciso", "expires_at": "soon"}, {"approver": "ciso"},
                    {"approver": "ciso", "expires_at": "2027-06-01T09:00:00"},
                    {"approver": "", "expires_at": EXPIRES}):
            with pytest.raises(TransitionNotAllowed):
                machine.send("accept_risk", **bad)
        machine.send("accept_risk", approver="ciso", expires_at=EXPIRES)
        assert item.attributes == {"risk_approver": "ciso", "risk_expires_at": EXPIRES}
    with pytest.raises(TransitionNotAllowed):
        machine.send("start_remediation")


def test_a_control_test_passes_with_evidence_or_fails_with_a_finding() -> None:
    machine, test = _machine(ControlTestChart, "scheduled")
    with pytest.raises(TransitionNotAllowed):
        machine.send("pass_test", evidence="")
    with pytest.raises(TransitionNotAllowed):
        machine.send("fail_test")
    machine.send("fail_test", finding="edr missing on 4 hosts")
    assert (test.state, test.attributes) == ("failed", {"finding": "edr missing on 4 hosts"})
    machine, test = _machine(ControlTestChart, "scheduled")
    machine.send("pass_test", evidence="report-1")
    assert test.attributes == {"evidence": "report-1"}
    with pytest.raises(TransitionNotAllowed):
        machine.send("fail_test", finding="x")


def test_the_workload_threat_records_each_decision() -> None:
    machine, case = _machine(SecurityWorkloadThreatChart, "pending", owed_detections=0,
                             last_sweep=0, triaged=0)
    machine.send("arrive")
    machine.send("alert", due_at="a")
    machine.send("found", sweep=3, due_at="b")
    machine.send("missed", sweep=4)
    machine.send("dismiss")
    machine.send("escalate")
    machine.send("contain", incident_id="i-1")
    with pytest.raises(TransitionNotAllowed):
        machine.send("evade")
    machine.send("eradicate", incident_id="i-1")
    assert case.attributes == {
        "owed_detections": 2, "last_sweep": 4, "triaged": 2, "alerting": "alert",
        "detection_due_at": "b", "last_verdict": "escalate", "incident_id": "i-1"}
    machine, case = _machine(SecurityWorkloadThreatChart, "active", owed_detections=0)
    machine.send("evade")
    assert case.attributes == {"owed_detections": 0, "alerting": "evade"}
    assert {name: sorted(point.candidates) for name, point in DECISION_POINTS.items()} == {
        "alerting": ["alert", "evade"], "hunt": ["found", "missed"],
        "triage": ["dismiss", "escalate"]}
    assert all(point.always_enabled for point in DECISION_POINTS.values())
