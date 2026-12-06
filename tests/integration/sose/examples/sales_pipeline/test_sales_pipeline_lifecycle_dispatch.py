"""Sales Pipeline steps dispatched through the real Engine on every OLTP adapter (#732).

Guards that refuse a step write nothing, replays commit once, stage regressions and
revisions are recorded transitions, and an interrupted win is completed by the
recovered job tick. Runs on memory, SQLite incremental and (with
``SOSE_TEST_POSTGRES_DSN``) PostgreSQL.
"""

from __future__ import annotations

import os
from datetime import timedelta
from uuid import uuid4

import pytest
from statemachine.exceptions import TransitionNotAllowed

from sose.backends.simpy import SimPyBackend
from sose.core.consumed import CONSUMED_EVENT
from sose.examples.catalog import metric_domain_catalog
from sose.examples.sales_pipeline import identity, lifecycle
from sose.examples.sales_pipeline import vocabulary as v
from sose.examples.sales_pipeline.config import ORIGIN, SalesPipelineConfig
from sose.examples.sales_pipeline.definition import build_runtime
from sose.examples.sales_pipeline.invariants import check_invariants
from sose.examples.sales_pipeline.lifecycle import SalesLifecycleError
from sose.examples.sales_pipeline.reconcile import seed
from sose.jobs.runner import SimulationJob

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
OWNER = "sales-dispatch"


def _memory(tmp_path):
    from sose.persistence.memory import MemoryPersistence

    return MemoryPersistence()


def _sqlite(tmp_path):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    return SQLiteIncrementalPersistence(tmp_path / "sales.sqlite")


def _postgres(tmp_path):
    from sose.persistence.postgres import PostgresPersistence

    return PostgresPersistence(DSN, namespace=f"sales_{uuid4().hex[:12]}")


@pytest.fixture(params=[
    pytest.param(_memory, id="memory"),
    pytest.param(_sqlite, id="sqlite"),
    pytest.param(_postgres, id="postgres",
                 marks=pytest.mark.skipif(not DSN, reason="SOSE_TEST_POSTGRES_DSN required")),
])
def store(request, tmp_path):
    persistence = request.param(tmp_path)
    try:
        yield persistence
    finally:
        close = getattr(persistence, "close", None)
        if close is not None:
            close()


class Run:
    def __init__(self, persistence) -> None:
        self.config = SalesPipelineConfig()
        seed(persistence, self.config, OWNER)
        self.store = persistence
        self.context, self.engine = build_runtime(persistence, self.config, ORIGIN, 0, OWNER)

    def account(self, key: str) -> str:
        return identity.account_id(OWNER, key)

    def rep(self, key: str) -> str:
        return identity.rep_id(OWNER, key)

    def lead(self, ordinal: int, account: str = "account-a", rep: str = "rep-1"):
        lead = lifecycle.create_lead(self.engine, pipeline=OWNER, ordinal=ordinal,
                                     account_id=self.account(account), rep_id=self.rep(rep))
        lead = lifecycle.dispatch(self.engine, lead, "work")
        return lifecycle.dispatch(self.engine, lead, "qualify")

    def opportunity(self, ordinal: int, *, kind: str = v.NEW_BUSINESS, lead=None,
                    account: str = "account-a", rep: str = "rep-1"):
        return lifecycle.open_opportunity(
            self.engine, pipeline=OWNER, ordinal=ordinal, kind=kind,
            account_id=self.account(account), rep_id=self.rep(rep), lead=lead,
            currency="USD", amount_minor=1_000_000, expected_close_at=ORIGIN + timedelta(days=30))

    def negotiating(self, ordinal: int = 0):
        lead = self.lead(ordinal)
        opportunity = self.opportunity(ordinal, lead=lead)
        lifecycle.convert_lead(self.engine, lead, opportunity)
        opportunity = lifecycle.dispatch(self.engine, opportunity, "propose")
        return lifecycle.dispatch(self.engine, opportunity, "negotiate")

    def counts(self) -> tuple[int, int]:
        return len(self.store.entities()), len(self.store.events())


def _triggers(store, entity_id: str) -> list[str]:
    return [event.payload["trigger"] for event in store.events()
            if event.name == "entity.state_transition" and event.entity_id == entity_id]


def test_a_win_needs_a_signed_contract(store) -> None:
    run = Run(store)
    opportunity = run.negotiating()
    contract = None
    for _ in range(2):  # no contract, then an issued but unsigned one
        before = run.counts()
        with pytest.raises(TransitionNotAllowed):
            lifecycle.win(run.engine, opportunity)
        assert run.counts() == before
        assert store.entity(v.OPPORTUNITY, opportunity.id).state == "negotiation"
        if contract is None:
            contract = lifecycle.draft_contract(run.engine, opportunity, discount_bp=250,
                                                term_months=24)
            lifecycle.dispatch(run.engine, contract, "issue")
    contract = lifecycle.dispatch(run.engine, store.entity(v.CONTRACT, contract.id), "sign")
    before = run.counts()
    with pytest.raises(TransitionNotAllowed):  # a signed contract makes it a win
        lifecycle.lose(run.engine, opportunity, "price")
    assert run.counts() == before
    won = lifecycle.win(run.engine, opportunity)
    assert (won.state, won.attributes["contract_id"]) == (v.WON, contract.id)
    assert contract.attributes["contract_amount_minor"] == 975_000
    assert lifecycle.is_customer(store, run.account("account-a"))
    with pytest.raises(TransitionNotAllowed):
        lifecycle.lose(run.engine, won, "price")
    assert check_invariants(store, OWNER) == ()


def test_stage_regression_and_revisions_are_recorded_transitions(store) -> None:
    run = Run(store)
    opportunity = run.negotiating()
    opportunity = lifecycle.dispatch(run.engine, opportunity, "revise_proposal")
    run.context.clock.advance()
    close = ORIGIN + timedelta(days=45)
    opportunity = lifecycle.revise(run.engine, opportunity, amount_minor=800_000,
                                   expected_close_at=close)
    opportunity = lifecycle.revise(run.engine, opportunity, expected_close_at=close)
    assert opportunity.state == "proposal"
    assert _triggers(store, opportunity.id) == [
        "propose", "negotiate", "revise_proposal", "revise", "revise"]
    assert opportunity.attributes["revisions"][1:] == [
        [run.context.clock.now.isoformat(), 800_000, close.isoformat()]] * 2
    before = run.counts()
    for bad in ({}, {"amount_minor": 0}, {"amount_minor": 1.5}):
        with pytest.raises(TransitionNotAllowed):
            lifecycle.dispatch(run.engine, opportunity, "revise",
                               revised_at=run.context.clock.now.isoformat(), **bad)
    with pytest.raises(TransitionNotAllowed):
        lifecycle.dispatch(run.engine, opportunity, "revise", revised_at="not a time",
                           amount_minor=5)
    with pytest.raises(TransitionNotAllowed):
        lifecycle.dispatch(run.engine, opportunity, "revise", revised_at=None, amount_minor=5)
    with pytest.raises(TransitionNotAllowed):
        lifecycle.dispatch(run.engine, opportunity, "revise",
                           revised_at=run.context.clock.now.isoformat(), expected_close_at="x")
    with pytest.raises(TransitionNotAllowed):
        lifecycle.lose(run.engine, opportunity, "bad luck")
    assert run.counts() == before
    lost = lifecycle.lose(run.engine, opportunity, "price")
    assert (lost.state, lost.attributes["loss_reason"]) == (v.LOST, "price")


def test_lead_guards_and_origins_refuse_before_writing(store) -> None:
    run = Run(store)
    lead = lifecycle.create_lead(run.engine, pipeline=OWNER, ordinal=0,
                                 account_id=run.account("account-a"), rep_id=run.rep("rep-1"))
    before = run.counts()
    with pytest.raises(SalesLifecycleError, match="qualified lead"):
        run.opportunity(0, lead=lead)
    with pytest.raises(TransitionNotAllowed):
        lifecycle.dispatch(run.engine, lead, "disqualify", reason="unknown")
    with pytest.raises(SalesLifecycleError, match="customer"):
        run.opportunity(1, kind=v.EXPANSION)
    with pytest.raises(SalesLifecycleError, match="another record"):
        lifecycle.create_lead(run.engine, pipeline=OWNER, ordinal=0,
                              account_id=run.account("account-b"), rep_id=run.rep("rep-1"))
    assert run.counts() == before
    qualified = run.lead(0)
    with pytest.raises(SalesLifecycleError, match="account and rep"):
        run.opportunity(0, lead=qualified, rep="rep-2")
    with pytest.raises(TransitionNotAllowed):
        lifecycle.dispatch(run.engine, qualified, "convert", opportunity_id="")
    other = run.lead(1, account="account-b")
    opportunity = run.opportunity(1, lead=other, account="account-b")
    with pytest.raises(SalesLifecycleError, match="is not from lead"):
        lifecycle.convert_lead(run.engine, qualified, opportunity)
    # Lead 0 worked and qualified, lead 1 created, worked and qualified, opportunity 1
    # opened: two entities and four transitions, each with its consumed marker.
    assert run.counts() == (before[0] + 2, before[1] + 8)
    dropped = lifecycle.dispatch(run.engine, qualified, "disqualify", reason="no_budget")
    assert (dropped.state, dropped.attributes["disqualification_reason"]) == (
        "disqualified", "no_budget")
    with pytest.raises(SalesLifecycleError, match="not in negotiation"):
        lifecycle.draft_contract(run.engine, opportunity, discount_bp=0, term_months=12)


def test_replayed_steps_commit_once(store) -> None:
    run = Run(store)
    opportunity = run.negotiating()
    stale = opportunity
    assert lifecycle.dispatch(run.engine, stale, "revise_proposal").state == "proposal"
    before = run.counts()
    assert lifecycle.dispatch(run.engine, stale, "revise_proposal").state == "proposal"
    lead = store.entity(v.LEAD, identity.lead_id(OWNER, 0))
    assert lifecycle.convert_lead(run.engine, lead, opportunity) == lead
    assert run.opportunity(0, lead=lead).id == opportunity.id
    assert run.counts() == before
    consumed = [event for event in store.events() if event.name == CONSUMED_EVENT]
    assert len(consumed) == 6
    assert lifecycle.withdraw_open_contract(run.engine, opportunity) is False
    with pytest.raises(SalesLifecycleError, match="discount_bp"):
        lifecycle.draft_contract(run.engine, run.negotiating(1), discount_bp=10_000,
                                 term_months=12)


def test_an_interrupted_win_is_completed_by_the_recovered_tick(store, monkeypatch) -> None:
    job = SimulationJob(job_id=OWNER, definition=metric_domain_catalog().get(v.DOMAIN_NAME),
                        persistence=store, backend_factory=lambda at: SimPyBackend(origin=at))
    job.initialize({})
    for index in range(13):
        job.run_tick(trigger_id=f"sales-{index}")
    opportunity = identity.opportunity_id(OWNER, 0)

    def crash(engine, entity):
        raise RuntimeError("worker lost after the contract was signed")

    monkeypatch.setattr(lifecycle, "win", crash)
    with pytest.raises(RuntimeError, match="worker lost"):
        job.run_tick(trigger_id="sales-13")
    contract = store.entity(v.CONTRACT, identity.contract_id(opportunity))
    assert contract.state == "signed"
    assert store.entity(v.OPPORTUNITY, opportunity).state == "negotiation"
    assert check_invariants(store, OWNER) != ()

    monkeypatch.undo()
    with pytest.raises(RuntimeError, match="unresolved trigger"):
        job.run_tick(trigger_id="sales-14")
    job.run_tick(trigger_id="sales-13", recover=True)
    assert store.entity(v.OPPORTUNITY, opportunity).state == v.WON
    assert _triggers(store, contract.id) == ["issue", "sign"]
    assert _triggers(store, opportunity)[-1:] == ["win"]
    assert check_invariants(store, OWNER) == ()
