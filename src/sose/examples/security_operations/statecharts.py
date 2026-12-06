"""Threat, detection, incident, vulnerability and control-test lifecycles (#736).

The charts are the legal topology of the process; their states, events, guards and
invariants are documented in ``docs/examples/security-operations/specification.md``,
section 5. They are deterministic: the canonical configuration or a workload
decision chooses each path, and the reconciler dispatches the event it takes.

Guards read event keywords, never other aggregates: the caller passes what it
observed (the analyst reservation it holds, the incident it opened, the rescan
that verified a fix), and the Engine hands the same keywords to the guard and to
the executed action. An event the state or a guard does not allow is an error.

The threat is ground truth. Its ``onset`` is the true start of the activity; the
detection, a separate record, is what defenders observe later. No guard of a
defender's record reads the threat.
"""

from __future__ import annotations

from datetime import datetime

from statemachine import State, StateChart

from .vocabulary import CONTAINMENT_ACTIONS, DISMISSAL_REASONS


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value)


def _instant(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        return datetime.fromisoformat(value).tzinfo is not None
    except ValueError:
        return False


class ThreatResponse:
    """Guards shared by the canonical threat chart and the workload threat chart."""

    def caused_by_incident(self, incident_id: object = None, **_kwargs: object) -> bool:
        return _text(incident_id)

    def record_containment(self, incident_id: str, **_kwargs: object) -> None:
        self.model.attributes["incident_id"] = incident_id


class ThreatChart(ThreatResponse, StateChart):
    """Ground truth of one adversary activity: pending until its onset, then active."""

    allow_event_without_transition = False

    pending = State(initial=True)
    active = State()
    contained = State()
    eradicated = State(final=True)

    onset = pending.to(active)
    contain = active.to(contained, cond="caused_by_incident", on="record_containment")
    eradicate = contained.to(eradicated, cond="caused_by_incident")


class DetectionChart(StateChart):
    """An observation (alert or hunt finding) triaged by one analyst.

    ``assign`` needs the analyst reservation the detection holds; ``confirm`` needs
    the incident it opened; ``dismiss`` needs a dismissal reason.
    """

    allow_event_without_transition = False

    new = State(initial=True)
    triaging = State()
    confirmed = State(final=True)
    dismissed = State(final=True)

    assign = new.to(triaging, cond="holds_analyst", on="record_analyst")
    confirm = triaging.to(confirmed, cond="has_incident", on="record_incident")
    dismiss = triaging.to(dismissed, cond="has_dismissal_reason", on="record_dismissal")

    def holds_analyst(self, analyst_request: object = None, analyst_reserved: bool = False,
                      **_kwargs: object) -> bool:
        return analyst_reserved is True and _text(analyst_request)

    def record_analyst(self, analyst_request: str, **_kwargs: object) -> None:
        self.model.attributes["analyst_request"] = analyst_request

    def has_incident(self, incident_id: object = None, **_kwargs: object) -> bool:
        return _text(incident_id)

    def record_incident(self, incident_id: str, **_kwargs: object) -> None:
        self.model.attributes["incident_id"] = incident_id

    def has_dismissal_reason(self, reason: object = None, **_kwargs: object) -> bool:
        return reason in DISMISSAL_REASONS

    def record_dismissal(self, reason: str, **_kwargs: object) -> None:
        self.model.attributes["dismissal_reason"] = reason


class IncidentChart(StateChart):
    """A confirmed incident: investigated, contained, eradicated, then closed after review."""

    allow_event_without_transition = False

    investigating = State(initial=True)
    contained = State()
    eradicated = State()
    closed = State(final=True)

    contain = investigating.to(contained, cond="has_containment_action", on="record_action")
    eradicate = contained.to(eradicated)
    close = eradicated.to(closed)

    def has_containment_action(self, action: object = None, **_kwargs: object) -> bool:
        return action in CONTAINMENT_ACTIONS

    def record_action(self, action: str, **_kwargs: object) -> None:
        self.model.attributes["containment_action"] = action


class VulnerabilityChart(StateChart):
    """A discovered weakness: remediated once a rescan verifies the fix, or accepted as a risk."""

    allow_event_without_transition = False

    open = State(initial=True)
    remediating = State()
    remediated = State(final=True)
    risk_accepted = State(final=True)

    start_remediation = open.to(remediating)
    remediate = remediating.to(remediated, cond="fix_verified", on="record_verification")
    accept_risk = (
        open.to(risk_accepted, cond="has_exception", on="record_exception")
        | remediating.to(risk_accepted, cond="has_exception", on="record_exception")
    )

    def fix_verified(self, scan_id: object = None, **_kwargs: object) -> bool:
        return _text(scan_id)

    def record_verification(self, scan_id: str, **_kwargs: object) -> None:
        self.model.attributes["verification_scan_id"] = scan_id

    def has_exception(self, approver: object = None, expires_at: object = None,
                      **_kwargs: object) -> bool:
        return _text(approver) and _instant(expires_at)

    def record_exception(self, approver: str, expires_at: str, **_kwargs: object) -> None:
        self.model.attributes["risk_approver"] = approver
        self.model.attributes["risk_expires_at"] = expires_at


class ControlTestChart(StateChart):
    """One scheduled test of a control: passed with evidence, or failed with a finding."""

    allow_event_without_transition = False

    scheduled = State(initial=True)
    passed = State(final=True)
    failed = State(final=True)

    pass_test = scheduled.to(passed, cond="has_evidence", on="record_evidence")
    fail_test = scheduled.to(failed, cond="has_finding", on="record_finding")

    def has_evidence(self, evidence: object = None, **_kwargs: object) -> bool:
        return _text(evidence)

    def record_evidence(self, evidence: str, **_kwargs: object) -> None:
        self.model.attributes["evidence"] = evidence

    def has_finding(self, finding: object = None, **_kwargs: object) -> bool:
        return _text(finding)

    def record_finding(self, finding: str, **_kwargs: object) -> None:
        self.model.attributes["finding"] = finding
