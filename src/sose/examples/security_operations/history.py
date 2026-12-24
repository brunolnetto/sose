"""As-of facts of a Security Operations run, read back from the store (#736).

Lifecycle timestamps are not stored as attributes: they are the ``occurred_at`` of
the ``entity.state_transition`` events the Engine recorded, or a record's
``created_at`` for the moment it came into being (a detection is observed, an
incident opened, a vulnerability discovered). So every state can be reconstructed
as of any instant ``t`` from records at or before ``t`` only.

A threat's onset is ground truth: the ``onset`` transition of a canonical threat,
or the ``arrive`` transition of a workload threat. It is read only to measure the
time to detect; no defender's record carries it.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sose.core.entity_reads import entity_reads_of

from . import vocabulary as v
from .workload_chart import CASE_TYPE

TRANSITION = "entity.state_transition"
ONSET_TRIGGERS = {v.THREAT: "onset", CASE_TYPE: "arrive"}


@dataclass(frozen=True, slots=True)
class Transition:
    at: datetime
    trigger: str
    from_state: str
    to_state: str


def _at(transitions: Iterable[Transition], trigger: str) -> datetime | None:
    return next((item.at for item in transitions if item.trigger == trigger), None)


@dataclass(frozen=True, slots=True)
class DetectionFacts:
    id: str
    threat_id: str | None
    source: str
    detected_at: datetime
    transitions: tuple[Transition, ...]


@dataclass(frozen=True, slots=True)
class IncidentFacts:
    id: str
    detection_id: str
    threat_id: str | None
    opened_at: datetime
    transitions: tuple[Transition, ...]

    @property
    def contained_at(self) -> datetime | None:
        return _at(self.transitions, "contain")


@dataclass(frozen=True, slots=True)
class VulnerabilityFacts:
    id: str
    severity: str
    discovered_at: datetime
    sla_due_at: datetime
    transitions: tuple[Transition, ...]

    @property
    def remediated_at(self) -> datetime | None:
        return _at(self.transitions, "remediate")

    @property
    def risk_accepted_at(self) -> datetime | None:
        return _at(self.transitions, "accept_risk")

    def state_at(self, at: datetime) -> str | None:
        """The state as of ``at`` (records at or before ``at``); ``None`` before discovery."""
        if self.discovered_at > at:
            return None
        state = "open"
        for transition in self.transitions:
            if transition.at > at:
                break
            state = transition.to_state
        return state


@dataclass(frozen=True, slots=True)
class ControlTestFacts:
    id: str
    control_id: str
    completion: Transition | None


@dataclass(frozen=True, slots=True)
class SecurityFacts:
    onsets: dict[str, datetime]
    detections: tuple[DetectionFacts, ...]
    incidents: tuple[IncidentFacts, ...]
    vulnerabilities: tuple[VulnerabilityFacts, ...]
    control_tests: tuple[ControlTestFacts, ...]

    def detection(self, detection_id: str) -> DetectionFacts:
        return next(item for item in self.detections if item.id == detection_id)


def _transitions(store: Any) -> tuple[dict[str, list[Transition]], dict[str, datetime]]:
    by_entity: dict[str, list[Transition]] = defaultdict(list)
    onsets: dict[str, datetime] = {}
    for event in store.events():
        if event.name != TRANSITION:
            continue
        payload = event.payload
        by_entity[event.entity_id].append(Transition(event.occurred_at, payload["trigger"],
                                                     payload["from_state"], payload["to_state"]))
        if ONSET_TRIGGERS.get(event.entity_type) == payload["trigger"]:
            onsets[event.entity_id] = event.occurred_at
    for items in by_entity.values():
        items.sort(key=lambda item: item.at)
    return by_entity, onsets


def _owned(store: Any, owner: str, entity_type: str) -> list[Any]:
    store = entity_reads_of(store)
    return sorted((entity for entity in store.entities() if entity.entity_type == entity_type
                   and entity.attributes.get("owner_id") == owner), key=lambda e: (e.created_at, e.id))


def read_facts(store: Any, owner: str) -> SecurityFacts:
    """Every fact the metrics of the run owned by ``owner`` read, from the store alone."""
    log, onsets = _transitions(store)
    return SecurityFacts(
        onsets=onsets,
        detections=tuple(DetectionFacts(e.id, e.attributes["threat_id"], e.attributes["source"],
                                        e.created_at, tuple(log[e.id]))
                         for e in _owned(store, owner, v.DETECTION)),
        incidents=tuple(IncidentFacts(e.id, e.attributes["detection_id"], e.attributes["threat_id"],
                                      e.created_at, tuple(log[e.id]))
                        for e in _owned(store, owner, v.INCIDENT)),
        vulnerabilities=tuple(VulnerabilityFacts(
            e.id, e.attributes["severity"], e.created_at,
            datetime.fromisoformat(e.attributes["sla_due_at"]), tuple(log[e.id]))
            for e in _owned(store, owner, v.VULNERABILITY)),
        control_tests=tuple(ControlTestFacts(e.id, e.attributes["control_id"],
                                             log[e.id][0] if log[e.id] else None)
                            for e in _owned(store, owner, v.CONTROL_TEST)),
    )
