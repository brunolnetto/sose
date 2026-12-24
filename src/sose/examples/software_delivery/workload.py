"""Workload mode of the Software delivery domain (#735, ADR-0012): a population of changes.

Each workload case is one change request, of its own entity type and chart, so
the canonical charts and the canonical bytes stay unchanged. A case arrives
(``pending -> active``) at its configured arrival time; at the next planning
boundary its root change is drafted and submitted, and from then on it goes
through the same shared process as a canonical change (``progress.py``). Each
outcome the canonical configuration scripts is a sampled decision here:

- ``review`` at each review round: ``approve_change``, ``request_changes`` or
  ``abandon_change``;
- ``build`` for each CI run: ``pass_build`` or ``fail_build``;
- ``rollout`` for each rollout attempt: ``complete_rollout`` or ``abort_rollout``;
- ``bake`` for each deployment that goes live: ``pass_bake`` or ``fail_bake``;
- ``recovery`` once an incident is engaged: ``roll_back`` or ``hotfix``.

A hotfix change takes the ``build``, ``rollout`` and ``bake`` decisions too. Each
decision's visit is its ordinal in the case (the review round, the CI run, the
rollout attempt, 0 for the change's bake and 1 for its hotfix's), so a retried
tick replays it and its command is consumed at most once. Every decision is
latent: no metric reads it. The weights are assumed model parameters
(EvidenceClass ``assumed``). The case completes once its flow is done.
"""

from __future__ import annotations

from statemachine import State, StateChart

from sose.api import Entity, EntityType, probabilistic_transitions
from sose.core.entity_reads import entity_reads_of
from sose.workload.decisions import DecisionPoint, decide
from sose.workload.driver import CURSOR_TYPE, cursor_id
from sose.workload.driver import case_id as workload_case_id
from sose.workload.support import WorkloadSupport

from .delivery import open_change
from .deployment import attempts
from .foundation import seed_resources
from .identity import CHANGE, FEATURE, HOTFIX, RELEASE, change_id, release_id
from .progress import Step, advance

CASE_TYPE = "software_delivery_workload_change"

WEIGHTS = {
    "approve_change": 0.7, "request_changes": 0.25, "abandon_change": 0.05,
    "pass_build": 0.85, "fail_build": 0.15,
    "complete_rollout": 0.95, "abort_rollout": 0.05,
    "pass_bake": 0.85, "fail_bake": 0.15,
    "roll_back": 0.6, "hotfix": 0.4,
}


@probabilistic_transitions(WEIGHTS, excluded_events={"arrive", "complete"})
class SoftwareDeliveryWorkloadChangeChart(StateChart):
    pending = State(initial=True)
    active = State()
    completed = State(final=True)

    arrive = pending.to(active)
    complete = active.to(completed)
    approve_change = active.to.itself()
    request_changes = active.to.itself()
    abandon_change = active.to.itself()
    pass_build = active.to.itself()
    fail_build = active.to.itself()
    complete_rollout = active.to.itself()
    abort_rollout = active.to.itself()
    pass_bake = active.to.itself()
    fail_bake = active.to.itself()
    roll_back = active.to.itself()
    hotfix = active.to.itself()


def _point(name: str, *events: str) -> DecisionPoint:
    return DecisionPoint(name, frozenset(events), always_enabled=True)


REVIEW = _point("review", "approve_change", "request_changes", "abandon_change")
BUILD = _point("build", "pass_build", "fail_build")
ROLLOUT = _point("rollout", "complete_rollout", "abort_rollout")
BAKE = _point("bake", "pass_bake", "fail_bake")
RECOVERY = _point("recovery", "roll_back", "hotfix")
POINTS = (REVIEW, BUILD, ROLLOUT, BAKE, RECOVERY)
# Sampled event -> the outcome the shared process understands.
OUTCOMES = {
    "approve_change": "approve", "request_changes": "request_changes", "abandon_change": "abandon",
    "pass_build": "pass", "fail_build": "fail", "complete_rollout": "complete",
    "abort_rollout": "abort", "pass_bake": "pass", "fail_bake": "fail",
    "roll_back": "rollback", "hotfix": "hotfix",
}


def create_case(context, *, key, index, arrived_at, attributes) -> Entity:
    return context.entities.create(Entity, key=key, entity_type=CASE_TYPE, state="pending",
                                   attributes=dict(attributes))


def seed(persistence, config, *, owner_id: str) -> None:
    seed_resources(persistence, config)


class SampledPath:
    """One workload change's path: every outcome is a seeded decision of its case."""

    def __init__(self, engine, case, run) -> None:
        self.engine, self.case, self.run = engine, case, run

    def _decide(self, point: DecisionPoint, visit: int) -> str:
        case = self.engine.persistence.entity(CASE_TYPE, self.case.id)
        chosen = decide(self.engine, case, point=point, spec=self.run.spec, domain=self.run.domain,
                        visit=visit)
        command = self.engine.context.commands.create(
            chosen.event, target=case, correlation_id=case.id,
            key=("sose.workload.decision", case.id, point.name, visit))
        self.engine.dispatch(command, once=True)
        return OUTCOMES[chosen.event]

    def _root(self) -> Entity:
        return self.engine.persistence.entity(CHANGE, change_id(self.case.id))

    def review(self, change) -> str:
        return self._decide(REVIEW, int(change.attributes["round"]))

    def build(self, change, run) -> str:
        base = int(self._root().attributes["builds"]) if change.attributes["kind"] == HOTFIX else 0
        return self._decide(BUILD, base + int(run.attributes["ordinal"]))

    def rollout(self, release, deployment) -> str:
        base = 0
        if release.attributes["kind"] == HOTFIX:
            root_release = self.engine.persistence.entity(RELEASE, release_id(self._root().id))
            base = len(attempts(self.engine.persistence, root_release))
        return self._decide(ROLLOUT, base + int(deployment.attributes["attempt"]))

    def bake(self, release, deployment) -> str:
        return self._decide(BAKE, int(release.attributes["kind"] == HOTFIX))

    def recovery(self, incident) -> str:
        return self._decide(RECOVERY, 0)


def _active_cases(persistence, engine, run):
    persistence = entity_reads_of(persistence)
    cursor = persistence.entity(CURSOR_TYPE, cursor_id(engine.owner_id))
    created = 0 if cursor is None else int(cursor.attributes["next_index"])
    for index in range(created):
        case = persistence.entity(CASE_TYPE, workload_case_id(engine.owner_id, run.domain, run.spec,
                                                              run.support, index))
        if case is not None and case.state == "active":
            yield case


def reconcile_cases(persistence, engine, backend, config, case_ids, run) -> None:
    """Draft every newly arrived change, advance every active flow, complete done ones."""
    flows, cases = [], {}
    for case in _active_cases(persistence, engine, run):
        step = Step(persistence, engine, backend, config, SampledPath(engine, case, run))
        root = open_change(step, key=(case.id,), flow_id=None, kind=FEATURE,
                           submit_at=engine.context.clock.now)
        flows.append((root.id, step))
        cases[root.id] = case
    for root_id in advance(flows):
        case = cases[root_id]
        engine.dispatch(engine.context.commands.create(
            "complete", target=case, correlation_id=case.id,
            key=("software-delivery-workload", case.id, "complete")), once=True)


workload_support = WorkloadSupport(
    case_entity_type=EntityType(CASE_TYPE, SoftwareDeliveryWorkloadChangeChart),
    arrival_command="arrive",
    create_case=create_case,
    reconcile_cases=reconcile_cases,
    attributes={},
    seed=seed,
    decision_points={point.name: point for point in POINTS},
)
