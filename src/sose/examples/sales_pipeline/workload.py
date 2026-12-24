"""Workload mode of the Sales Pipeline domain (#732, ADR-0012): a population of deals.

Opt-in: a job without ``[domain.workload]`` runs the canonical reference
unchanged. Workload deals use their own entity type and chart
(``workload_chart``), so the canonical leads, opportunities and their bytes stay
unchanged. The workload seed records the configured reps, their exogenous quotas
and one durable portfolio-capacity resource per rep, as the canonical seed does,
but no configured case. Every deal:

- arrives (``pending -> new``) at its configured logical time;
- is worked ``delays.work`` later by the rep it is assigned to (round robin over
  ``reps`` by arrival index; ``work`` records it);
- ``delays.qualify`` later, at the ``qualification`` decision, is qualified or
  disqualified (with its ``disqualification_reason``);
- once qualified, waits for one unit of its rep's capacity and is then converted
  into an open opportunity (``expected_close_at = now + delays.expected_cycle``);
  rep capacity is finite, so deals queue for it;
- moves stage by stage at the ``proposal`` and ``negotiation`` decisions,
  ``delays.propose`` and ``delays.negotiate`` after entering the stage, or is lost
  there (with its ``loss_reason``);
- in negotiation has its contract drafted at ``amount_minor`` less ``discount_bp``
  and issued; ``delays.sign`` after issue, at the ``close`` decision, the buyer signs
  (the contract is signed, then the deal is won: ``win`` keeps its guard) or does not
  (the deal is lost, then the contract is withdrawn);
- once closed, gives its rep's capacity back.

Only the four decisions are sampled; every delay and every capacity wait is
deterministic. Reconciler actions happen at tick boundaries, so steps are
quantized by ``tick_step`` (TRD-0007 §3.4). Steps that touch two records are
ordered as in the canonical reference (specification section 9), so a retried or
restarted tick completes them, and the ``close`` choice is the same seeded draw on
every retry.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sose.api import Entity, EntityType
from sose.core.entity_reads import entity_reads_of
from sose.workload.decisions import decide
from sose.workload.driver import CURSOR_TYPE, cursor_id
from sose.workload.driver import case_id as workload_case_id
from sose.workload.support import WorkloadRun, WorkloadSupport

from . import forecast, identity, lifecycle
from . import vocabulary as v
from .config import SalesPipelineConfig
from .entities import new_entity
from .reconcile import SalesPipelineSeed
from .reconcile import seed as canonical_seed
from .workload_chart import (
    CASE_TYPE,
    CLOSE,
    DECISION_POINTS,
    NEGOTIATION,
    PROPOSAL,
    QUALIFICATION,
    TERMINAL_STATES,
    SalesWorkloadDealChart,
)

# Values a deal takes when the workload spec does not draw the attribute.
DEFAULTS: dict[str, object] = {
    "amount_minor": 2_000_000, "discount_bp": 0, "term_months": 12,
    "loss_reason": "no_decision", "disqualification_reason": "not_a_fit",
}
_NUMERIC = frozenset({"categorical", "constant", "uniform"})
_LABEL = frozenset({"categorical", "constant"})
ATTRIBUTES = {
    "amount_minor": _NUMERIC, "discount_bp": _NUMERIC, "term_months": _LABEL,
    "loss_reason": _LABEL, "disqualification_reason": _LABEL,
}


def _integer(name: str, value: object, low: int, high: int | None = None) -> int:
    """A drawn number (categorical labels are text) as an int in ``[low, high)``."""
    if isinstance(value, bool):
        raise ValueError(f"workload attribute {name!r} is a number, not {value!r}")
    number = round(float(value))
    if number < low or (high is not None and number >= high):
        raise ValueError(f"workload attribute {name!r} is {number}, outside [{low}, {high})")
    return number


def _reason(name: str, value: object, allowed: tuple[str, ...]) -> str:
    if value not in allowed:
        raise ValueError(f"workload attribute {name!r} is {value!r}, not one of {allowed}")
    return str(value)


def deal_attributes(attributes: dict[str, object]) -> dict[str, object]:
    """The drawn attributes, completed with ``DEFAULTS`` and checked."""
    values = {**DEFAULTS, **attributes}
    return {
        "amount_minor": _integer("amount_minor", values["amount_minor"], 1),
        "discount_bp": _integer("discount_bp", values["discount_bp"], 0, 10_000),
        "term_months": _integer("term_months", values["term_months"], 1),
        "loss_reason": _reason("loss_reason", values["loss_reason"], v.LOSS_REASONS),
        "disqualification_reason": _reason(
            "disqualification_reason", values["disqualification_reason"],
            v.DISQUALIFICATION_REASONS),
    }


def create_case(context, *, key, index, arrived_at, attributes) -> Entity:
    return context.entities.create(Entity, key=key, entity_type=CASE_TYPE, state="pending",
                                   attributes=deal_attributes(attributes))


def seed(persistence, config: SalesPipelineConfig, *, owner_id: str) -> SalesPipelineSeed:
    """Record reps, quotas and rep capacity as the canonical seed does; no configured case."""
    return canonical_seed(persistence, config.model_copy(update={"cases": ()}), owner_id)


def assigned_rep(config: SalesPipelineConfig, case: Entity) -> str:
    """The rep ``work`` assigns a deal to: round robin over ``reps`` by arrival index."""
    return config.reps[case.attributes["workload_index"] % len(config.reps)]


def prospect_key(case: Entity) -> str:
    return f"prospect-{case.attributes['workload_index']}"


def is_settled(case: Entity) -> bool:
    """Terminal, with its rep capacity and contract settled."""
    return case.state == "disqualified" or (
        case.state in TERMINAL_STATES and "released_at" in case.attributes)


@dataclass(frozen=True, slots=True)
class DealRun:
    """What one reconciliation of the workload needs."""

    engine: Any
    backend: Any
    config: SalesPipelineConfig
    run: WorkloadRun

    @property
    def store(self) -> Any:
        return self.engine.persistence

    @property
    def now(self) -> Any:
        return self.engine.context.clock.now

    def due(self, entity: Entity, delay: timedelta) -> bool:
        return entity.updated_at + delay <= self.now

    def decide(self, case: Entity, point: str, **event_kwargs: object) -> None:
        self.run.decide(self.engine, case, point, visit=case.version, event_kwargs=event_kwargs)


def _work(deal: DealRun, case: Entity) -> bool:
    if not deal.due(case, deal.config.delays.work):
        return False
    lifecycle.dispatch(deal.engine, case, "work", rep=assigned_rep(deal.config, case))
    return True


def _qualify(deal: DealRun, case: Entity) -> bool:
    if not deal.due(case, deal.config.delays.qualify):
        return False
    deal.decide(case, QUALIFICATION.name, reason=case.attributes["disqualification_reason"])
    return True


def _convert(deal: DealRun, case: Entity) -> bool:
    """Open the deal's opportunity once its rep has capacity for it."""
    rep = case.attributes["rep"]
    if lifecycle.request_rep(deal.engine, deal.backend, rep, case.id) is None:
        return False
    close = deal.now + deal.config.delays.expected_cycle
    lifecycle.dispatch(deal.engine, case, "convert", expected_close_at=close.isoformat())
    return True


def _stage(point: str, delay: str) -> Callable[[DealRun, Entity], bool]:
    def advance(deal: DealRun, case: Entity) -> bool:
        if not deal.due(case, getattr(deal.config.delays, delay)):
            return False
        deal.decide(case, point, reason=case.attributes["loss_reason"])
        return True

    return advance


def _draft(deal: DealRun, case: Entity) -> None:
    """Record the prospect's account and the deal's contract, at its amount less discount."""
    pipeline, key = deal.engine.owner_id, prospect_key(case)
    account = new_entity(v.ACCOUNT, identity.account_id(pipeline, key),
                         {"pipeline_id": pipeline, "key": key}, deal.now)
    listed, discount = case.attributes["amount_minor"], case.attributes["discount_bp"]
    contract = new_entity(v.CONTRACT, identity.contract_id(case.id), {
        "pipeline_id": pipeline, "opportunity_id": case.id, "account_id": account.id,
        "currency": deal.config.currency, "list_amount_minor": listed,
        "contract_amount_minor": listed * (10_000 - discount) // 10_000,
        "term_months": case.attributes["term_months"],
    }, deal.now)
    with deal.store.transaction() as uow:
        uow.save_entity(account)
        uow.save_entity(contract)


def _close_kwargs(contract: Entity, signed: bool, reason: object) -> dict[str, object]:
    return {"contract_id": contract.id, "contract_signed": signed, "reason": reason}


def _close(deal: DealRun, case: Entity, contract: Entity) -> None:
    """The ``close`` decision: the buyer signs (sign, then win) or not (lose).

    The choice is drawn with the signature it decides, so both candidates are
    enabled; it is the same draw when a crash between ``sign`` and ``win`` is retried.
    """
    reason = case.attributes["loss_reason"]
    if contract.state == "sent":
        chosen = decide(deal.engine, case, point=CLOSE, spec=deal.run.spec,
                        domain=deal.run.domain, visit=case.version,
                        event_kwargs=_close_kwargs(contract, True, reason))
        if chosen.event == "win":
            contract = lifecycle.dispatch(deal.engine, contract, "sign")
    deal.decide(case, CLOSE.name, **_close_kwargs(contract, contract.state == "signed", reason))


def _negotiation(deal: DealRun, case: Entity) -> bool:
    contract = lifecycle.contract_of(deal.store, case)
    if contract is None:
        _draft(deal, case)
    elif contract.state == "drafted":
        lifecycle.dispatch(deal.engine, contract, "issue")
    elif contract.state == "sent" and not deal.due(contract, deal.config.delays.sign):
        return False
    else:
        _close(deal, case, contract)
    return True


def _closed(deal: DealRun, case: Entity) -> bool:
    """Withdraw an open contract and give the rep's capacity back; the deal is then settled."""
    lifecycle.withdraw_open_contract(deal.engine, case)
    lifecycle.release_rep(deal.engine, deal.backend, case.attributes["rep"], case.id)
    case.attributes["released_at"] = deal.now.isoformat()
    with deal.store.transaction() as uow:
        uow.save_entity(case)
    return False


def _idle(deal: DealRun, case: Entity) -> bool:
    return False


Step = Callable[[DealRun, Entity], bool]
STEPS: dict[str, Step] = {
    "pending": _idle, "new": _work, "working": _qualify, "qualified": _convert,
    "disqualified": _idle, "qualification": _stage(PROPOSAL.name, "propose"),
    "proposal": _stage(NEGOTIATION.name, "negotiate"), "negotiation": _negotiation,
    "closed_won": _closed, "closed_lost": _closed,
}


def _open_cases(persistence, engine, run: WorkloadRun) -> list[Entity]:
    """Every created deal that is not settled, in arrival order."""
    persistence = entity_reads_of(persistence)
    cursor = persistence.entity(CURSOR_TYPE, cursor_id(engine.owner_id))
    created = 0 if cursor is None else cursor.attributes["next_index"]
    cases = []
    for index in range(created):
        identifier = workload_case_id(engine.owner_id, run.domain, run.spec, run.support, index)
        case = persistence.entity(CASE_TYPE, identifier)
        if case is not None and not is_settled(case):
            cases.append(case)
    return cases


def reconcile_cases(persistence, engine, backend, config, case_ids, run) -> None:
    """Advance every open deal, in arrival order, by every step due at ``now``."""
    persistence = entity_reads_of(persistence)
    deal = DealRun(engine, backend, config, run)
    for case in _open_cases(persistence, engine, run):
        # Every step changes a record and a deal has finitely many, so this ends.
        while STEPS[case.state](deal, case):
            case = persistence.entity(CASE_TYPE, case.id)
    # Opt-in (#757): pipeline forecasts whose cutoff is now, from deals known before it.
    forecast.issue_due(engine.persistence, engine, run=run, config=config)


workload_support = WorkloadSupport(
    case_entity_type=EntityType(CASE_TYPE, SalesWorkloadDealChart),
    arrival_command="arrive",
    create_case=create_case,
    reconcile_cases=reconcile_cases,
    attributes=ATTRIBUTES,
    seed=seed,
    decision_points=DECISION_POINTS,
)
