"""Unit economics from the persisted records of real domain runs (#741).

Sales Pipeline, Workforce and Recruiting and Marketing Funnel run into one memory
store; the adapters read them back and the projector's figures are checked against
each domain's own metrics and against hand-computed values.
"""

from __future__ import annotations

from datetime import timedelta
from fractions import Fraction

import pytest

from sose.accounting import FigureStatus, financial_report
from sose.backends.simpy import SimPyBackend
from sose.examples.catalog import metric_domain_catalog
from sose.examples.marketing_funnel.metrics import read_records, spend_minor
from sose.examples.sales_pipeline import metrics as sales_metrics
from sose.examples.sales_pipeline.history import read_facts
from sose.examples.workforce_recruiting.history import load_history
from sose.examples.workforce_recruiting.metrics import mean_headcount as workforce_mean_headcount
from sose.jobs.runner import SimulationJob
from sose.organizational.model_spec import EvidenceClass
from sose.persistence.memory import MemoryPersistence
from sose.unit_economics import (
    Derivability,
    Status,
    Window,
    cohort,
    mean_fte,
    mean_headcount,
    measure_unit_economics,
)
from sose.unit_economics.sources import (
    bookings_revenue,
    marketing_costs,
    observed_until,
    revenue_from_report,
    sales_customers,
    sales_subscriptions,
    workforce_employees,
)
from tests.support.financial_books import BOOKS_MAPPING, CLOSED, ledger_of, september
from tests.support.unit_economics import MARKETING, SALES, TICKS, WINDOW, WORKFORCE, run_all
from tests.support.unit_economics import job as support_job

DAY = timedelta(days=1)


@pytest.fixture(scope="module")
def store():
    persistence = MemoryPersistence()
    run_all(lambda: persistence)
    return persistence


def _signed_at(store, contract_id):
    return next(event.occurred_at for event in store.events()
                if event.entity_id == contract_id and event.payload.get("trigger") == "sign")


def test_customers_are_accounts_with_a_signed_new_business_contract(store) -> None:
    customers = sales_customers(store, SALES)
    members = cohort(customers, WINDOW)
    assert [account.acquiring_contract.amount_minor for account in members] == [4_050_000,
                                                                                1_900_000]
    for account in members:
        assert account.acquired_at == _signed_at(store, account.acquiring_contract.contract_id)
    # Three won opportunities (one is account-a's expansion), one lost contract never signed.
    assert (customers.won_opportunities, customers.open_opportunities) == (3, 0)
    assert sum(1 for account in customers.accounts if account.acquired_at is None) == 1
    assert customers.source.observed_until == WINDOW.end
    assert customers.source.evidence is EvidenceClass.OBSERVED


def test_marketing_costs_equal_the_domain_spend(store) -> None:
    costs = marketing_costs(store, WINDOW, currency="USD", job_id=MARKETING)
    assert sorted(cost.amount_minor for cost in costs) == [0, 13_500, 960_000]
    total = sum(cost.amount_minor for cost in costs)
    records = read_records(store, start_at=WINDOW.start, observed_until=WINDOW.end)
    assert total == pytest.approx(spend_minor(records))
    assert {cost.source.evidence for cost in costs} == {EvidenceClass.ASSUMED}
    # Launches are recorded at the first daily tick, one day after the start.
    assert marketing_costs(store, Window(WINDOW.start, WINDOW.start + DAY), currency="USD",
                           job_id=MARKETING)[0].amount_minor == 0
    half = Window(WINDOW.start + DAY, WINDOW.start + DAY * 1.5)
    assert sum(cost.amount_minor for cost in marketing_costs(
        store, half, currency="USD", job_id=MARKETING)) == Fraction(41_500, 2)
    assert marketing_costs(MemoryPersistence(), WINDOW, currency="USD", job_id=MARKETING) == ()


def test_workforce_spans_match_the_domain_headcount(store) -> None:
    workforce = workforce_employees(store, WORKFORCE)
    history = load_history(store, owner_id=WORKFORCE)
    assert float(mean_headcount(workforce, WINDOW)) == pytest.approx(
        workforce_mean_headcount(history, WINDOW.start, WINDOW.end))
    assert len(workforce.employees) == 1 and workforce.employees[0].terms == ()
    assert workforce.employees[0].exited_at is None  # leaves after the window
    assert workforce_employees(store, "another-job").source.observed_until is None


CONTRACTED = "ue-contracted"
TERMS = {"weekly_hours": "32", "owner": "hr-system", "provenance": "contract register",
         "weekly_hours_after_role_change": "20"}


@pytest.fixture(scope="module")
def contracted():
    """The canonical workforce run with contract terms (#960) beside the sales run.

    Workforce entity ids are not owner-scoped, so this run has its own store.
    """
    persistence = MemoryPersistence()
    workforce = SimulationJob(job_id=CONTRACTED, persistence=persistence,
                              definition=metric_domain_catalog().get("workforce_recruiting"),
                              backend_factory=lambda at: SimPyBackend(origin=at))
    jobs = ((workforce, {"contract_terms": TERMS}), (support_job(persistence, SALES), {}))
    for item, config in jobs:
        item.initialize(config)
    for index in range(TICKS):
        for item, _ in jobs:
            item.run_tick(trigger_id=f"{item.job_id}-{index}")
    return persistence


def test_contract_terms_give_effective_dated_fte(contracted) -> None:
    workforce = workforce_employees(contracted, CONTRACTED)
    (employee,) = workforce.employees
    first, second = employee.terms
    # 32/40 from the hire, 20/40 from the role change; owner and provenance kept.
    assert (first.effective_from, first.fte) == (employee.hired_at, Fraction(4, 5))
    assert second.fte == Fraction(1, 2) and WINDOW.contains(second.effective_from)
    assert {(term.owner, term.provenance) for term in employee.terms} == {
        ("hr-system", "contract register")}
    # Hired 14 January: 15 days at 4/5 and 1 day at 1/2 of a 25-day window.
    assert mean_headcount(workforce, WINDOW) == Fraction(16, 25)
    assert mean_fte(workforce, WINDOW) == Fraction(25, 2) / 25
    customers = sales_customers(contracted, SALES)
    results = measure_unit_economics(WINDOW, customers=customers, workforce=workforce,
                                     revenue=bookings_revenue(customers, WINDOW, currency="USD"))
    per_fte = results["hr.revenue_per_fte"]
    assert (per_fte.status, per_fte.value) == (Status.VALUE, Fraction(7_450_000 * 2))
    assert per_fte.derivability is Derivability.PROXY  # bookings stand in for revenue
    assert per_fte.coverage == {"employees_in_window": 1, "fte_terms_in_window": 2}
    assert per_fte.value != results["hr.revenue_per_employee"].value


def test_bookings_revenue_equals_sales_bookings(store) -> None:
    customers = sales_customers(store, SALES)
    revenue = bookings_revenue(customers, WINDOW, currency="USD")
    window = sales_metrics.Window(WINDOW.start, WINDOW.end)
    assert revenue.amount_minor == sales_metrics.bookings(read_facts(store, SALES), window)
    assert revenue.amount_minor == 4_050_000 + 1_500_000 + 1_900_000
    euro = bookings_revenue(customers, WINDOW, currency="EUR")
    assert euro.amount_minor is None and "more than one currency" in euro.reason
    quiet = Window(WINDOW.start, WINDOW.start + DAY)
    assert bookings_revenue(customers, quiet, currency="USD").amount_minor == 0


def test_unit_economics_of_the_combined_run(store) -> None:
    customers = sales_customers(store, SALES)
    assert sales_subscriptions(store, SALES) is None  # the feed is opt-in (#963)
    costs = marketing_costs(store, WINDOW, currency="USD", job_id=MARKETING)
    workforce = workforce_employees(store, WORKFORCE)
    results = measure_unit_economics(
        WINDOW, costs=costs, customers=customers, workforce=workforce,
        revenue=bookings_revenue(customers, WINDOW, currency="USD"))
    spend = Fraction(973_500)
    assert results["finance.cac"].value == spend / 2
    assert results["finance.cac"].value != spend / customers.won_opportunities
    assert results["finance.ltv"].value == Fraction(4_050_000 + 1_500_000 + 1_900_000, 2)
    monthly = Fraction(4_050_000 + 1_900_000, 12) / 2
    assert results["finance.cac_payback_months"].value == spend / 2 / monthly
    assert results["finance.ltv_cac_ratio"].value == Fraction(7_450_000, 973_500)
    employed = Fraction((WINDOW.end - workforce.employees[0].hired_at) // DAY, 25)
    per_employee = results["hr.revenue_per_employee"]
    assert per_employee.value == 7_450_000 / employed
    assert per_employee.derivability is Derivability.PROXY
    assert results["hr.revenue_per_fte"].status is Status.NOT_CALCULABLE  # no contract terms
    assert "never taken as 1" in results["hr.revenue_per_fte"].reason
    # The canonical run records no subscription (#963): projected LTV is not calculable,
    # labelled a proxy as every other metric.
    assert results["finance.ltv_projected"].status is Status.NOT_CALCULABLE
    assert {result.derivability for result in results.values()} == {Derivability.PROXY}


def test_a_window_beyond_the_runs_is_not_calculable(store) -> None:
    later = Window(WINDOW.start, WINDOW.end + DAY)
    customers = sales_customers(store, SALES)
    results = measure_unit_economics(
        later, costs=marketing_costs(store, later, currency="USD", job_id=MARKETING),
        customers=customers, workforce=workforce_employees(store, WORKFORCE),
        revenue=bookings_revenue(customers, later, currency="USD"))
    assert {result.status for result in results.values()} == {Status.NOT_CALCULABLE}
    assert observed_until(store, "never-ran") is None


def test_recognized_revenue_comes_from_the_financial_report() -> None:
    effects = september()
    report = financial_report(ledger_of(effects), effects, BOOKS_MAPPING, CLOSED)
    revenue = revenue_from_report(report, owner_id="org-1", period="2026-09", currency="USD")
    assert (revenue.basis, revenue.amount_minor, revenue.window) == (
        "recognized", 100_000, Window.month("2026-09"))
    assert revenue.source.evidence is EvidenceClass.OBSERVED
    missing = revenue_from_report(report, owner_id="org-2", period="2026-09", currency="USD")
    assert missing.amount_minor is None and "org-2" in missing.reason
    open_period = financial_report(ledger_of(effects), effects, BOOKS_MAPPING,
                                   {"2026-09": "open"})
    withheld = revenue_from_report(open_period, owner_id="org-1", period="2026-09",
                                   currency="USD")
    assert withheld.amount_minor is None
    assert FigureStatus.WITHHELD.value in withheld.reason


def test_the_sources_read_a_core_only_store_like_a_capable_one(store) -> None:
    """#978, ADR-0022: no ``entity_reads`` capability, same facts (no AttributeError)."""
    from tests.support.core_only_persistence import CoreOnlyPersistence

    core = CoreOnlyPersistence(store)
    assert not hasattr(core, "entities")
    assert marketing_costs(core, WINDOW, currency="USD", job_id=MARKETING) == marketing_costs(
        store, WINDOW, currency="USD", job_id=MARKETING)
    assert sales_customers(core, SALES) == sales_customers(store, SALES)
    assert workforce_employees(core, WORKFORCE) == workforce_employees(store, WORKFORCE)
