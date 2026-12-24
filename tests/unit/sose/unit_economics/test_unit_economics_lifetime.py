"""Observed and projected LTV and margin payback from a subscription source (#963).

Synthetic sources only: no SOSE domain persists a priced subscription of the sales
accounts yet. Time is counted in :data:`AVERAGE_MONTH` from ``T`` so that each
accrual is a whole number of months. The fixture is asymmetric: dropping churned
accounts (survivorship), counting a non-cohort account, ignoring cost of revenue or
projecting into the observed value each give a different number from the pinned one.
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime, timedelta
from fractions import Fraction

import pytest

from sose.organizational.model_spec import EvidenceClass
from sose.unit_economics import (
    Account,
    AcquisitionCost,
    Contract,
    CostOfRevenue,
    CustomerFacts,
    Derivability,
    SourceRef,
    Status,
    SubscriptionEvent,
    SubscriptionFacts,
    Window,
    measure_unit_economics,
)
from sose.unit_economics.subscriptions import AVERAGE_MONTH, cost_of_revenue_from_report

M = AVERAGE_MONTH
T = datetime(2026, 1, 1, tzinfo=UTC)
WINDOW = Window(T, T + M)
HORIZON_END = T + 3 * M
FAR = T + 12 * M
SALES = SourceRef("sales_pipeline", "sales-1", EvidenceClass.OBSERVED, FAR)
MARKETING = SourceRef("marketing_funnel", "mkt-1", EvidenceClass.ASSUMED, FAR)
SALES_COST = SourceRef("sales_costs", "team-1", EvidenceClass.OBSERVED, FAR)
SUBS = SourceRef("billing", "subs-1", EvidenceClass.OBSERVED, FAR)
COR = SourceRef("cost_of_revenue", "cor-1", EvidenceClass.OBSERVED, FAR)
OWNER = "org-1"
PERIODS = tuple(Window(T + index * M, T + (index + 1) * M) for index in range(3))


def _new(cid: str, signed_at: datetime) -> Contract:
    return Contract(cid, "new_business", "USD", 12_000, 12, signed_at)


# a and c are acquired in the window; b was a customer before it.
CUSTOMERS = CustomerFacts(SALES, (
    Account("a", (_new("a1", T),)),
    Account("b", (_new("b1", T - timedelta(days=10)),)),
    Account("c", (_new("c1", T + M / 2),)),
))


def _event(event_id, account, kind, at, mrr, *, currency="USD", owner=OWNER, reason=""):
    return SubscriptionEvent(event_id, account, kind, at, mrr, currency, owner, SUBS, reason)


EVENTS = (
    # a: 1000, expands to 1500, contracts to 1200, still subscribed at the horizon end.
    _event("a-start", "a", "start", T, 1_000),
    _event("a-up", "a", "expansion", T + M, 1_500),
    _event("a-down", "a", "contraction", T + 2 * M, 1_200),
    # b: not in the cohort, but takes a share of a pooled cost.
    _event("b-start", "b", "start", T - M, 2_000),
    # c: half a month at 600, renews at 600, churns at the start of the third month.
    _event("c-start", "c", "start", T + M / 2, 600),
    _event("c-renew", "c", "renewal", T + M, 600),
    _event("c-churn", "c", "churn", T + 2 * M, 0),
)
SUBSCRIPTIONS = SubscriptionFacts(SUBS, OWNER, EVENTS)


def _cor(cost_id, account, period, amount, *, basis="accrual", currency="USD", owner=OWNER,
         reason=""):
    return CostOfRevenue(cost_id, account, PERIODS[period], basis, currency, amount, owner, COR,
                         reason)


DIRECT = (
    *(_cor(f"a-{index}", "a", index, 300) for index in range(3)),
    _cor("c-0", "c", 0, 100), _cor("c-1", "c", 1, 150),
    _cor("c-2", "c", 2, 0),  # a recorded genuine 0, not a gap
    *(_cor(f"b-{index}", "b", index, 500) for index in range(3)),
)
POOL = (_cor("pool-0", None, 0, 1_100), _cor("pool-1", None, 1, 1_000),
        _cor("pool-2", None, 2, 800))
FULL_CAC = (AcquisitionCost("campaign", "marketing", "USD", Fraction(3_000), WINDOW, MARKETING),
            AcquisitionCost("team", "sales", "USD", Fraction(1_000), WINDOW, SALES_COST))

REVENUE = Fraction(1_000 + 1_500 + 1_200 + 300 + 600)  # cohort: a 3700, c 900
COST = Fraction(900 + 250)
LTV = (REVENUE - COST) / 2


def _measure(*, costs=FULL_CAC, customers=CUSTOMERS, subscriptions=SUBSCRIPTIONS,
             cost_of_revenue=DIRECT, horizon_end=HORIZON_END):
    return measure_unit_economics(WINDOW, costs=costs, customers=customers,
                                  horizon_end=horizon_end, subscriptions=subscriptions,
                                  cost_of_revenue=cost_of_revenue)


def test_observed_ltv_is_cohort_margin_to_the_horizon_per_acquired_account() -> None:
    result = _measure()["finance.ltv"]
    assert (result.status, result.value) == (Status.VALUE, Fraction(1_725))
    assert result.value == LTV
    assert result.value != (3_700 - 900)  # survivors only
    assert result.value != REVENUE / 2  # cost of revenue ignored
    assert result.value != (REVENUE + 6_000 - COST - 1_500) / 3  # b counted
    assert result.derivability is Derivability.DERIVED
    assert result.evidence is EvidenceClass.INFERABLE
    assert result.window == Window(T, HORIZON_END)
    assert (result.currency, result.population) == ("USD", 2)
    assert result.coverage == {"acquisition_cohort": 2, "subscription_events": 6,
                               "churned_in_horizon": 1, "subscribed_at_horizon_end": 1,
                               "cost_items": 6, "pooled_cost_items": 0}
    assert "nothing is projected" in result.reason
    assert {ref.domain for ref in result.sources} == {"sales_pipeline", "billing",
                                                      "cost_of_revenue"}


def test_projected_ltv_is_a_separate_assumed_proxy_never_observed() -> None:
    results = _measure()
    projected = results["finance.ltv_projected"]
    # Exposure a 3 + c 1.5 months, one churn: 2/9 a month; gross margin 3/4.
    tail = 1_200 * Fraction(3, 4) / Fraction(2, 9)
    assert projected.value == (REVENUE - COST + tail) / 2 == Fraction(3_750)
    assert projected.value != results["finance.ltv"].value
    assert projected.derivability is Derivability.PROXY
    assert projected.evidence is EvidenceClass.ASSUMED
    assert "never observed" in projected.reason


def test_margin_payback_and_ratio_are_derived_with_full_cac() -> None:
    results = _measure()
    cac = results["finance.cac"]
    assert (cac.value, cac.derivability) == (Fraction(2_000), Derivability.DERIVED)
    payback = results["finance.cac_payback_months"]
    assert payback.value == Fraction(2_000) / (Fraction(1_600, 2) * Fraction(3, 4))
    assert payback.derivability is Derivability.DERIVED
    assert payback.value != Fraction(2_000) / Fraction(800)  # revenue, not margin
    ratio = results["finance.ltv_cac_ratio"]
    assert (ratio.value, ratio.derivability) == (LTV / 2_000, Derivability.DERIVED)


def test_marketing_only_cac_keeps_payback_and_ratio_proxies() -> None:
    results = _measure(costs=FULL_CAC[:1])
    assert results["finance.ltv"].derivability is Derivability.DERIVED
    payback = results["finance.cac_payback_months"]
    assert payback.value == Fraction(1_500) / 600
    assert payback.derivability is Derivability.PROXY and "CAC is a proxy" in payback.reason
    assert results["finance.ltv_cac_ratio"].derivability is Derivability.PROXY


def test_a_period_pool_is_allocated_by_revenue_share_and_is_a_proxy() -> None:
    result = _measure(cost_of_revenue=POOL)["finance.ltv"]
    allocated = (Fraction(1_100 * 1_300, 3_300) + Fraction(1_000 * 2_100, 4_100)
                 + Fraction(800 * 1_200, 3_200))
    assert result.value == (REVENUE - allocated) / 2
    assert result.derivability is Derivability.PROXY and "allocated" in result.reason
    assert result.coverage["pooled_cost_items"] == 3


def test_without_a_subscription_source_ltv_stays_the_bookings_proxy() -> None:
    results = _measure(subscriptions=None, cost_of_revenue=())
    assert results["finance.ltv"].value == Fraction(12_000)
    assert results["finance.ltv"].derivability is Derivability.PROXY
    projected = results["finance.ltv_projected"]
    assert projected.status is Status.NOT_CALCULABLE
    assert projected.derivability is Derivability.PROXY  # a projection, never derived
    assert "no subscription lifecycle source" in projected.reason


def _reason(**kwargs) -> str:
    result = _measure(**kwargs)["finance.ltv"]
    assert (result.status, result.value) == (Status.NOT_CALCULABLE, None)
    return result.reason


@pytest.mark.parametrize(("cost_of_revenue", "message"), [
    ((), "never 0"),
    ((DIRECT[0], DIRECT[1], DIRECT[3], DIRECT[4]), "tile the horizon"),
    ((*DIRECT[:5], _cor("c-2", "c", 2, None, reason="invoice lost")), "invoice lost"),
    ((*DIRECT, _cor("x", "a", 0, 1, basis="cash")), "cash-basis"),
    ((*DIRECT, _cor("x", "a", 0, 1, owner="org-2")), "another owner"),
    ((*DIRECT, DIRECT[0]), "more than once"),
    ((*DIRECT, _cor("x", "a", 0, 1, currency="EUR")), "more than one currency"),
    ((*DIRECT, POOL[0]), "both per account and as a pool"),
    ((*DIRECT[:6], CostOfRevenue("q", "a", Window(T + 2 * M, T + 4 * M), "accrual", "USD", 1,
                                 OWNER, COR)), "tile the horizon"),
])
def test_cost_of_revenue_problems_are_not_calculable(cost_of_revenue, message) -> None:
    assert message in _reason(cost_of_revenue=cost_of_revenue)


def test_a_cohort_account_without_a_subscription_is_not_calculable() -> None:
    subscriptions = SubscriptionFacts(SUBS, OWNER, EVENTS[:4])
    assert "same accounts" in _reason(subscriptions=subscriptions)


def test_a_missing_price_is_never_zero() -> None:
    events = (*EVENTS[:4], _event("c-start", "c", "start", T + M / 2, None, reason="no price"),
              *EVENTS[5:])
    assert "no price" in _reason(subscriptions=SubscriptionFacts(SUBS, OWNER, events))


def test_a_source_not_observed_through_the_horizon_is_not_calculable() -> None:
    short = dataclasses.replace(SUBS, observed_until=HORIZON_END - timedelta(seconds=1))
    events = tuple(dataclasses.replace(event, source=short) for event in EVENTS)
    assert "not observed until" in _reason(subscriptions=SubscriptionFacts(short, OWNER, events))


def test_no_churn_leaves_the_projection_undefined_and_the_observation_intact() -> None:
    events = EVENTS[:6]
    cost = (*DIRECT[:5], _cor("c-2", "c", 2, 50))
    results = _measure(subscriptions=SubscriptionFacts(SUBS, OWNER, events),
                       cost_of_revenue=cost)
    assert results["finance.ltv"].status is Status.VALUE
    projected = results["finance.ltv_projected"]
    assert projected.status is Status.UNDEFINED and "no churn" in projected.reason


def test_an_empty_cohort_is_undefined_for_every_subscription_metric() -> None:
    customers = CustomerFacts(SALES, (CUSTOMERS.accounts[1],))
    results = _measure(customers=customers)
    for metric_id in ("finance.ltv", "finance.ltv_projected", "finance.cac_payback_months",
                      "finance.ltv_cac_ratio"):
        assert results[metric_id].status is Status.UNDEFINED, metric_id


def test_zero_revenue_makes_margin_metrics_undefined() -> None:
    events = (_event("a-start", "a", "start", HORIZON_END, 1_000), *EVENTS[3:])
    customers = CustomerFacts(SALES, (CUSTOMERS.accounts[0],))
    cost = tuple(_cor(f"a-{index}", "a", index, 0) for index in range(3))
    results = _measure(customers=customers, cost_of_revenue=cost,
                       subscriptions=SubscriptionFacts(SUBS, OWNER, events))
    assert results["finance.ltv"].value == 0  # a genuine 0: subscribed after the horizon
    for metric_id in ("finance.ltv_projected", "finance.cac_payback_months"):
        assert results[metric_id].status is Status.UNDEFINED, metric_id


def test_a_pool_without_revenue_to_allocate_to() -> None:
    events = (_event("a-start", "a", "start", T + M, 1_000),)
    customers = CustomerFacts(SALES, (CUSTOMERS.accounts[0],))
    pools = (_cor("p0", None, 0, 0), _cor("p1", None, 1, 10), _cor("p2", None, 2, 10))
    result = _measure(customers=customers, cost_of_revenue=pools,
                      subscriptions=SubscriptionFacts(SUBS, OWNER, events))["finance.ltv"]
    assert result.value == Fraction(2_000 - 20)
    pools = (_cor("p0", None, 0, 5), *pools[1:])
    assert "without recurring revenue" in _reason(
        customers=customers, cost_of_revenue=pools,
        subscriptions=SubscriptionFacts(SUBS, OWNER, events))


def test_a_missing_acquiring_price_is_not_calculable_for_payback() -> None:
    events = (_event("a-old", "a", "start", T - 2 * M, None, reason="legacy"),
              _event("a-renew", "a", "renewal", T - M, 1_000), *EVENTS[3:])
    customers = CustomerFacts(SALES, (CUSTOMERS.accounts[0],))
    cost = tuple(_cor(f"a-{index}", "a", index, 0) for index in range(3))
    results = _measure(customers=customers, cost_of_revenue=cost,
                       subscriptions=SubscriptionFacts(SUBS, OWNER, events))
    assert results["finance.ltv"].value == 3_000
    payback = results["finance.cac_payback_months"]
    assert payback.status is Status.NOT_CALCULABLE and "a-old" in payback.reason


@pytest.mark.parametrize(("events", "message"), [
    ((_event("x", "a", "renewal", T, 1),), "no active subscription"),
    ((_event("x", "a", "start", T, 1), _event("y", "a", "start", T + M, 1)),
     "an active subscription"),
    ((_event("x", "a", "start", T, 5), _event("y", "a", "expansion", T + M, 4)), "raises"),
    ((_event("x", "a", "start", T, 5), _event("y", "a", "contraction", T + M, 6)), "raises"),
    ((_event("x", "a", "start", T, 5), _event("y", "a", "churn", T, 0)), "one time"),
    ((_event("x", "a", "start", T, 5), _event("x", "b", "start", T, 5)), "more than once"),
    ((_event("x", "a", "start", T, 5, owner="org-2"),), "another owner"),
])
def test_a_lifecycle_out_of_order_is_rejected(events, message) -> None:
    with pytest.raises(ValueError, match=message):
        SubscriptionFacts(SUBS, OWNER, events)


def test_an_unknown_change_in_price_is_allowed_without_comparison() -> None:
    events = (_event("x", "a", "start", T, None, reason="unpriced"),
              _event("y", "a", "expansion", T + M, 4), _event("z", "a", "churn", T + 2 * M, 0),
              _event("w", "a", "start", T + 3 * M, 7))
    assert SubscriptionFacts(SUBS, OWNER, events).accounts == ("a",)


@pytest.mark.parametrize(("kwargs", "message"), [
    ({"currency": ""}, "currency is required"),
    ({"owner": ""}, "owner is required"),
    ({"mrr": None}, "reason it is missing"),
    ({"kind": "churn"}, "only a churn"),
    ({"mrr": 0}, "only a churn"),
    ({"mrr": -1}, "not negative"),
    ({"at": datetime(2026, 1, 1)}, "timezone-aware"),
])
def test_an_event_is_validated(kwargs, message) -> None:
    fields = {"event_id": "e", "account": "a", "kind": "start", "at": T, "mrr": 5, **kwargs}
    with pytest.raises(ValueError, match=message):
        _event(fields.pop("event_id"), fields.pop("account"), fields.pop("kind"),
               fields.pop("at"), fields.pop("mrr"), **fields)


@pytest.mark.parametrize(("kwargs", "message"), [
    ({"currency": ""}, "currency is required"),
    ({"owner": ""}, "owner is required"),
    ({"amount": None}, "reason it is missing"),
    ({"amount": -1}, "not negative"),
])
def test_a_cost_of_revenue_is_validated(kwargs, message) -> None:
    amount = kwargs.pop("amount", 1)
    with pytest.raises(ValueError, match=message):
        _cor("x", "a", 0, amount, **kwargs)


def test_cost_of_revenue_comes_from_the_financial_report() -> None:
    from sose.accounting import FigureStatus, ValueStatus, financial_report
    from tests.support.financial_books import BOOKS_MAPPING, CLOSED, ledger_of, september

    effects = september()
    report = financial_report(ledger_of(effects), effects, BOOKS_MAPPING, CLOSED)
    cost = cost_of_revenue_from_report(report, owner_id=OWNER, period="2026-09", currency="USD")
    assert (cost.account_id, cost.basis, cost.amount_minor, cost.window) == (
        None, "accrual", 40_000, Window.month("2026-09"))
    assert cost.source.domain == "accounting" and cost.owner_id == OWNER
    missing = cost_of_revenue_from_report(report, owner_id="org-2", period="2026-09",
                                          currency="USD")
    assert missing.amount_minor is None and "org-2" in missing.reason
    open_period = financial_report(ledger_of(effects), effects, BOOKS_MAPPING,
                                   {"2026-09": "open"})
    withheld = cost_of_revenue_from_report(open_period, owner_id=OWNER, period="2026-09",
                                           currency="USD")
    assert withheld.amount_minor is None and FigureStatus.WITHHELD.value in withheld.reason
    assumed = cost_of_revenue_from_report(report, owner_id=OWNER, period="2026-09",
                                          currency="USD", value_status=ValueStatus.ASSUMED)
    assert assumed.source.evidence is EvidenceClass.ASSUMED


def test_ltv_and_cac_of_different_cohorts_are_not_combined() -> None:
    from sose.unit_economics.lifetime import ltv_cac_ratio

    results = _measure()
    other = dataclasses.replace(results["finance.cac"], population=3)
    result = ltv_cac_ratio(WINDOW, results["finance.ltv"], other)
    assert result.status is Status.NOT_CALCULABLE and "different cohorts" in result.reason


@pytest.mark.parametrize("dropped", [{"c-1"}, {"c-0", "c-1", "c-2"}])
def test_a_cohort_account_without_a_cost_in_a_period_is_not_calculable(dropped) -> None:
    cost = tuple(item for item in DIRECT if item.cost_id not in dropped)
    reason = _reason(cost_of_revenue=cost)
    assert "never 0" in reason
    for item in DIRECT:
        if item.cost_id in dropped:
            assert f"c@{item.window.start.isoformat()}" in reason


def _with_b_in(currency: str) -> SubscriptionFacts:
    events = tuple(dataclasses.replace(event, currency=currency) if event.account_id == "b"
                   else event for event in EVENTS)
    return SubscriptionFacts(SUBS, OWNER, events)


def test_a_pool_allocated_over_another_currency_is_not_calculable() -> None:
    reason = _reason(subscriptions=_with_b_in("EUR"), cost_of_revenue=POOL)
    assert "allocation base" in reason and "more than one currency" in reason


def test_accounts_and_costs_outside_the_cohort_do_not_block_direct_costs() -> None:
    cost = (*DIRECT, _cor("b-eur", "b", 0, 7, currency="EUR"))
    results = _measure(subscriptions=_with_b_in("EUR"), cost_of_revenue=cost)
    assert results["finance.ltv"].value == LTV


def test_payback_refuses_a_cac_of_another_cohort() -> None:
    from sose.unit_economics.acquisition import AcquisitionInputs
    from sose.unit_economics.lifetime import LifetimeInputs, cac_payback

    results = _measure()
    inputs = LifetimeInputs(AcquisitionInputs(FULL_CAC, CUSTOMERS, HORIZON_END), SUBSCRIPTIONS,
                            DIRECT)
    for other in (dataclasses.replace(results["finance.cac"], population=3),
                  dataclasses.replace(results["finance.cac"], window=Window(T, T + 2 * M))):
        result = cac_payback(inputs, WINDOW, other)
        assert result.status is Status.NOT_CALCULABLE and "different cohorts" in result.reason
