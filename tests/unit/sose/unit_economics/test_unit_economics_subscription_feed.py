"""Observed LTV and margin payback fed by a real sales_pipeline run (#963).

The run turns on the opt-in subscription lifecycle with 1-month terms, so three
months of logical time show every kind of event: account-a starts, expands, renews
and contracts; account-c starts and churns. The expected values are computed here
from the pinned event table, independently of ``lifetime.py``. Cost of revenue is
never zero-filled: without it the margin metrics are not calculable; a period pool
of the #740 report is allocated (proxy); cost per account makes them derived.
"""

from __future__ import annotations

from datetime import UTC, datetime
from fractions import Fraction

import pytest

from sose.accounting import financial_report
from sose.backends.simpy import SimPyBackend
from sose.examples.catalog import metric_domain_catalog
from sose.examples.sales_pipeline import identity
from sose.examples.sales_pipeline.config import DEFAULT_CASES
from sose.jobs.runner import SimulationJob
from sose.organizational.model_spec import EvidenceClass
from sose.persistence.memory import MemoryPersistence
from sose.unit_economics import (
    AcquisitionCost,
    CostOfRevenue,
    Derivability,
    SourceRef,
    Status,
    Window,
    measure_unit_economics,
)
from sose.unit_economics.facts import as_fraction
from sose.unit_economics.sources import (
    cost_of_revenue_by_month,
    sales_customers,
    sales_subscriptions,
)
from sose.unit_economics.subscriptions import AVERAGE_MONTH
from tests.support.financial_books import BOOKS_MAPPING, books_effect, ledger_of

JOB, OWNER = "ue-sales", "org-1"
START = datetime(2026, 1, 1, tzinfo=UTC)
WINDOW = Window(START, datetime(2026, 2, 1, tzinfo=UTC))
HORIZON_END = datetime(2026, 4, 1, tzinfo=UTC)
TICKS = 90  # observed through 1 April
FAR = datetime(2027, 1, 1, tzinfo=UTC)
CONFIG = {
    "start_at": START.isoformat(),
    "cases": [{**case.model_dump(mode="json"), "term_months": 1} for case in DEFAULT_CASES],
    "subscriptions": {"owner": OWNER, "churn_probability": 0.2,
                      "contraction_probability": 0.45},
}
A, C = identity.account_id(JOB, "account-a"), identity.account_id(JOB, "account-c")


def _at(month: int, day: int) -> datetime:
    return datetime(2026, month, day, tzinfo=UTC)


# Term decisions happen at the first daily tick after each exact term end.
TIMELINE = {
    A: [("start", _at(1, 15), 4_050_000), ("expansion", _at(1, 25), 5_550_000),
        ("renewal", _at(2, 15), 5_550_000), ("contraction", _at(3, 17), 4_440_000)],
    C: [("start", _at(1, 25), 1_900_000), ("churn", _at(2, 25), 0)],
}
COSTS = (  # USD minor units per month: January, February, March
    (A, (1_000_000, 1_200_000, 900_000)),
    (C, (200_000, 100_000, 0)),  # c churned in February: March is a recorded, genuine 0
)
MONTHS = ("2026-01", "2026-02", "2026-03")
COR = SourceRef("cost_of_revenue", "billing-1", EvidenceClass.OBSERVED, FAR)
ACQUISITION = (
    AcquisitionCost("mkt", "marketing", "USD", Fraction(100_000), WINDOW,
                    SourceRef("marketing_funnel", "mkt-1", EvidenceClass.OBSERVED, FAR)),
    AcquisitionCost("sales", "sales", "USD", Fraction(50_000), WINDOW,
                    SourceRef("sales_costs", "team-1", EvidenceClass.OBSERVED, FAR)),
)


def _accrued(events: list[tuple[str, datetime, int]]) -> Fraction:
    ends = [at for _, at, _ in events[1:]] + [HORIZON_END]
    return sum((mrr * as_fraction(end - at) for (_, at, mrr), end in zip(events, ends,
                                                                        strict=True)),
               Fraction(0)) / as_fraction(AVERAGE_MONTH)


REVENUE = _accrued(TIMELINE[A]) + _accrued(TIMELINE[C])
DIRECT_COST = sum(sum(amounts) for _, amounts in COSTS)


@pytest.fixture(scope="module")
def store():
    persistence = MemoryPersistence()
    job = SimulationJob(job_id=JOB, definition=metric_domain_catalog().get("sales_pipeline"),
                        persistence=persistence,
                        backend_factory=lambda at: SimPyBackend(origin=at))
    job.initialize(CONFIG)
    for index in range(TICKS):
        job.run_tick(trigger_id=f"ue-subs-{index}")
    return persistence


def _direct(basis: str = "accrual") -> tuple[CostOfRevenue, ...]:
    return tuple(CostOfRevenue(f"cor:{account}:{month}", account, Window.month(month), basis,
                               "USD", amount, OWNER, COR)
                 for account, amounts in COSTS for month, amount in zip(MONTHS, amounts,
                                                                        strict=True))


def _report(closed: tuple[str, ...] = MONTHS):
    effects = []
    for index, period in enumerate(MONTHS, start=1):
        at = _at(index, 3)
        effects += [books_effect("sale", "invoice", 10_000_000, f"s{index}", period=period,
                                 occurred_at=at),
                    books_effect("shipment", "cost", 3_000_000, f"c{index}", period=period,
                                 occurred_at=at)]
    return financial_report(ledger_of(effects), effects, BOOKS_MAPPING,
                            {month: "closed" if month in closed else "open"
                             for month in MONTHS})


def _measure(store, cost_of_revenue=()):
    return measure_unit_economics(
        WINDOW, costs=ACQUISITION, customers=sales_customers(store, JOB),
        horizon_end=HORIZON_END, subscriptions=sales_subscriptions(store, JOB),
        cost_of_revenue=cost_of_revenue)


def test_the_feed_is_the_recorded_lifecycle_of_the_cohort_accounts(store) -> None:
    facts = sales_subscriptions(store, JOB)
    assert facts.owner_id == OWNER and facts.accounts == tuple(sorted((A, C)))
    assert facts.source.domain == "sales_pipeline" and facts.source.source_id == JOB
    assert facts.source.observed_until >= HORIZON_END
    for account, expected in TIMELINE.items():
        found = [(event.kind, event.at, event.mrr_minor) for event in facts.timeline(account)
                 if event.at < HORIZON_END]
        assert found == expected
    acquired = {account.account_id for account in sales_customers(store, JOB).accounts
                if WINDOW.contains(account.acquired_at)}
    assert acquired == {A, C}


def test_without_cost_of_revenue_the_margin_metrics_are_not_calculable(store) -> None:
    results = _measure(store)
    for metric_id in ("finance.ltv", "finance.ltv_projected", "finance.cac_payback_months",
                      "finance.ltv_cac_ratio"):
        assert results[metric_id].status is Status.NOT_CALCULABLE, metric_id
        assert results[metric_id].value is None
    assert "never 0" in results["finance.ltv"].reason
    assert results["finance.cac"].derivability is Derivability.DERIVED


def test_cost_per_account_makes_ltv_and_payback_derived(store) -> None:
    results = _measure(store, _direct())
    ltv = results["finance.ltv"]
    margin = REVENUE - DIRECT_COST
    assert (ltv.status, ltv.derivability, ltv.value) == (
        Status.VALUE, Derivability.DERIVED, margin / 2)
    assert ltv.coverage == {"acquisition_cohort": 2, "subscription_events": 6,
                            "churned_in_horizon": 1, "subscribed_at_horizon_end": 1,
                            "cost_items": 6, "pooled_cost_items": 0}
    payback = results["finance.cac_payback_months"]
    acquiring = Fraction(4_050_000 + 1_900_000, 2)
    assert payback.derivability is Derivability.DERIVED
    assert payback.value == Fraction(75_000) / (acquiring * margin / REVENUE)
    ratio = results["finance.ltv_cac_ratio"]
    assert (ratio.derivability, ratio.value) == (Derivability.DERIVED, margin / 2 / 75_000)


def test_projected_ltv_is_never_reported_as_observed(store) -> None:
    results = _measure(store, _direct())
    observed, projected = results["finance.ltv"], results["finance.ltv_projected"]
    assert projected.derivability is Derivability.PROXY
    assert projected.evidence is EvidenceClass.ASSUMED
    assert "never observed" in projected.reason and "nothing is projected" in observed.reason
    assert projected.value > observed.value == (REVENUE - DIRECT_COST) / 2


def test_cash_basis_cost_is_not_netted_against_accrued_revenue(store) -> None:
    result = _measure(store, _direct(basis="cash"))["finance.ltv"]
    assert result.status is Status.NOT_CALCULABLE and "cash-basis" in result.reason


def test_a_report_pool_of_the_same_owner_is_allocated_as_a_proxy(store) -> None:
    pools = cost_of_revenue_by_month(_report(), Window(START, HORIZON_END), owner_id=OWNER,
                                     currency="USD")
    assert [(pool.window, pool.amount_minor, pool.account_id) for pool in pools] == [
        (Window.month(month), 3_000_000, None) for month in MONTHS]
    ltv = _measure(store, pools)["finance.ltv"]
    # Both subscribed accounts are in the cohort, so the cohort carries the whole pool.
    assert (ltv.derivability, ltv.value) == (Derivability.PROXY, (REVENUE - 9_000_000) / 2)
    assert "allocated" in ltv.reason


def test_a_report_without_a_published_month_leaves_cost_missing(store) -> None:
    pools = cost_of_revenue_by_month(_report(closed=MONTHS[:2]), Window(START, HORIZON_END),
                                     owner_id=OWNER, currency="USD")
    assert [pool.amount_minor for pool in pools] == [3_000_000, 3_000_000, None]
    result = _measure(store, pools)["finance.ltv"]
    assert result.status is Status.NOT_CALCULABLE and "missing" in result.reason
    other = cost_of_revenue_by_month(_report(), Window(START, HORIZON_END), owner_id="org-2",
                                     currency="USD")
    assert all(pool.amount_minor is None for pool in other)


def test_a_cost_period_need_only_be_observed_through_its_own_end(store) -> None:
    short = SourceRef("cost_of_revenue", "billing-1", EvidenceClass.OBSERVED, _at(3, 1))
    early = tuple(CostOfRevenue(item.cost_id, item.account_id, item.window, item.basis,
                                item.currency, item.amount_minor, item.owner_id,
                                short if item.window.end <= _at(3, 1) else COR)
                  for item in _direct())
    assert _measure(store, early)["finance.ltv"].status is Status.VALUE
    late = tuple(CostOfRevenue(item.cost_id, item.account_id, item.window, item.basis,
                               item.currency, item.amount_minor, item.owner_id, short)
                 for item in _direct())
    result = _measure(store, late)["finance.ltv"]
    assert result.status is Status.NOT_CALCULABLE and "not observed" in result.reason


def test_an_uneven_contract_accrues_exactly_its_amount_over_its_term() -> None:
    from sose.unit_economics import SubscriptionEvent
    from sose.unit_economics.subscriptions import accrued_minor

    event = SubscriptionEvent("e", "a", "start", START, Fraction(100_001, 12), "USD", OWNER, COR)
    term = Window(START, START + 12 * AVERAGE_MONTH)
    assert accrued_minor((event,), term) == 100_001  # not 8 334 x 12 = 100 008
