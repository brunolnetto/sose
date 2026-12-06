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
from sose.examples.marketing_funnel.metrics import read_records, spend_minor
from sose.examples.sales_pipeline import metrics as sales_metrics
from sose.examples.sales_pipeline.history import read_facts
from sose.examples.workforce_recruiting.history import load_history
from sose.examples.workforce_recruiting.metrics import mean_headcount as workforce_mean_headcount
from sose.organizational.model_spec import EvidenceClass
from sose.persistence.memory import MemoryPersistence
from sose.unit_economics import (
    Derivability,
    Status,
    Window,
    cohort,
    mean_headcount,
    measure_unit_economics,
)
from sose.unit_economics.sources import (
    bookings_revenue,
    marketing_costs,
    observed_until,
    revenue_from_report,
    sales_customers,
    workforce_employees,
)
from tests.support.financial_books import BOOKS_MAPPING, CLOSED, ledger_of, september
from tests.support.unit_economics import MARKETING, SALES, WINDOW, WORKFORCE, run_all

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
    assert len(workforce.employees) == 1 and workforce.employees[0].fte is None
    assert workforce.employees[0].exited_at is None  # leaves after the window
    assert workforce_employees(store, "another-job").source.observed_until is None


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
    assert results["hr.revenue_per_fte"].status is Status.NOT_CALCULABLE
    assert {result.derivability for result in results.values()} == {
        Derivability.PROXY, Derivability.NOT_DERIVABLE}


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
