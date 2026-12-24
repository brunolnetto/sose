"""Seed and reconcile the canonical Sales Pipeline reference run (#732).

``seed`` records the configured accounts, reps and exogenous quotas, and defines
one durable portfolio-capacity resource per rep. ``reconcile`` runs once per job
tick and advances every configured case by the steps that are due at the
engine's logical ``now``:

- a lead arrives ``arrives_after`` the start, is worked after ``delays.work`` and
  is qualified or disqualified after ``delays.qualify``;
- a qualified lead waits for one unit of its rep's capacity, then becomes an
  opportunity; an expansion opportunity also waits until its account is a customer;
- an opportunity moves stage by stage after ``delays.propose`` and
  ``delays.negotiate``, or is lost at the configured stage; in negotiation its
  contract is drafted and issued, and after ``delays.sign`` it is signed (and the
  opportunity won) or the opportunity is lost and the contract withdrawn;
- a closed opportunity gives its rep's capacity back;
- with the opt-in subscription lifecycle (#963), every account's due subscription
  events are recorded after the cases (``subscriptions.py``).

A step is due when the entity's last transition (``updated_at``) is at least the
delay before ``now``. All progress is read back from the store, so a restarted job
resumes where the previous one stopped, and a replayed tick changes nothing.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sose.core.runtime import ResourceDefinition
from sose.domain.entity import Entity

from . import identity, lifecycle, subscriptions
from . import vocabulary as v
from .config import SalesCase, SalesPipelineConfig
from .entities import new_entity


@dataclass(frozen=True, slots=True)
class SalesPipelineSeed:
    """The bootstrap state of a canonical run: the pipeline that owns its records."""

    pipeline_id: str


def seed(persistence: Any, config: SalesPipelineConfig, owner_id: str) -> SalesPipelineSeed:
    """Record accounts, reps and quotas, and define each rep's capacity resource."""
    at = config.start_at
    accounts = dict.fromkeys(case.account for case in config.cases)
    records = [
        *(new_entity(v.ACCOUNT, identity.account_id(owner_id, key),
                     {"pipeline_id": owner_id, "key": key}, at) for key in accounts),
        *(new_entity(v.REP, identity.rep_id(owner_id, key),
                     {"pipeline_id": owner_id, "key": key, "capacity": config.rep_capacity}, at)
          for key in config.reps),
        *(new_entity(v.QUOTA, identity.quota_id(owner_id, quota.rep, quota.period_start), {
            "pipeline_id": owner_id, "rep_id": identity.rep_id(owner_id, quota.rep),
            "period_start": quota.period_start.isoformat(),
            "period_end": quota.period_end.isoformat(),
            "amount_minor": quota.amount_minor, "currency": config.currency,
            "source": "exogenous",
        }, at) for quota in config.quotas),
    ]
    with persistence.transaction() as uow:
        for record in records:
            uow.save_entity(record)
        for key in config.reps:
            uow.save_resource_definition(
                ResourceDefinition(v.rep_resource(key), capacity=config.rep_capacity))
    return SalesPipelineSeed(pipeline_id=owner_id)


@dataclass(frozen=True, slots=True)
class CaseRun:
    """One configured case as seen by one reconciliation."""

    engine: Any
    backend: Any
    config: SalesPipelineConfig
    pipeline: str
    ordinal: int
    case: SalesCase

    @property
    def store(self) -> Any:
        return self.engine.persistence

    @property
    def now(self) -> Any:
        return self.engine.context.clock.now

    @property
    def opportunity_id(self) -> str:
        return identity.opportunity_id(self.pipeline, self.ordinal)

    def due(self, entity: Entity, delay: timedelta) -> bool:
        return entity.updated_at + delay <= self.now

    def lead(self) -> Entity | None:
        return self.store.entity(v.LEAD, identity.lead_id(self.pipeline, self.ordinal))


def reconcile(persistence: Any, engine: Any, backend: Any, config: SalesPipelineConfig,
              bootstrap: SalesPipelineSeed) -> None:
    """Advance every configured case by the steps due at the engine's ``now``."""
    for ordinal, case in enumerate(config.cases):
        run = CaseRun(engine, backend, config, bootstrap.pipeline_id, ordinal, case)
        # Every step changes a record, and a case has finitely many, so this ends.
        while step(run):
            pass
    subscriptions.reconcile_subscriptions(engine, config, bootstrap.pipeline_id)


def step(run: CaseRun) -> bool:
    """Take the next due step of one case; ``False`` when nothing is due."""
    opportunity = run.store.entity(v.OPPORTUNITY, run.opportunity_id)
    if opportunity is None:
        return _open_expansion(run) if run.case.kind == v.EXPANSION else _lead_step(run)
    lead = run.lead()
    if lead is not None and lead.state == "qualified":
        lifecycle.convert_lead(run.engine, lead, opportunity)
        return True
    return _OPPORTUNITY_STEPS[opportunity.state](run, opportunity)


# --- before the opportunity ------------------------------------------------------------


def _arrived(run: CaseRun) -> bool:
    return run.config.start_at + run.case.arrives_after <= run.now


def _lead_step(run: CaseRun) -> bool:
    lead = run.lead()
    if lead is None:
        if not _arrived(run):
            return False
        lifecycle.create_lead(run.engine, pipeline=run.pipeline, ordinal=run.ordinal,
                              account_id=identity.account_id(run.pipeline, run.case.account),
                              rep_id=identity.rep_id(run.pipeline, run.case.rep),
                              marketing_lead=_marketing_lead(run.case))
        return True
    return _LEAD_STEPS[lead.state](run, lead)


def _marketing_lead(case: SalesCase) -> dict[str, str] | None:
    link = case.marketing_lead
    if link is None:
        return None
    return {"lead_id": link.marketing_lead_id, "owner": link.owner, "provenance": link.provenance}


def _work(run: CaseRun, lead: Entity) -> bool:
    if not run.due(lead, run.config.delays.work):
        return False
    lifecycle.dispatch(run.engine, lead, "work")
    return True


def _decide(run: CaseRun, lead: Entity) -> bool:
    if not run.due(lead, run.config.delays.qualify):
        return False
    if run.case.outcome == "disqualified":
        lifecycle.dispatch(run.engine, lead, "disqualify", reason="not_a_fit")
    else:
        lifecycle.dispatch(run.engine, lead, "qualify")
    return True


def _convert(run: CaseRun, lead: Entity) -> bool:
    return _open(run, lead)


def _final(run: CaseRun, entity: Entity) -> bool:
    return False


def _open_expansion(run: CaseRun) -> bool:
    account = identity.account_id(run.pipeline, run.case.account)
    if not _arrived(run) or not lifecycle.is_customer(run.store, account):
        return False
    return _open(run, None)


def _open(run: CaseRun, lead: Entity | None) -> bool:
    """Open the case's opportunity once its rep has capacity for it."""
    if lifecycle.request_rep(run.engine, run.backend, run.case.rep, run.opportunity_id) is None:
        return False
    lifecycle.open_opportunity(
        run.engine, pipeline=run.pipeline, ordinal=run.ordinal, kind=run.case.kind,
        account_id=identity.account_id(run.pipeline, run.case.account),
        rep_id=identity.rep_id(run.pipeline, run.case.rep), lead=lead,
        currency=run.config.currency, amount_minor=run.case.amount_minor,
        expected_close_at=run.now + run.config.delays.expected_cycle,
    )
    return True


# --- the opportunity -----------------------------------------------------------------------


def _lost_here(run: CaseRun, stage: str) -> bool:
    return run.case.outcome == "lost" and run.case.lost_at == stage


def _qualification(run: CaseRun, opportunity: Entity) -> bool:
    if not run.due(opportunity, run.config.delays.propose):
        return False
    if _lost_here(run, "qualification"):
        lifecycle.lose(run.engine, opportunity, run.case.loss_reason)
    else:
        lifecycle.dispatch(run.engine, opportunity, "propose")
    return True


def _proposal(run: CaseRun, opportunity: Entity) -> bool:
    revised = run.case.revised_amount_minor
    if revised is not None and opportunity.attributes["amount_minor"] != revised:
        lifecycle.revise(run.engine, opportunity, amount_minor=revised)
        return True
    if not run.due(opportunity, run.config.delays.negotiate):
        return False
    if _lost_here(run, "proposal"):
        lifecycle.lose(run.engine, opportunity, run.case.loss_reason)
    else:
        lifecycle.dispatch(run.engine, opportunity, "negotiate")
    return True


def _negotiation(run: CaseRun, opportunity: Entity) -> bool:
    contract = lifecycle.contract_of(run.store, opportunity)
    if contract is None:
        lifecycle.draft_contract(run.engine, opportunity, discount_bp=run.case.discount_bp,
                                 term_months=run.case.term_months)
        return True
    if contract.state == "drafted":
        lifecycle.dispatch(run.engine, contract, "issue")
        return True
    if contract.state == "signed":
        lifecycle.win(run.engine, opportunity)
        return True
    if not run.due(contract, run.config.delays.sign):
        return False
    if run.case.outcome == "won":
        lifecycle.dispatch(run.engine, contract, "sign")
    else:
        lifecycle.lose(run.engine, opportunity, run.case.loss_reason)
    return True


def _closed(run: CaseRun, opportunity: Entity) -> bool:
    withdrawn = lifecycle.withdraw_open_contract(run.engine, opportunity)
    released = lifecycle.release_rep(run.engine, run.backend, run.case.rep, opportunity.id)
    return withdrawn or released


Step = Callable[[CaseRun, Entity], bool]
_LEAD_STEPS: dict[str, Step] = {
    "new": _work, "working": _decide, "qualified": _convert,
    "converted": _final, "disqualified": _final,
}
_OPPORTUNITY_STEPS: dict[str, Step] = {
    "qualification": _qualification, "proposal": _proposal, "negotiation": _negotiation,
    v.WON: _closed, v.LOST: _closed,
}
