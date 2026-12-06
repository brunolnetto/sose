"""The deal chart and decision points of Sales Pipeline workload mode (#732, ADR-0012).

A workload case is one *deal*: a prospect that arrives as a lead and, if it is
qualified, becomes an opportunity of the same case. The chart is the canonical
``LeadChart`` up to qualification followed by the canonical ``OpportunityChart``
stages, with a ``pending`` pre-arrival state left by ``arrive``; ``convert`` joins
them. Contracts keep the canonical ``ContractChart`` (``sales_contract`` records),
and ``win`` keeps its guard: the contract must be signed.

Narrowed against the canonical charts, because workload mode never takes them:
``disqualify`` only from ``working`` (where the qualification decision is taken),
and neither ``revise`` nor ``revise_proposal``. The canonical charts themselves
are unchanged, so canonical jobs keep their registry and their bytes.

Four decisions are sampled (#698). Their weights are assumed model parameters,
not empirical frequencies; ``[domain.workload.decisions]`` may override them per
point. ``lose`` is a candidate at three points; it has one declared weight, and
each point normalizes it against its own advance event.
"""

from __future__ import annotations

from datetime import datetime

from statemachine import State, StateChart

from sose.api import probabilistic_transitions
from sose.workload.decisions import DecisionPoint

from .vocabulary import DISQUALIFICATION_REASONS, LOSS_REASONS

CASE_TYPE = "sales_workload_deal"
# Deal states with an open opportunity: the deal holds one unit of its rep's capacity.
OPEN_STAGES = ("qualification", "proposal", "negotiation")
TERMINAL_STATES = frozenset({"disqualified", "closed_won", "closed_lost"})


@probabilistic_transitions(
    {"qualify": 0.6, "disqualify": 0.4, "propose": 3.0, "negotiate": 2.0, "win": 1.0,
     "lose": 1.0},
    excluded_events={"arrive", "work", "convert"},
)
class SalesWorkloadDealChart(StateChart):
    """Lifecycle of one ``sales_workload_deal``: lead steps, then opportunity stages."""

    allow_event_without_transition = False

    pending = State(initial=True)
    new = State()
    working = State()
    qualified = State()
    disqualified = State(final=True)
    qualification = State()
    proposal = State()
    negotiation = State()
    closed_won = State(final=True)
    closed_lost = State(final=True)

    arrive = pending.to(new)
    work = new.to(working, cond="has_rep", on="record_rep")
    qualify = working.to(qualified)
    disqualify = working.to(disqualified, cond="has_disqualification",
                            on="record_disqualification")
    convert = qualified.to(qualification, cond="has_opportunity", on="record_opportunity")
    propose = qualification.to(proposal)
    negotiate = proposal.to(negotiation)
    win = negotiation.to(closed_won, cond="contract_is_signed", on="record_win")
    lose = (
        qualification.to(closed_lost, cond="has_loss_reason", on="record_loss")
        | proposal.to(closed_lost, cond="has_loss_reason", on="record_loss")
        | negotiation.to(closed_lost, cond="has_loss_reason", on="record_loss")
    )

    def has_rep(self, rep: object = None, **_kwargs: object) -> bool:
        return isinstance(rep, str) and bool(rep)

    def record_rep(self, rep: str, **_kwargs: object) -> None:
        self.model.attributes["rep"] = rep

    def has_disqualification(self, reason: object = None, **_kwargs: object) -> bool:
        return reason in DISQUALIFICATION_REASONS

    def record_disqualification(self, reason: str, **_kwargs: object) -> None:
        self.model.attributes["disqualification_reason"] = reason

    def has_opportunity(self, expected_close_at: object = None, **_kwargs: object) -> bool:
        if not isinstance(expected_close_at, str):
            return False
        try:
            datetime.fromisoformat(expected_close_at)
        except ValueError:
            return False
        return True

    def record_opportunity(self, expected_close_at: str, **_kwargs: object) -> None:
        self.model.attributes["expected_close_at"] = expected_close_at

    def contract_is_signed(self, contract_id: object = None, contract_signed: bool = False,
                           **_kwargs: object) -> bool:
        return contract_signed is True and isinstance(contract_id, str) and bool(contract_id)

    def record_win(self, contract_id: str, **_kwargs: object) -> None:
        self.model.attributes["contract_id"] = contract_id

    def has_loss_reason(self, reason: object = None, **_kwargs: object) -> bool:
        return reason in LOSS_REASONS

    def record_loss(self, reason: str, **_kwargs: object) -> None:
        self.model.attributes["loss_reason"] = reason


# Every point is reached with keywords that enable each candidate: the reconciler
# passes the deal's reason, and ``close`` is chosen with the signature it decides
# (see ``workload.py``), so the weights alone fix each share (#699).
QUALIFICATION = DecisionPoint("qualification", frozenset({"qualify", "disqualify"}),
                              always_enabled=True)
PROPOSAL = DecisionPoint("proposal", frozenset({"propose", "lose"}), always_enabled=True)
NEGOTIATION = DecisionPoint("negotiation", frozenset({"negotiate", "lose"}), always_enabled=True)
CLOSE = DecisionPoint("close", frozenset({"win", "lose"}), always_enabled=True)
DECISION_POINTS = {point.name: point for point in (QUALIFICATION, PROPOSAL, NEGOTIATION, CLOSE)}
