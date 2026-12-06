"""The complaint chart and decision points of workload mode (#738, ADR-0012).

A workload case is one customer *complaint*, received at its arrival. Its chart is
the canonical complaint topology (``arrive`` leads from ``pending`` to
``received``) plus self-loops that record the sampled decisions taken about it.
Audits are not workload cases; CAPAs keep the canonical ``acc_capa`` chart, so
canonical jobs keep their registry and their bytes.

Three decisions are sampled (#698). Their weights are assumed model parameters,
not empirical frequencies; ``[domain.workload.decisions]`` may override them per
point:

- ``verdict``, when the investigation ends: the complaint is upheld
  (``uphold``) or rejected (``reject``);
- ``action``, for an upheld complaint: a CAPA is raised (``raise_capa``) or the
  case is only corrected (``correct``);
- ``effectiveness``, at each effectiveness check of the complaint's CAPA: the
  action worked (``effective``) or not (``ineffective``, back to implementation).

Each action records what the reconciler needs to resume after a crash; no metric
reads these attributes.
"""

from __future__ import annotations

from statemachine import State, StateChart

from sose.api import probabilistic_transitions
from sose.workload.decisions import DecisionPoint

from .statecharts import ComplaintFlow

CASE_TYPE = "acc_workload_complaint"
WEIGHTS = {"uphold": 0.6, "reject": 0.4, "raise_capa": 0.5, "correct": 0.5,
           "effective": 0.7, "ineffective": 0.3}


@probabilistic_transitions(WEIGHTS, excluded_events={
    "arrive", "merge", "assign", "substantiate", "dismiss", "close"})
class WorkloadComplaintChart(ComplaintFlow, StateChart):
    """Lifecycle of one ``acc_workload_complaint``."""

    allow_event_without_transition = False

    pending = State(initial=True)
    received = State()
    merged = State(final=True)
    investigating = State()
    substantiated = State()
    unsubstantiated = State()
    closed = State(final=True)

    arrive = pending.to(received)
    merge = received.to(merged, cond="has_duplicate", on="record_duplicate")
    assign = received.to(investigating, cond="holds_engineer", on="record_engineer")
    substantiate = investigating.to(substantiated, cond="has_root_cause", on="record_root_cause")
    dismiss = investigating.to(unsubstantiated, cond="has_dismissal_reason", on="record_dismissal")
    close = (
        unsubstantiated.to(closed, cond="responded", on="record_resolution")
        | substantiated.to(closed, cond="resolved", on="record_resolution")
    )
    uphold = investigating.to.itself(on="record_uphold")
    reject = investigating.to.itself(on="record_reject")
    raise_capa = investigating.to.itself(on="record_capa_action")
    correct = investigating.to.itself(on="record_correction")
    effective = substantiated.to.itself(on="record_effective")
    ineffective = substantiated.to.itself(on="record_ineffective")

    def record_uphold(self, **_kwargs: object) -> None:
        self.model.attributes["verdict"] = "uphold"

    def record_reject(self, **_kwargs: object) -> None:
        self.model.attributes["verdict"] = "reject"

    def record_capa_action(self, **_kwargs: object) -> None:
        self.model.attributes["action"] = "raise_capa"

    def record_correction(self, **_kwargs: object) -> None:
        self.model.attributes["action"] = "correct"

    def _record_check(self, outcome: str) -> None:
        attributes = self.model.attributes
        attributes["checks"] = attributes["checks"] + 1
        attributes["last_effectiveness"] = outcome

    def record_effective(self, **_kwargs: object) -> None:
        self._record_check("effective")

    def record_ineffective(self, **_kwargs: object) -> None:
        self._record_check("ineffective")


# Every candidate of each point is a self-loop without a guard, so it is enabled
# whenever the point is reached and the weights alone fix each share (#699).
VERDICT = DecisionPoint("verdict", frozenset({"uphold", "reject"}), always_enabled=True)
ACTION = DecisionPoint("action", frozenset({"raise_capa", "correct"}), always_enabled=True)
EFFECTIVENESS = DecisionPoint("effectiveness", frozenset({"effective", "ineffective"}),
                              always_enabled=True)
DECISION_POINTS = {point.name: point for point in (VERDICT, ACTION, EFFECTIVENESS)}
