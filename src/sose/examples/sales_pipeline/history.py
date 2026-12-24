"""As-of facts of a Sales Pipeline, read back from the store (#732).

Lifecycle timestamps are not stored as attributes: they are the ``occurred_at`` of
the ``entity.state_transition`` events the Engine recorded. Amount and expected
close date are read from the opportunity's append-only ``revisions``. So the state,
stage, amount and expected close date of an opportunity can be reconstructed as of
any instant ``t`` from records at or before ``t`` only; a snapshot never reads a
later fact (no leakage of the final outcome into an earlier view). The pipeline
forecast of #757 builds on ``open_pipeline``; it is not computed here.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sose.core.entity_reads import entity_reads_of

from . import vocabulary as v

TRANSITION = "entity.state_transition"


@dataclass(frozen=True, slots=True)
class Transition:
    at: datetime
    trigger: str
    from_state: str
    to_state: str


def _state_at(initial: str, created_at: datetime, transitions: Iterable[Transition],
              at: datetime) -> str | None:
    if created_at > at:
        return None
    state = initial
    for transition in transitions:
        if transition.at > at:
            break
        state = transition.to_state
    return state


def _first(transitions: Iterable[Transition], states: frozenset[str]) -> Transition | None:
    return next((item for item in transitions if item.to_state in states), None)


@dataclass(frozen=True, slots=True)
class LeadFacts:
    id: str
    created_at: datetime
    transitions: tuple[Transition, ...]

    @property
    def decision(self) -> Transition | None:
        """The ``convert`` or ``disqualify`` transition, if the lead was decided."""
        return _first(self.transitions, v.LEAD_FINAL_STATES)


@dataclass(frozen=True, slots=True)
class OpportunityFacts:
    id: str
    kind: str
    rep_id: str
    lead_id: str | None
    currency: str
    created_at: datetime
    transitions: tuple[Transition, ...]
    revisions: tuple[tuple[datetime, int, datetime], ...]

    @property
    def close(self) -> Transition | None:
        """The ``win`` or ``lose`` transition, if the opportunity is closed."""
        return _first(self.transitions, v.OPPORTUNITY_FINAL_STATES)

    def state_at(self, at: datetime) -> str | None:
        """The stage or outcome as of ``at``; ``None`` before the opportunity exists."""
        return _state_at("qualification", self.created_at, self.transitions, at)

    def revision_at(self, at: datetime) -> tuple[datetime, int, datetime] | None:
        """The last ``(revised_at, amount_minor, expected_close_at)`` at or before ``at``."""
        known = [revision for revision in self.revisions if revision[0] <= at]
        return known[-1] if known else None


@dataclass(frozen=True, slots=True)
class ContractFacts:
    id: str
    opportunity_id: str
    currency: str
    list_amount_minor: int
    contract_amount_minor: int
    transitions: tuple[Transition, ...]

    @property
    def signed_at(self) -> datetime | None:
        signed = _first(self.transitions, frozenset({"signed"}))
        return None if signed is None else signed.at


@dataclass(frozen=True, slots=True)
class QuotaFacts:
    rep_id: str
    period_start: datetime
    period_end: datetime
    amount_minor: int
    currency: str


@dataclass(frozen=True, slots=True)
class PipelineFacts:
    pipeline_id: str
    reps: tuple[str, ...]
    leads: tuple[LeadFacts, ...]
    opportunities: tuple[OpportunityFacts, ...]
    contracts: tuple[ContractFacts, ...]
    quotas: tuple[QuotaFacts, ...]

    def opportunity(self, opportunity_id: str) -> OpportunityFacts:
        return next(item for item in self.opportunities if item.id == opportunity_id)

    def lead(self, lead_id: str) -> LeadFacts:
        return next(item for item in self.leads if item.id == lead_id)


@dataclass(frozen=True, slots=True)
class OpenOpportunity:
    """One opportunity open at a snapshot instant, with its values as known then."""

    id: str
    kind: str
    rep_id: str
    stage: str
    amount_minor: int
    currency: str
    expected_close_at: datetime


def read_transitions(persistence: Any, ids: set[str]) -> dict[str, list[Transition]]:
    found: dict[str, list[Transition]] = {identifier: [] for identifier in ids}
    for event in persistence.events():
        if event.name == TRANSITION and event.entity_id in found:
            payload = event.payload
            found[event.entity_id].append(Transition(
                event.occurred_at, payload["trigger"], payload["from_state"], payload["to_state"]))
    return found


def _instant(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _pipeline_entities(persistence: Any, pipeline_id: str) -> dict[str, list[Any]]:
    persistence = entity_reads_of(persistence)
    by_type: dict[str, list[Any]] = {name: [] for name in v.ENTITY_TYPES}
    for entity in persistence.entities():
        if entity.entity_type in by_type and entity.attributes.get("pipeline_id") == pipeline_id:
            by_type[entity.entity_type].append(entity)
    return {name: sorted(items, key=lambda entity: entity.id) for name, items in by_type.items()}


def read_facts(persistence: Any, pipeline_id: str) -> PipelineFacts:
    """All facts of one pipeline, ordered by entity id; transitions in log order."""
    by_type = _pipeline_entities(persistence, pipeline_id)
    log = read_transitions(persistence, {entity.id for items in by_type.values() for entity in items})
    return PipelineFacts(
        pipeline_id=pipeline_id,
        reps=tuple(entity.id for entity in by_type[v.REP]),
        leads=tuple(LeadFacts(e.id, e.created_at, tuple(log[e.id])) for e in by_type[v.LEAD]),
        opportunities=tuple(_opportunity(e, log[e.id]) for e in by_type[v.OPPORTUNITY]),
        contracts=tuple(_contract(e, log[e.id]) for e in by_type[v.CONTRACT]),
        quotas=tuple(_quota(e) for e in by_type[v.QUOTA]),
    )


def _contract(entity: Any, transitions: list[Transition]) -> ContractFacts:
    attributes = entity.attributes
    return ContractFacts(
        entity.id, attributes["opportunity_id"], attributes["currency"],
        attributes["list_amount_minor"], attributes["contract_amount_minor"], tuple(transitions))


def _quota(entity: Any) -> QuotaFacts:
    attributes = entity.attributes
    return QuotaFacts(attributes["rep_id"], _instant(attributes["period_start"]),
                      _instant(attributes["period_end"]), attributes["amount_minor"],
                      attributes["currency"])


def _opportunity(entity: Any, transitions: list[Transition]) -> OpportunityFacts:
    attributes = entity.attributes
    return OpportunityFacts(
        id=entity.id, kind=attributes["kind"], rep_id=attributes["rep_id"],
        lead_id=attributes["lead_id"], currency=attributes["currency"],
        created_at=entity.created_at, transitions=tuple(transitions),
        revisions=tuple((_instant(at), amount, _instant(close))
                        for at, amount, close in attributes["revisions"]),
    )


def open_pipeline(facts: PipelineFacts, at: datetime) -> tuple[OpenOpportunity, ...]:
    """The opportunities open at instant ``at``, from records at or before ``at`` only.

    An opportunity created at ``at`` is open; one closed at ``at`` is not.
    """
    snapshot = []
    for opportunity in facts.opportunities:
        stage = opportunity.state_at(at)
        revision = opportunity.revision_at(at)
        if stage in v.OPEN_STAGES and revision is not None:
            snapshot.append(OpenOpportunity(
                opportunity.id, opportunity.kind, opportunity.rep_id, stage, revision[1],
                opportunity.currency, revision[2]))
    return tuple(snapshot)
