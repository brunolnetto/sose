"""Subscription lifecycle and cost of revenue of the same accounts (#963).

A source contract, not a domain: a domain (or a test) that persists a recurring
subscription per account turns its records into :class:`SubscriptionEvent` facts,
and ``lifetime.py`` derives observed LTV and margin-based CAC payback from them.

- Every event names its account, owner and :class:`SourceRef` (provenance). The
  kinds are ``start``, ``renewal``, ``expansion``, ``contraction`` and ``churn``;
  ``mrr_minor`` is the monthly recurring revenue *after* the event (``0`` after a
  churn), in minor units: an ``int`` or an exact ``Fraction`` (a contract value spread
  over its term is not rounded). A price the source does not know is ``None`` with a
  reason, never 0.
- Revenue is accrued (recognized ratably): ``mrr_minor`` x the time at that rate,
  in months of :data:`AVERAGE_MONTH`. It is never cash: billing and collection are
  not part of this contract.
- :class:`CostOfRevenue` is attributed to one account, or to the owner for one
  period (a pool, such as cost of goods sold from the #740 financial report). A cost
  basis (``accrual`` or ``cash``) is always stated, and only accrual cost is netted
  against accrued revenue. A missing amount is ``None`` with a reason, never 0.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from fractions import Fraction
from typing import Any, Literal

from sose.accounting import FigureStatus, StatementKey, ValueStatus
from sose.organizational.model_spec import EvidenceClass

from .facts import SourceRef, Window, as_fraction
from .results import NotCalculable

LifecycleKind = Literal["start", "renewal", "expansion", "contraction", "churn"]
CostBasis = Literal["accrual", "cash"]
AVERAGE_MONTH = timedelta(seconds=2_629_746)
"""One twelfth of a mean Gregorian year (365.2425 days): the month of an MRR."""
_MONTH = as_fraction(AVERAGE_MONTH)


def _require_text(value: str, what: str, owner: str) -> None:
    if not value:
        raise ValueError(f"{owner}: {what} is required and never assumed")


@dataclass(frozen=True, slots=True)
class SubscriptionEvent:
    """One lifecycle event of one account's subscription, with owner and provenance."""

    event_id: str
    account_id: str
    kind: LifecycleKind
    at: datetime
    mrr_minor: int | Fraction | None
    currency: str
    owner_id: str
    source: SourceRef
    reason: str = ""

    def __post_init__(self) -> None:
        for value, what in ((self.account_id, "an account"), (self.currency, "a currency"),
                            (self.owner_id, "an owner")):
            _require_text(value, what, self.event_id)
        if self.at.tzinfo is None:
            raise ValueError(f"{self.event_id}: an event time is timezone-aware")
        if (self.mrr_minor is None) != bool(self.reason):
            raise ValueError(f"{self.event_id}: an event has an MRR or a reason it is missing")
        if (self.kind == "churn") != (self.mrr_minor == 0):
            raise ValueError(f"{self.event_id}: only a churn leaves an MRR of 0, and a churn "
                             "always does")
        if self.mrr_minor is not None and self.mrr_minor < 0:
            raise ValueError(f"{self.event_id}: an MRR is not negative")


_NEEDS_ACTIVE = {"renewal": True, "expansion": True, "contraction": True, "churn": True,
                 "start": False}


def _check_step(previous: SubscriptionEvent | None, event: SubscriptionEvent) -> None:
    active = previous is not None and previous.kind != "churn"
    if active != _NEEDS_ACTIVE[event.kind]:
        state = "an active" if active else "no active"
        raise ValueError(f"{event.event_id}: a {event.kind} with {state} subscription")
    if previous is not None and previous.at == event.at:
        raise ValueError(f"{event.event_id}: two events of {event.account_id} at one time")
    if event.kind not in {"expansion", "contraction"} or None in (previous.mrr_minor,
                                                                    event.mrr_minor):
        return
    if (event.mrr_minor > previous.mrr_minor) != (event.kind == "expansion"):
        raise ValueError(f"{event.event_id}: an expansion raises the MRR, a contraction "
                         "lowers it")


@dataclass(frozen=True, slots=True)
class SubscriptionFacts:
    """Lifecycle events of one owner's subscriptions, checked per account."""

    source: SourceRef
    owner_id: str
    events: tuple[SubscriptionEvent, ...]

    def __post_init__(self) -> None:
        ids = [event.event_id for event in self.events]
        if len(set(ids)) != len(ids):
            raise ValueError("a subscription event is supplied more than once")
        others = sorted({event.owner_id for event in self.events} - {self.owner_id})
        if others:
            raise ValueError(f"events of another owner than {self.owner_id}: {others}")
        for account_id in self.accounts:
            previous = None
            for event in self.timeline(account_id):
                _check_step(previous, event)
                previous = event

    @property
    def accounts(self) -> tuple[str, ...]:
        return tuple(sorted({event.account_id for event in self.events}))

    def timeline(self, account_id: str) -> tuple[SubscriptionEvent, ...]:
        return tuple(sorted((event for event in self.events if event.account_id == account_id),
                            key=lambda event: (event.at, event.event_id)))


def _segments(timeline: tuple[SubscriptionEvent, ...]):
    """Each event with the time its MRR lasted: until the next event (``None``: still)."""
    return zip(timeline, (*(event.at for event in timeline[1:]), None), strict=True)


def accrued_minor(timeline: tuple[SubscriptionEvent, ...], window: Window) -> Fraction:
    """Recurring revenue of one account accrued inside ``window``, in minor units."""
    total = Fraction(0)
    for event, end in _segments(timeline):
        overlap = window.overlap(event.at, end)
        if not overlap:
            continue
        if event.mrr_minor is None:
            raise NotCalculable(f"{event.event_id}: MRR is missing ({event.reason}); a "
                                "missing price is never 0")
        total += event.mrr_minor * as_fraction(overlap)
    return total / _MONTH


def active_months(timeline: tuple[SubscriptionEvent, ...], window: Window) -> Fraction:
    """Months inside ``window`` during which the account was subscribed."""
    return sum((as_fraction(window.overlap(event.at, end)) for event, end in _segments(timeline)
                if event.kind != "churn"), Fraction(0)) / _MONTH


def churns(timeline: tuple[SubscriptionEvent, ...], window: Window) -> int:
    return sum(1 for event in timeline if event.kind == "churn" and window.contains(event.at))


def subscribed_before(timeline: tuple[SubscriptionEvent, ...], at: datetime
                      ) -> SubscriptionEvent | None:
    """The event that set the account's active subscription just before ``at``, if any."""
    earlier = [event for event in timeline if event.at < at]
    if not earlier or earlier[-1].kind == "churn":
        return None
    return earlier[-1]


@dataclass(frozen=True, slots=True)
class CostOfRevenue:
    """Cost of revenue of one account (``account_id``) or of the owner (``None``) for a period."""

    cost_id: str
    account_id: str | None
    window: Window
    basis: CostBasis
    currency: str
    amount_minor: int | None
    owner_id: str
    source: SourceRef
    reason: str = ""

    def __post_init__(self) -> None:
        _require_text(self.currency, "a currency", self.cost_id)
        _require_text(self.owner_id, "an owner", self.cost_id)
        if (self.amount_minor is None) != bool(self.reason):
            raise ValueError(f"{self.cost_id}: a cost has an amount or a reason it is missing")
        if self.amount_minor is not None and self.amount_minor < 0:
            raise ValueError(f"{self.cost_id}: a cost of revenue is not negative")


def pooled_by_period(items: tuple[CostOfRevenue, ...]) -> dict[Window, list[CostOfRevenue]]:
    by_period: dict[Window, list[CostOfRevenue]] = defaultdict(list)
    for item in items:
        by_period[item.window].append(item)
    return by_period


def _published(report: Any, metric_id: str, key: StatementKey) -> int | str:
    """The published value of one report figure, or why there is none."""
    try:
        figure = report.value(metric_id, key)
    except KeyError:
        return f"no {key.currency} statement of {key.owner_id} for {key.period}"
    if figure.status is not FigureStatus.PUBLISHED:
        return f"{metric_id} is {figure.status.value}: {figure.reason}"
    return int(figure.value)


def cost_of_revenue_from_report(report: Any, *, owner_id: str, period: str, currency: str,
                                value_status: ValueStatus = ValueStatus.OBSERVED
                                ) -> CostOfRevenue:
    """Cost of goods sold of the owner's statement for one ``YYYY-MM`` period, as a pool.

    Read from the #740 report as ``finance.revenue - finance.gross_profit`` (both
    accrual); a figure that is not published leaves the amount missing, never 0.
    """
    evidence = (EvidenceClass.OBSERVED if value_status is ValueStatus.OBSERVED
                else EvidenceClass.ASSUMED)
    window = Window.month(period)
    ref = SourceRef("accounting", f"{owner_id}:{period}", evidence, window.end,
                    "cost of goods sold from postings (#739, #740) of a closed period")
    key = StatementKey(owner_id, period, currency, value_status, None)
    revenue = _published(report, "finance.revenue", key)
    gross = _published(report, "finance.gross_profit", key)
    cost_id = f"accounting:{owner_id}:{period}:cost_of_goods_sold"
    missing = next((value for value in (revenue, gross) if isinstance(value, str)), "")
    if missing:
        return CostOfRevenue(cost_id, None, window, "accrual", currency, None, owner_id, ref,
                             missing)
    return CostOfRevenue(cost_id, None, window, "accrual", currency, revenue - gross, owner_id,
                         ref)
