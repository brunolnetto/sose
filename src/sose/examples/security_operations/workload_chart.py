"""The threat chart and decision points of Security Operations workload mode (#736, ADR-0012).

A workload case is one *threat*: ground-truth adversary activity whose arrival is
its true onset. The chart is the canonical ``ThreatChart`` (``arrive`` plays the
role of ``onset``) plus self-loops on ``active`` that record the three sampled
decisions taken about it. Detections and incidents keep the canonical
``secops_detection`` and ``secops_incident`` charts, so canonical jobs keep their
registry and their bytes.

Three decisions are sampled (#698). Their weights are assumed model parameters,
not empirical frequencies; ``[domain.workload.decisions]`` may override them per
point:

- ``alerting``, at the first planning boundary after the onset: an alert fires
  ``delays.alert`` after the onset (``alert``) or the activity evades alerting
  (``evade``);
- ``hunt``, at each hunt sweep while nothing is owed or open about the threat:
  the sweep finds it (``found``) or not (``missed``);
- ``triage``, when an analyst finishes triaging a detection of the threat:
  ``escalate`` (the detection is confirmed and an incident opened) or ``dismiss``
  (the analyst wrongly dismisses it; the threat stays active and unobserved).

Each action records what the reconciler needs to resume after a crash; no metric
reads these attributes.
"""

from __future__ import annotations

from statemachine import State, StateChart

from sose.api import probabilistic_transitions
from sose.workload.decisions import DecisionPoint

from .statecharts import ThreatResponse

CASE_TYPE = "secops_workload_threat"
WEIGHTS = {"alert": 0.6, "evade": 0.4, "found": 0.5, "missed": 0.5, "escalate": 0.85,
           "dismiss": 0.15}


@probabilistic_transitions(WEIGHTS, excluded_events={"arrive", "contain", "eradicate"})
class SecurityWorkloadThreatChart(ThreatResponse, StateChart):
    """Lifecycle of one ``secops_workload_threat``."""

    allow_event_without_transition = False

    pending = State(initial=True)
    active = State()
    contained = State()
    eradicated = State(final=True)

    arrive = pending.to(active)
    alert = active.to.itself(on="record_alert")
    evade = active.to.itself(on="record_evasion")
    found = active.to.itself(on="record_found")
    missed = active.to.itself(on="record_sweep")
    escalate = active.to.itself(on="record_escalation")
    dismiss = active.to.itself(on="record_dismissal")
    contain = active.to(contained, cond="caused_by_incident", on="record_containment")
    eradicate = contained.to(eradicated, cond="caused_by_incident")

    def _owe(self, due_at: str) -> None:
        attributes = self.model.attributes
        attributes["owed_detections"] = attributes["owed_detections"] + 1
        attributes["detection_due_at"] = due_at

    def record_alert(self, due_at: str, **_kwargs: object) -> None:
        self.model.attributes["alerting"] = "alert"
        self._owe(due_at)

    def record_evasion(self, **_kwargs: object) -> None:
        self.model.attributes["alerting"] = "evade"

    def record_found(self, sweep: int, due_at: str, **_kwargs: object) -> None:
        self.model.attributes["last_sweep"] = sweep
        self._owe(due_at)

    def record_sweep(self, sweep: int, **_kwargs: object) -> None:
        self.model.attributes["last_sweep"] = sweep

    def _verdict(self, verdict: str) -> None:
        attributes = self.model.attributes
        attributes["triaged"] = attributes["triaged"] + 1
        attributes["last_verdict"] = verdict

    def record_escalation(self, **_kwargs: object) -> None:
        self._verdict("escalate")

    def record_dismissal(self, **_kwargs: object) -> None:
        self._verdict("dismiss")


# Every candidate of each point is a self-loop without a guard, so it is enabled
# whenever the point is reached and the weights alone fix each share (#699).
ALERTING = DecisionPoint("alerting", frozenset({"alert", "evade"}), always_enabled=True)
HUNT = DecisionPoint("hunt", frozenset({"found", "missed"}), always_enabled=True)
TRIAGE = DecisionPoint("triage", frozenset({"escalate", "dismiss"}), always_enabled=True)
DECISION_POINTS = {point.name: point for point in (ALERTING, HUNT, TRIAGE)}
