"""Observed LTV, projected LTV and margin-based CAC payback from subscriptions (#963).

All read the acquisition cohort of ``acquisition.py`` (the CAC cohort) and a
subscription lifecycle of the *same accounts* (``subscriptions.py``):

- ``finance.ltv`` (observed): accrued recurring revenue minus cost of revenue of the
  cohort in the horizon ``[window start, horizon end)``, per acquired account.
  Nothing beyond the horizon is counted, and every cohort account stays in the
  denominator, churned or not (no survivorship).
- ``finance.ltv_projected``: the observed LTV plus a constant-churn tail for the
  accounts still subscribed at the horizon end. It is a separate metric, always a
  proxy with ``assumed`` evidence, and is never reported as observed.
- ``finance.cac_payback_months``: CAC over the cohort's mean acquiring MRR times the
  observed gross margin of the horizon.
- ``finance.ltv_cac_ratio``: observed LTV over CAC of the same cohort and currency.

Revenue is accrual only, so only accrual cost of revenue is netted against it; cash
cost is refused. The cost periods in the horizon must tile it exactly: a period with
no cost record is missing, not 0. A period pool (no account) is allocated by the
share of the period's accrued recurring revenue, which makes the result a proxy.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from fractions import Fraction

from sose.organizational.model_spec import EvidenceClass

from .acquisition import AcquisitionInputs, cohort
from .acquisition import _horizon as horizon
from .catalog import Derivability
from .facts import CustomerFacts, SourceRef, Window
from .results import (
    NotCalculable,
    Status,
    Undefined,
    UnitEconomicsResult,
    failed,
    ratio,
    require_coverage,
    single_currency,
    weakest,
)
from .subscriptions import (
    CostOfRevenue,
    SubscriptionEvent,
    SubscriptionFacts,
    accrued_minor,
    active_months,
    churns,
    pooled_by_period,
    subscribed_before,
)

OBSERVED = "observed accrual margin to the horizon; nothing is projected"
ALLOCATED = ("cost of revenue of a period pool is allocated by the share of the period's "
             "accrued recurring revenue (assumed: all pooled cost serves subscriptions)")
PROJECTED = ("projected, never observed: observed LTV plus, for accounts subscribed at the "
             "horizon end, MRR x observed gross margin / observed monthly churn rate "
             "(constant churn assumed)")


@dataclass(frozen=True, slots=True)
class LifetimeInputs:
    acquisition: AcquisitionInputs
    subscriptions: SubscriptionFacts | None = None
    cost_of_revenue: tuple[CostOfRevenue, ...] = ()


@dataclass(frozen=True, slots=True)
class CohortMargin:
    """Accrued revenue and attributed cost of revenue of the cohort in the horizon."""

    members: tuple[str, ...]
    revenue: Fraction
    cost: Fraction
    currency: str
    allocated: bool
    coverage: dict[str, int]

    @property
    def margin(self) -> Fraction:
        return self.revenue - self.cost

    @property
    def gross_margin(self) -> Fraction:
        return ratio(self.margin, self.revenue, "the cohort accrued no recurring revenue")


def _fact_refs(inputs: LifetimeInputs) -> tuple[SourceRef, ...]:
    """The customer and subscription sources, which must cover the whole horizon."""
    refs: dict[SourceRef, None] = {}
    if inputs.acquisition.customers is not None:
        refs[inputs.acquisition.customers.source] = None
    if inputs.subscriptions is not None:
        refs[inputs.subscriptions.source] = None
    return tuple(refs)


def _refs(inputs: LifetimeInputs) -> tuple[SourceRef, ...]:
    return tuple(dict.fromkeys([*_fact_refs(inputs),
                                *(item.source for item in inputs.cost_of_revenue)]))


def _require_cost_coverage(items: tuple[CostOfRevenue, ...], span: Window) -> None:
    """A cost is observed through the end of its own period (or of the horizon), not beyond.

    A closed accounting period is observed until its own end (#740); requiring it to
    cover the whole horizon would refuse every multi-period horizon.
    """
    for item in items:
        require_coverage((item.source,), min(item.window.end, span.end))


def _customers(inputs: LifetimeInputs) -> CustomerFacts:
    if inputs.acquisition.customers is None:
        raise NotCalculable("no customer acquisition source: the cohort of the subscription "
                            "accounts is unknown")
    return inputs.acquisition.customers


def _subscriptions(inputs: LifetimeInputs) -> SubscriptionFacts:
    if inputs.subscriptions is None:
        raise NotCalculable("no subscription lifecycle source was supplied: recurring revenue, "
                            "churn and cost of revenue of the cohort are unknown")
    return inputs.subscriptions


def _members(inputs: LifetimeInputs, window: Window) -> tuple[str, ...]:
    members = tuple(account.account_id for account in cohort(_customers(inputs), window))
    if not members:
        raise Undefined("no account was acquired in the window: the cohort is empty")
    return members


def _same_accounts(members: tuple[str, ...], subscriptions: SubscriptionFacts) -> None:
    unknown = sorted(set(members) - set(subscriptions.accounts))
    if unknown:
        raise NotCalculable(f"cohort accounts without a subscription: {unknown}; the sources "
                            "do not describe the same accounts")


def _relevant_costs(inputs: LifetimeInputs, span: Window, owner_id: str
                    ) -> tuple[CostOfRevenue, ...]:
    items = inputs.cost_of_revenue
    if not items:
        raise NotCalculable("no cost of revenue source was supplied; a missing cost is never 0")
    ids = [item.cost_id for item in items]
    if len(set(ids)) != len(ids):
        raise NotCalculable("cost of revenue supplied more than once")
    checks = (
        (lambda item: item.owner_id != owner_id,
         f"cost of revenue of another owner than {owner_id}"),
        (lambda item: item.basis != "accrual",
         "cash-basis cost of revenue cannot be netted against accrued revenue"),
    )
    for broken, message in checks:
        found = sorted(item.cost_id for item in items if broken(item))
        if found:
            raise NotCalculable(f"{message}: {found}")
    return tuple(item for item in items if span.overlap(item.window.start, item.window.end))


def _check_amounts(items: tuple[CostOfRevenue, ...]) -> None:
    missing = [f"{item.cost_id} ({item.reason})" for item in items if item.amount_minor is None]
    if missing:
        raise NotCalculable(f"cost of revenue is missing: {missing}")


def _check_tiling(items: tuple[CostOfRevenue, ...], span: Window) -> None:
    periods = sorted({item.window for item in items}, key=lambda period: period.start)
    edges = [span.start, *(edge for period in periods for edge in (period.start, period.end)),
             span.end]
    if not periods or any(edges[index] != edges[index + 1] for index in range(0, len(edges), 2)):
        raise NotCalculable("the cost of revenue periods do not tile the horizon: a period "
                            "without a cost record is missing, not 0")


def _check_attribution(items: tuple[CostOfRevenue, ...]) -> None:
    mixed = sorted(period.start.isoformat() for period, group in pooled_by_period(items).items()
                   if len({item.account_id is None for item in group}) > 1)
    if mixed:
        raise NotCalculable(f"cost of revenue of the periods starting {mixed} is supplied both "
                            "per account and as a pool")


def _check_members(items: tuple[CostOfRevenue, ...], members: tuple[str, ...]) -> None:
    """Every cohort account has a cost record in every per-account period (a 0 is recorded)."""
    periods = sorted({item.window for item in items if item.account_id is not None},
                     key=lambda period: period.start)
    recorded = {(item.account_id, item.window) for item in items}
    gaps = [f"{member}@{period.start.isoformat()}" for period in periods for member in members
            if (member, period) not in recorded]
    if gaps:
        raise NotCalculable(f"no cost of revenue recorded for cohort account and period {gaps}: "
                            "a missing cost is never 0")


def _check_cost_periods(items: tuple[CostOfRevenue, ...], span: Window,
                        members: tuple[str, ...]) -> None:
    _check_amounts(items)
    _check_tiling(items, span)
    _check_attribution(items)
    _check_members(items, members)


def _used(items: tuple[CostOfRevenue, ...], members: tuple[str, ...]
          ) -> tuple[CostOfRevenue, ...]:
    return tuple(item for item in items if item.account_id is None or item.account_id in members)


def _pool_share(subscriptions: SubscriptionFacts, members: tuple[str, ...],
                item: CostOfRevenue) -> Fraction:
    period, amount = item.window, item.amount_minor
    revenue = {account: accrued_minor(subscriptions.timeline(account), period)
               for account in subscriptions.accounts}
    base = [event.currency for account, value in revenue.items() if value
            for event in subscriptions.timeline(account)]
    single_currency([item.currency, *base], f"pooled cost {item.cost_id} and its allocation base")
    total = sum(revenue.values(), Fraction(0))
    if total == 0:
        if amount:
            raise NotCalculable("pooled cost of revenue in a period without recurring revenue "
                                "to allocate it to")
        return Fraction(0)
    return amount * sum((revenue[account] for account in members), Fraction(0)) / total


def _attributed(subscriptions: SubscriptionFacts, members: tuple[str, ...],
                items: tuple[CostOfRevenue, ...]) -> Fraction:
    direct = sum((item.amount_minor for item in items if item.account_id in members), 0)
    pooled = sum((_pool_share(subscriptions, members, item)
                  for item in items if item.account_id is None), Fraction(0))
    return direct + pooled


def _events_in(timelines: list[tuple[SubscriptionEvent, ...]], span: Window) -> int:
    return sum(1 for timeline in timelines for event in timeline if span.contains(event.at))


def _coverage(subscriptions: SubscriptionFacts, members: tuple[str, ...], span: Window,
              items: tuple[CostOfRevenue, ...]) -> dict[str, int]:
    timelines = [subscriptions.timeline(account) for account in members]
    return {
        "acquisition_cohort": len(members),
        "subscription_events": _events_in(timelines, span),
        "churned_in_horizon": sum(churns(timeline, span) for timeline in timelines),
        "subscribed_at_horizon_end": sum(subscribed_before(timeline, span.end) is not None
                                         for timeline in timelines),
        "cost_items": len(items),
        "pooled_cost_items": sum(item.account_id is None for item in items),
    }


def cohort_margin(inputs: LifetimeInputs, window: Window) -> CohortMargin:
    span = horizon(inputs.acquisition, window)
    members = _members(inputs, window)
    subscriptions = _subscriptions(inputs)
    require_coverage(_fact_refs(inputs), span.end)
    _same_accounts(members, subscriptions)
    relevant = _relevant_costs(inputs, span, subscriptions.owner_id)
    _require_cost_coverage(relevant, span)
    _check_cost_periods(relevant, span, members)
    items = _used(relevant, members)
    events = [event for account in members for event in subscriptions.timeline(account)]
    currency = single_currency([*(event.currency for event in events),
                                *(item.currency for item in items)],
                               "subscriptions and cost of revenue")
    revenue = sum((accrued_minor(subscriptions.timeline(account), span) for account in members),
                  Fraction(0))
    return CohortMargin(members, revenue, _attributed(subscriptions, members, items), currency,
                        any(item.account_id is None for item in items),
                        _coverage(subscriptions, members, span, items))


def _guard(metric_id: str, window: Window, refs: tuple[SourceRef, ...],
           compute: Callable[[], UnitEconomicsResult]) -> UnitEconomicsResult:
    try:
        return compute()
    except (Undefined, NotCalculable) as error:
        return failed(metric_id, window, error, refs)


def _value(result: UnitEconomicsResult) -> Fraction:
    if result.status is not Status.VALUE:
        error = Undefined if result.status is Status.UNDEFINED else NotCalculable
        raise error(f"{result.metric_id} is {result.status.value}: {result.reason}")
    return result.value


def ltv_observed(inputs: LifetimeInputs, window: Window) -> UnitEconomicsResult:
    refs, span = _refs(inputs), horizon(inputs.acquisition, window)

    def compute() -> UnitEconomicsResult:
        found = cohort_margin(inputs, window)
        derivability = Derivability.PROXY if found.allocated else Derivability.DERIVED
        reason = "; ".join([OBSERVED, *([ALLOCATED] if found.allocated else [])])
        return UnitEconomicsResult(
            "finance.ltv", Status.VALUE, found.margin / len(found.members), derivability,
            weakest(refs), span, found.currency, len(found.members), refs, found.coverage,
            reason)

    return _guard("finance.ltv", span, refs, compute)


def _tail(inputs: LifetimeInputs, found: CohortMargin, span: Window) -> Fraction:
    """Projected margin after the horizon of the accounts still subscribed at its end."""
    subscriptions = _subscriptions(inputs)
    timelines = [subscriptions.timeline(account) for account in found.members]
    exposure = sum((active_months(timeline, span) for timeline in timelines), Fraction(0))
    churned = sum(churns(timeline, span) for timeline in timelines)
    if not churned:
        raise Undefined("no churn was observed in the cohort: a constant-churn lifetime "
                        "cannot be projected")
    monthly_churn = ratio(churned, exposure, "the cohort was not subscribed in the horizon")
    ended = (subscribed_before(timeline, span.end) for timeline in timelines)
    mrr = sum(event.mrr_minor for event in ended if event is not None)
    return mrr * found.gross_margin / monthly_churn


def ltv_projected(inputs: LifetimeInputs, window: Window) -> UnitEconomicsResult:
    refs, span = _refs(inputs), horizon(inputs.acquisition, window)

    def compute() -> UnitEconomicsResult:
        found = cohort_margin(inputs, window)
        value = (found.margin + _tail(inputs, found, span)) / len(found.members)
        reason = "; ".join([PROJECTED, *([ALLOCATED] if found.allocated else [])])
        return UnitEconomicsResult(
            "finance.ltv_projected", Status.VALUE, value, Derivability.PROXY,
            EvidenceClass.ASSUMED, span, found.currency, len(found.members), refs, found.coverage, reason)

    return _guard("finance.ltv_projected", span, refs, compute)


def _acquiring_mrr(subscriptions: SubscriptionFacts, members: tuple[str, ...]) -> Fraction:
    starts = [subscriptions.timeline(account)[0] for account in members]
    missing = sorted(event.event_id for event in starts if event.mrr_minor is None)
    if missing:
        raise NotCalculable(f"acquiring MRR is missing: {missing}; a missing price is never 0")
    return Fraction(sum(event.mrr_minor for event in starts), len(members))


def cac_payback(inputs: LifetimeInputs, window: Window,
                cac_result: UnitEconomicsResult) -> UnitEconomicsResult:
    refs = tuple(dict.fromkeys([*cac_result.sources, *_refs(inputs)]))

    def compute() -> UnitEconomicsResult:
        cost = _value(cac_result)
        found = cohort_margin(inputs, window)
        if cac_result.population != len(found.members) or cac_result.window != window:
            raise NotCalculable("CAC and the subscription margin are of different cohorts")
        currency = single_currency((cac_result.currency, found.currency),
                                   "CAC and subscriptions")
        monthly = _acquiring_mrr(_subscriptions(inputs), found.members) * found.gross_margin
        value = ratio(cost, monthly, "the cohort's monthly gross margin is zero")
        caveats = [*(["CAC is a proxy: " + cac_result.reason]
                     if cac_result.derivability is not Derivability.DERIVED else []),
                   *([ALLOCATED] if found.allocated else [])]
        derivability = Derivability.PROXY if caveats else Derivability.DERIVED
        return UnitEconomicsResult(
            "finance.cac_payback_months", Status.VALUE, value, derivability, weakest(refs),
            window, currency, len(found.members), refs, found.coverage,
            "; ".join(["acquiring MRR x observed gross margin of the horizon", *caveats]))

    return _guard("finance.cac_payback_months", window, refs, compute)


def ltv_cac_ratio(window: Window, ltv_result: UnitEconomicsResult,
                  cac_result: UnitEconomicsResult) -> UnitEconomicsResult:
    refs = tuple(dict.fromkeys([*cac_result.sources, *ltv_result.sources]))

    def compute() -> UnitEconomicsResult:
        value, cost = _value(ltv_result), _value(cac_result)
        if (ltv_result.population != cac_result.population
                or ltv_result.window.start != cac_result.window.start):
            raise NotCalculable("LTV and CAC are of different cohorts")
        single_currency((ltv_result.currency, cac_result.currency), "LTV and CAC")
        derived = {ltv_result.derivability, cac_result.derivability} == {Derivability.DERIVED}
        reasons = [item.reason for item in (ltv_result, cac_result)
                   if item.derivability is not Derivability.DERIVED]
        return UnitEconomicsResult(
            "finance.ltv_cac_ratio", Status.VALUE, ratio(value, cost, "CAC is zero"),
            Derivability.DERIVED if derived else Derivability.PROXY, weakest(refs),
            ltv_result.window, None, cac_result.population, refs, dict(ltv_result.coverage),
            "; ".join(["observed LTV over CAC", *reasons]))

    return _guard("finance.ltv_cac_ratio", window, refs, compute)


def measure_lifetime(inputs: LifetimeInputs, window: Window,
                     cac_result: UnitEconomicsResult) -> dict[str, UnitEconomicsResult]:
    """The subscription-based metrics; without a subscription source only the projection."""
    if inputs.subscriptions is None:
        return {"finance.ltv_projected": ltv_projected(inputs, window)}
    ltv_result = ltv_observed(inputs, window)
    results = (ltv_result, ltv_projected(inputs, window),
               cac_payback(inputs, window, cac_result),
               ltv_cac_ratio(window, ltv_result, cac_result))
    return {result.metric_id: result for result in results}

