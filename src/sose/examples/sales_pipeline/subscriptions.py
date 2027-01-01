"""Opt-in subscription lifecycle of the customer accounts (#963).

With ``SalesPipelineConfig.subscriptions`` set, each reconciliation records, per
account, the durable ``sales_subscription_event`` records that are due at the
engine's ``now``. Without it nothing here runs, so canonical runs are unchanged.

The lifecycle of one account is a pure function of its signed contracts, the
logical ``now`` and seeded draws, so a replayed or restarted tick records the
same events, and an event already recorded is never changed:

- a contract signed while the account has no active subscription **starts** one
  at its signature, with MRR = contract amount / ``term_months``, exact: MRR is a
  rational number of minor units, so a full term accrues exactly the contract amount
  (nothing is rounded); the starting contract's term sets the subscription's term;
- a contract signed while the subscription is active **expands** it by its own
  MRR (one co-termed subscription per account); contracts signed at one instant
  are one event that names all of them;
- at the end of each term (``term_months`` x :data:`MONTH` after the start, then
  every term) one draw ``U[0, 1)`` of stream :data:`STREAM`, keyed by the account
  and the decision's ordinal, decides a **churn** (MRR 0), a **contraction** by
  ``contraction_bp`` (exact) or a **renewal** at the same MRR. A contract signed at the
  moment of a term decision renews the subscription with that contract added (one
  expansion event, no draw).

As every reconciler step, a term decision happens at a tick: the first tick at or
after the exact term end (TRD-0007 §3.4). The next term is counted from the exact
term end, so ticks do not drift the terms. Every event names its account, owner,
provenance and the contracts it comes from (none for a decision). Its MRR is
persisted as two integers, ``mrr_minor_numerator`` / ``mrr_minor_denominator`` in
lowest terms, so no fractional minor unit is ever rounded or stored; the time it
takes effect is its ``created_at`` (entity timestamps are never copied into
attributes). An event is saved ``pending`` and then recorded (``record``, #1034): the
transition, written by the run's owner, lets the canonical export attribute it to
the run, as the generic ``entity.sales_subscription_event`` dataset.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from fractions import Fraction
from typing import Any

from sose.core.entity_reads import entity_reads_of
from sose.core.identity import deterministic_id
from sose.core.randomness import draw_uniform
from sose.domain.entity import Entity

from . import identity
from . import vocabulary as v
from .config import SalesPipelineConfig, SubscriptionLifecycle
from .entities import new_entity
from .lifecycle import dispatch

MONTH = timedelta(seconds=2_629_746)
"""One twelfth of a mean Gregorian year: the month of a contract term and of an MRR."""
STREAM = "sales_pipeline.subscription"
MECHANISM = "term_decision"
_BP = 10_000


class SubscriptionRecordError(ValueError):
    """A recorded subscription event differs from the one the lifecycle gives."""


@dataclass(frozen=True, slots=True)
class SignedContract:
    contract_id: str
    signed_at: datetime
    amount_minor: int
    term_months: int

    @property
    def mrr_minor(self) -> Fraction:
        """Contract value spread evenly over its term, exactly."""
        return Fraction(self.amount_minor, self.term_months)


@dataclass(frozen=True, slots=True)
class LifecycleStep:
    """One subscription event of an account, before it is recorded."""

    kind: str
    at: datetime
    mrr_minor: Fraction
    contract_ids: tuple[str, ...] = ()


@dataclass(slots=True)
class _Subscription:
    """The running state of one account's subscription while its timeline is built."""

    lifecycle: SubscriptionLifecycle
    draw: Callable[[int], float]
    steps: list[LifecycleStep] = field(default_factory=list)
    mrr: Fraction = Fraction(0)
    term: timedelta = timedelta(0)
    term_end: datetime | None = None
    decisions: int = 0

    def sign(self, contract: SignedContract) -> None:
        at = contract.signed_at
        last = self.steps[-1] if self.steps else None
        if last is not None and last.at == at:
            self.mrr += contract.mrr_minor
            self.steps[-1] = LifecycleStep(last.kind, at, self.mrr,
                                           (*last.contract_ids, contract.contract_id))
            return
        if self.term_end is None:
            self.term = contract.term_months * MONTH
            self.term_end = at + self.term
            self.mrr, kind = contract.mrr_minor, "start"
        else:
            self.mrr, kind = self.mrr + contract.mrr_minor, "expansion"
        self.steps.append(LifecycleStep(kind, at, self.mrr, (contract.contract_id,)))

    def renew_with(self, contract: SignedContract) -> None:
        self.term_end += self.term
        self.mrr += contract.mrr_minor
        self.steps.append(LifecycleStep("expansion", contract.signed_at, self.mrr,
                                        (contract.contract_id,)))

    def decide(self, at: datetime) -> None:
        u = self.draw(self.decisions)
        self.decisions += 1
        churn = self.lifecycle.churn_probability
        self.term_end += self.term
        if u < churn:
            self.mrr, self.term_end, kind = Fraction(0), None, "churn"
        elif u < churn + self.lifecycle.contraction_probability:
            self.mrr *= Fraction(_BP - self.lifecycle.contraction_bp, _BP)
            kind = "contraction"
        else:
            kind = "renewal"
        self.steps.append(LifecycleStep(kind, at, self.mrr))


def _advance(state: _Subscription, pending: list[SignedContract], now: datetime,
             tick: Callable[[datetime], datetime]) -> bool:
    """Take the account's next event at or before ``now``; ``False`` when none is left."""
    decision = None if state.term_end is None else tick(state.term_end)
    signed = pending[0].signed_at if pending else None
    due = decision is not None and decision <= now
    if due and signed == decision:
        state.renew_with(pending.pop(0))
    elif due and (signed is None or decision < signed):
        state.decide(decision)
    elif pending:
        state.sign(pending.pop(0))
    else:
        return False
    return True


def timeline(contracts: list[SignedContract], now: datetime, lifecycle: SubscriptionLifecycle,
             draw: Callable[[int], float], tick: Callable[[datetime], datetime]
             ) -> tuple[LifecycleStep, ...]:
    """The account's subscription events at or before ``now``, in time order.

    ``contracts`` are the account's signed contracts ordered by signature; ``draw``
    gives the ``U[0, 1)`` draw of a term decision from its ordinal; ``tick`` gives
    the first tick at or after an instant.
    """
    state = _Subscription(lifecycle, draw)
    pending = [item for item in contracts if item.signed_at <= now]
    while _advance(state, pending, now, tick):
        pass
    return tuple(state.steps)


def subscription_event_id(pipeline: str, account_id: str, sequence: int) -> str:
    return deterministic_id("sose.sales.subscription_event", pipeline, account_id, sequence)


def _signed_by_account(records: list[Any], pipeline: str) -> dict[str, list[SignedContract]]:
    by_account: dict[str, list[SignedContract]] = defaultdict(list)
    for entity in records:
        attributes = entity.attributes
        if (entity.entity_type == v.CONTRACT and entity.state == "signed"
                and attributes.get("pipeline_id") == pipeline):
            by_account[attributes["account_id"]].append(SignedContract(
                entity.id, entity.updated_at, attributes["contract_amount_minor"],
                attributes["term_months"]))
    return {account: sorted(items, key=lambda item: (item.signed_at, item.contract_id))
            for account, items in by_account.items()}


def _record(pipeline: str, account_id: str, sequence: int, step: LifecycleStep,
            config: SalesPipelineConfig) -> Entity:
    lifecycle = config.subscriptions
    return new_entity(v.SUBSCRIPTION_EVENT, subscription_event_id(pipeline, account_id, sequence), {
        "pipeline_id": pipeline, "account_id": account_id, "sequence": sequence,
        "kind": step.kind, "mrr_minor_numerator": step.mrr_minor.numerator,
        "mrr_minor_denominator": step.mrr_minor.denominator,
        "currency": config.currency, "contract_ids": list(step.contract_ids),
        "owner": lifecycle.owner, "provenance": lifecycle.provenance,
    }, step.at)


_COMPARED = ("account_id", "sequence", "kind", "mrr_minor_numerator", "mrr_minor_denominator",
             "contract_ids")


def missing_events(stored: dict[str, Any], expected: list[Entity]) -> list[Entity]:
    """The expected events not yet recorded; a recorded event is never changed."""
    missing = []
    for entity in expected:
        found = stored.get(entity.id)
        if found is None:
            missing.append(entity)
        elif found.created_at != entity.created_at or any(
                found.attributes.get(name) != entity.attributes[name] for name in _COMPARED):
            raise SubscriptionRecordError(f"subscription event {entity.id} was recorded "
                                          "otherwise: was the lifecycle reconfigured?")
    return missing


def _tick_grid(config: SalesPipelineConfig) -> Callable[[datetime], datetime]:
    start, step = config.start_at, config.tick_step
    return lambda at: start + -(-(at - start) // step) * step


def reconcile_subscriptions(engine: Any, config: SalesPipelineConfig, pipeline: str) -> None:
    """Record every subscription event due at the engine's ``now``; idempotent."""
    lifecycle = config.subscriptions
    if lifecycle is None:
        return
    persistence = engine.persistence
    records = list(entity_reads_of(persistence).entities())
    stored = {entity.id: entity for entity in records
              if entity.entity_type == v.SUBSCRIPTION_EVENT}
    now, tick = engine.context.clock.now, _tick_grid(config)
    signed = _signed_by_account(records, pipeline)
    expected: list[Entity] = []
    for key in dict.fromkeys(case.account for case in config.cases):
        account = identity.account_id(pipeline, key)

        def draw(index: int, account: str = account) -> float:
            return draw_uniform(engine.context.random, stream=STREAM, entity_id=account,
                                mechanism=MECHANISM, draw_index=index,
                                legacy_scope=(STREAM, account, index))

        steps = timeline(signed.get(account, []), now, lifecycle, draw, tick)
        expected.extend(_record(pipeline, account, index, step, config)
                        for index, step in enumerate(steps))
    missing = missing_events(stored, expected)
    if missing:
        with persistence.transaction() as uow:
            for entity in missing:
                uow.save_entity(entity)
    record_pending(engine, expected)


def record_pending(engine: Any, expected: list[Entity]) -> None:
    """``record`` each saved event still ``pending``, in timeline order (#1034).

    The transition is the run-owned evidence that attributes the event to the run in
    the canonical export. A crash between the save and the transition leaves the
    event ``pending``, and the next reconciliation records it; nothing else changes.
    """
    reads = entity_reads_of(engine.persistence)
    for entity in expected:
        saved = reads.entity(v.SUBSCRIPTION_EVENT, entity.id)
        if saved.state == v.SUBSCRIPTION_EVENT_STATES[0]:
            dispatch(engine, saved, v.RECORD)
