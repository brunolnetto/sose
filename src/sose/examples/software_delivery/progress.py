"""One planning boundary of a delivery flow, shared by both run modes (#735).

A flow is everything one root change causes: its CI runs, its release and
deployments, the incident a failed deployment opens, and that incident's
rollback or hotfix change (with its own runs, release and deployments). Each
boundary first ``finish``-es every flow (ended work releases its resources and
moves its owners on), then ``start``-s every flow (queued work requests
resources and plans its next transition), so that capacity freed in a boundary
can be granted to waiting work in the same boundary. What each outcome is comes
from a ``Script``: canonical mode reads it from the configuration, workload mode
samples it (``workload.py``).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol

from sose.core.entity_reads import entity_reads_of
from sose.domain.entity import Entity

from .delivery import finish_change, start_change
from .deployment import (
    attempts,
    ensure_release,
    finish_release,
    finish_rollback,
    start_deployment,
)
from .identity import (
    CHANGE,
    DEPLOYMENT,
    INCIDENT,
    RELEASE,
    hotfix_change_id,
    incident_id,
    release_id,
    rollback_deployment_id,
)
from .incidents import finish_incident, open_incident, start_incident

TERMINAL_CHANGE = frozenset({"abandoned", "withdrawn", "reverted"})
SETTLED_RELEASE = frozenset({"stable", "patched"})


class Script(Protocol):
    def review(self, change: Entity) -> str: ...

    def build(self, change: Entity, run: Entity) -> str: ...

    def rollout(self, release: Entity, deployment: Entity) -> str: ...

    def bake(self, release: Entity, deployment: Entity) -> str: ...

    def recovery(self, incident: Entity) -> str: ...


@dataclass(frozen=True, slots=True)
class Step:
    """What one boundary of one flow works with."""

    persistence: object
    engine: object
    backend: object
    config: object
    script: Script


@dataclass(frozen=True, slots=True)
class Flow:
    """The stored entities of one flow at this moment (``None`` where not created yet)."""

    root: Entity
    release: Entity | None
    incident: Entity | None
    hotfix: Entity | None
    hotfix_release: Entity | None
    rollback: Entity | None

    def changes(self) -> list[Entity]:
        return [change for change in (self.root, self.hotfix) if change is not None]

    def releases(self) -> list[Entity]:
        return [release for release in (self.release, self.hotfix_release) if release is not None]


def load_flow(persistence, root_id: str) -> Flow:
    persistence = entity_reads_of(persistence)
    root = persistence.entity(CHANGE, root_id)
    release = persistence.entity(RELEASE, release_id(root_id))
    tried = [] if release is None else attempts(persistence, release)
    incident = persistence.entity(INCIDENT, incident_id(tried[-1].id)) if tried else None
    if incident is None:
        return Flow(root, release, None, None, None, None)
    hotfix = persistence.entity(CHANGE, hotfix_change_id(incident.id))
    hotfix_release = None if hotfix is None else persistence.entity(RELEASE, release_id(hotfix.id))
    rollback = persistence.entity(DEPLOYMENT, rollback_deployment_id(incident.id))
    return Flow(root, release, incident, hotfix, hotfix_release, rollback)


def flow_done(flow: Flow) -> bool:
    """Nothing more can happen in the flow, and it holds no resource."""
    settled = flow.root.state in TERMINAL_CHANGE or (
        flow.release is not None and flow.release.state in SETTLED_RELEASE)
    return settled and (flow.incident is None or flow.incident.state == "restored")


def finish_flow(step: Step, root_id: str) -> None:
    for change in load_flow(step.persistence, root_id).changes():
        change = finish_change(step, change)
        if change.state == "merged":
            ensure_release(step, change)
    flow = load_flow(step.persistence, root_id)
    for release in flow.releases():
        release = finish_release(step, release)
        if release.state == "faulty" and release.attributes["incident_id"] is None:
            open_incident(step, attempts(step.persistence, release)[-1])
    flow = load_flow(step.persistence, root_id)
    if flow.rollback is not None:
        finish_rollback(step, flow.rollback, flow.releases())
    if flow.incident is not None:
        finish_incident(step, flow.incident)


def start_flow(step: Step, root_id: str) -> None:
    flow = load_flow(step.persistence, root_id)
    if flow.incident is not None:
        start_incident(step, flow.incident)
        flow = load_flow(step.persistence, root_id)
    for change in flow.changes():
        start_change(step, change)
    for release in flow.releases():
        current = attempts(step.persistence, release)[-1]
        start_deployment(step, current)
    if flow.rollback is not None:
        start_deployment(step, flow.rollback)


def advance(flows: Iterable[tuple[str, Step]]) -> list[str]:
    """Finish, then start, every ``(root id, step)`` flow; return the roots now done."""
    flows = list(flows)
    for root_id, step in flows:
        finish_flow(step, root_id)
    for root_id, step in flows:
        start_flow(step, root_id)
    return [root_id for root_id, step in flows if flow_done(load_flow(step.persistence, root_id))]
