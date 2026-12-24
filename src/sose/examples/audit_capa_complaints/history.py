"""As-of facts of an Audit, CAPA and complaints run, read back from the store (#738).

Lifecycle timestamps are not stored as attributes: they are the ``occurred_at`` of
the ``entity.state_transition`` events the Engine recorded, or a record's
``created_at`` for the moment it came into being (a finding is raised, a complaint
received, a CAPA opened). A workload complaint is received at its ``arrive``
transition. So every state can be reconstructed as of any instant ``t`` from
records at or before ``t`` only.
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
COMPLAINT_TYPES = (v.COMPLAINT, CASE_TYPE)


@dataclass(frozen=True, slots=True)
class Transition:
    at: datetime
    trigger: str
    from_state: str
    to_state: str


def _at(transitions: Iterable[Transition], trigger: str) -> datetime | None:
    """When ``trigger`` last happened; ``None`` if it never did."""
    found = [item.at for item in transitions if item.trigger == trigger]
    return found[-1] if found else None


@dataclass(frozen=True, slots=True)
class AuditFacts:
    id: str
    requirements_audited: int | None
    transitions: tuple[Transition, ...]

    @property
    def reported_at(self) -> datetime | None:
        return _at(self.transitions, "report")


@dataclass(frozen=True, slots=True)
class FindingFacts:
    id: str
    audit_id: str
    raised_at: datetime
    transitions: tuple[Transition, ...]

    @property
    def confirmed_at(self) -> datetime | None:
        return _at(self.transitions, "confirm")

    @property
    def withdrawn_at(self) -> datetime | None:
        return _at(self.transitions, "withdraw")


@dataclass(frozen=True, slots=True)
class ComplaintFacts:
    id: str
    received_at: datetime
    transitions: tuple[Transition, ...]

    @property
    def merged_at(self) -> datetime | None:
        return _at(self.transitions, "merge")


@dataclass(frozen=True, slots=True)
class CapaFacts:
    id: str
    basis: str
    opened_at: datetime
    due_at: datetime
    transitions: tuple[Transition, ...]

    @property
    def closed_at(self) -> datetime | None:
        """The effectiveness check that closed it: the last check, never an earlier failed one."""
        return _at(self.transitions, "confirm_effective")

    @property
    def cancelled_at(self) -> datetime | None:
        return _at(self.transitions, "cancel")


@dataclass(frozen=True, slots=True)
class AccFacts:
    audits: tuple[AuditFacts, ...]
    findings: tuple[FindingFacts, ...]
    complaints: tuple[ComplaintFacts, ...]
    capas: tuple[CapaFacts, ...]


def transitions_by_entity(store: Any) -> dict[str, list[Transition]]:
    by_entity: dict[str, list[Transition]] = defaultdict(list)
    for event in store.events():
        if event.name == TRANSITION:
            payload = event.payload
            by_entity[event.entity_id].append(Transition(event.occurred_at, payload["trigger"],
                                                         payload["from_state"], payload["to_state"]))
    for items in by_entity.values():
        items.sort(key=lambda item: item.at)
    return by_entity


def owned(store: Any, owner: str, *entity_types: str) -> list[Any]:
    store = entity_reads_of(store)
    return sorted((entity for entity in store.entities() if entity.entity_type in entity_types
                   and entity.attributes.get("owner_id") == owner),
                  key=lambda e: (e.created_at, e.id))


def _complaints(store: Any, owner: str, log: dict[str, list[Transition]]) -> tuple[ComplaintFacts, ...]:
    facts = []
    for entity in owned(store, owner, *COMPLAINT_TYPES):
        transitions = tuple(log[entity.id])
        received = entity.created_at if entity.entity_type == v.COMPLAINT else _at(transitions, "arrive")
        if received is not None:
            facts.append(ComplaintFacts(entity.id, received, transitions))
    return tuple(facts)


def read_facts(store: Any, owner: str) -> AccFacts:
    """Every fact the metrics of the run owned by ``owner`` read, from the store alone."""
    log = transitions_by_entity(store)
    return AccFacts(
        audits=tuple(AuditFacts(e.id, e.attributes.get("requirements_audited"), tuple(log[e.id]))
                     for e in owned(store, owner, v.AUDIT)),
        findings=tuple(FindingFacts(e.id, e.attributes["audit_id"], e.created_at, tuple(log[e.id]))
                       for e in owned(store, owner, v.FINDING)),
        complaints=_complaints(store, owner, log),
        capas=tuple(CapaFacts(e.id, e.attributes["basis"], e.created_at,
                              datetime.fromisoformat(e.attributes["due_at"]), tuple(log[e.id]))
                    for e in owned(store, owner, v.CAPA)),
    )
