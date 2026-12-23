"""CAC, LTV, CAC payback and LTV/CAC on hand-built facts (#741).

The fixture is deliberately asymmetric: each plausible wrong formula (the whole
customer base, won opportunities as customers, a closed window, expansion as
acquisition, the wrong contracts in LTV or payback) gives a different number from
the correct one, and the tests pin both.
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
    CustomerFacts,
    Derivability,
    SourceRef,
    Status,
    Window,
    cohort,
    measure_unit_economics,
)
from sose.unit_economics.acquisition import AcquisitionInputs, ltv, ltv_cac_ratio

JAN = Window(datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 2, 1, tzinfo=UTC))
FAR = datetime(2026, 6, 1, tzinfo=UTC)
SALES = SourceRef("sales_pipeline", "sales-1", EvidenceClass.OBSERVED, FAR)
MARKETING = SourceRef("marketing_funnel", "mkt-1", EvidenceClass.ASSUMED, FAR)
SALES_COST = SourceRef("sales_costs", "team-1", EvidenceClass.OBSERVED, FAR)


def _at(month: int, day: int, hour: int = 0, minute: int = 0) -> datetime:
    return datetime(2026, month, day, hour, minute, tzinfo=UTC)


def _contract(cid, kind, amount, signed_at, term=12, currency="USD") -> Contract:
    return Contract(cid, kind, currency, amount, term, signed_at)


def _new(cid, amount, signed_at, term=12, currency="USD") -> Contract:
    return _contract(cid, "new_business", amount, signed_at, term, currency)


def _expansion(cid, amount, signed_at) -> Contract:
    return _contract(cid, "expansion", amount, signed_at)


ACCOUNTS = (
    # Acquired in January, then expands in January.
    Account("a", (_new("a1", 1_200, _at(1, 10)), _expansion("a2", 600, _at(1, 20)))),
    # A customer since December: its January expansion is not an acquisition.
    Account("b", (_new("b1", 4_800, datetime(2025, 12, 15, tzinfo=UTC)),
                  _expansion("b2", 2_400, _at(1, 15)))),
    # Acquired one minute before the window end; expands in February.
    Account("c", (_new("c1", 3_600, _at(1, 31, 23, 59), term=6),
                  _expansion("c2", 900, _at(2, 10)))),
    # Won-looking opportunity whose contract was never signed: not a customer.
    Account("d", (_new("d1", 5_000, None),)),
    # Signed exactly at the window end: acquired in February.
    Account("e", (_new("e1", 7_000, _at(2, 1)),)),
    # Signed exactly at the window start: acquired in January.
    Account("f", (_new("f1", 2_400, _at(1, 1), term=24),)),
)
# Seven won opportunities (a1, a2, b2, c1, f1 and two of February) and two open ones.
CUSTOMERS = CustomerFacts(SALES, ACCOUNTS, won_opportunities=7, open_opportunities=2)


def _cost(cost_id="campaign-1", amount=9_000, *, category="marketing", currency="USD",
          window=JAN, source=MARKETING) -> AcquisitionCost:
    return AcquisitionCost(cost_id, category, currency, Fraction(amount), window, source)


def _measure(costs=(None,), customers=CUSTOMERS, horizon_end=None):
    costs = tuple(_cost() if item is None else item for item in costs)
    return measure_unit_economics(JAN, costs=costs, customers=customers, horizon_end=horizon_end)


def test_cohort_is_new_business_signed_in_the_half_open_window() -> None:
    assert [account.account_id for account in cohort(CUSTOMERS, JAN)] == ["a", "c", "f"]


def test_cac_divides_window_cost_by_the_acquired_cohort() -> None:
    result = _measure()["finance.cac"]
    assert (result.status, result.value, result.currency, result.population) == (
        Status.VALUE, Fraction(3_000), "USD", 3)
    assert result.derivability is Derivability.PROXY
    assert result.evidence is EvidenceClass.ASSUMED
    assert result.reason == ("no sales cost source for the window: marketing-only CAC: "
                             "understates CAC by the sales cost")
    assert result.coverage == {"acquisition_cohort": 3, "cost_items": 1,
                               "won_opportunities_seen": 7, "open_opportunities_seen": 2,
                               "marketing_cost_items": 1, "sales_cost_items": 0}
    assert result.sources == (MARKETING, SALES)
    # Plausible wrong formulas give other values.
    customer_base = sum(1 for account in ACCOUNTS
                        if account.acquired_at is not None and account.acquired_at < JAN.end)
    closed_window = sum(1 for account in ACCOUNTS
                        if account.acquired_at and JAN.start <= account.acquired_at <= JAN.end)
    assert 9_000 / customer_base == 2_250 != result.value  # whole customer base at the end
    assert 9_000 / CUSTOMERS.won_opportunities != result.value  # opportunities as customers
    assert 9_000 / closed_window == 2_250 != result.value  # window end included


def test_cac_with_marketing_and_sales_cost_is_derived() -> None:
    sales = _cost("team-1", 3_000, category="sales", source=SALES_COST)
    result = _measure(costs=(None, sales))["finance.cac"]
    assert (result.value, result.derivability, result.reason) == (
        Fraction(4_000), Derivability.DERIVED, "")
    assert (result.coverage["marketing_cost_items"], result.coverage["sales_cost_items"]) == (1, 1)
    assert result.evidence is EvidenceClass.ASSUMED  # the weakest part decides
    observed = _cost(source=dataclasses.replace(MARKETING, evidence=EvidenceClass.OBSERVED))
    assert _measure(costs=(observed, sales))["finance.cac"].evidence is EvidenceClass.INFERABLE


@pytest.mark.parametrize(("costs", "reason"), [
    ((), "no acquisition cost source"),
    ((None, _cost()), "more than once"),
    ((_cost(window=Window(JAN.start, datetime(2026, 1, 15, tzinfo=UTC))),), "another period"),
    ((None, _cost("campaign-2", currency="EUR")), "more than one currency"),
])
def test_missing_duplicated_misdated_or_mixed_cost_is_not_calculable(costs, reason) -> None:
    results = _measure(costs=costs)
    cac = results["finance.cac"]
    assert (cac.status, cac.value) == (Status.NOT_CALCULABLE, None)
    assert reason in cac.reason
    for metric_id in ("finance.cac_payback_months", "finance.ltv_cac_ratio"):
        assert results[metric_id].status is Status.NOT_CALCULABLE
        assert "finance.cac is not calculable" in results[metric_id].reason
    assert results["finance.ltv"].status is Status.VALUE  # LTV needs no cost


def test_a_cost_counted_twice_would_double_cac() -> None:
    doubled = _measure(costs=(None, _cost("campaign-1-again")))["finance.cac"]
    assert doubled.value == 2 * _measure()["finance.cac"].value  # distinct ids are both counted


def test_zero_recorded_spend_is_a_real_zero_cac() -> None:
    results = _measure(costs=(_cost(amount=0),))
    assert (results["finance.cac"].status, results["finance.cac"].value) == (Status.VALUE, 0)
    assert results["finance.cac_payback_months"].value == 0
    ratio = results["finance.ltv_cac_ratio"]
    assert (ratio.status, ratio.reason) == (Status.UNDEFINED, "CAC is zero")


def test_ltv_is_booked_value_of_the_cohort_only_to_the_horizon() -> None:
    result = _measure()["finance.ltv"]
    # a1 + a2 + c1 + f1; b2 is an existing customer's, c2 is after the horizon.
    assert (result.status, result.value, result.population) == (
        Status.VALUE, Fraction(1_200 + 600 + 3_600 + 2_400, 3), 3)
    assert result.value == 2_600
    assert (result.derivability, result.evidence) == (Derivability.PROXY, EvidenceClass.INFERABLE)
    assert result.coverage["contracts_signed_in_horizon"] == 4
    assert result.sources == (SALES,)
    assert "not a projected lifetime value" in result.reason
    # Wrong: any contract signed in the window, or only accounts that expanded (survivors).
    assert Fraction(1_200 + 600 + 2_400 + 3_600 + 2_400, 3) != result.value
    assert Fraction(1_200 + 600, 1) != result.value


def test_a_later_horizon_adds_only_the_cohort_contracts_signed_by_then() -> None:
    later = _measure(horizon_end=datetime(2026, 3, 1, tzinfo=UTC))["finance.ltv"]
    assert later.value == 2_900  # + c2; e1 belongs to February's cohort
    assert later.window == Window(JAN.start, datetime(2026, 3, 1, tzinfo=UTC))
    with pytest.raises(ValueError, match="horizon"):
        ltv(AcquisitionInputs((), CUSTOMERS, datetime(2026, 1, 20, tzinfo=UTC)), JAN)


def test_payback_uses_the_acquiring_contracts_monthly_value() -> None:
    result = _measure()["finance.cac_payback_months"]
    monthly = Fraction(1_200, 12) + Fraction(3_600, 6) + Fraction(2_400, 24)
    assert result.value == Fraction(3_000) / (monthly / 3) == Fraction(45, 4)
    assert (result.derivability, result.evidence) == (Derivability.PROXY, EvidenceClass.ASSUMED)
    with_expansion = monthly + Fraction(600, 12)
    assert Fraction(3_000) / (with_expansion / 3) != result.value


def test_ltv_cac_ratio_is_formed_on_the_same_cohort() -> None:
    result = _measure()["finance.ltv_cac_ratio"]
    assert (result.value, result.population, result.currency) == (Fraction(13, 15), 3, None)
    assert result.evidence is EvidenceClass.ASSUMED


def test_an_empty_cohort_is_undefined_never_zero() -> None:
    empty = CustomerFacts(SALES, (ACCOUNTS[1], ACCOUNTS[3]), won_opportunities=1)
    for result in _measure(customers=empty).values():
        if result.metric_id.startswith("finance."):
            assert (result.status, result.value) == (Status.UNDEFINED, None)
            assert "cohort is empty" in result.reason


def test_without_a_customer_source_nothing_is_calculable() -> None:
    results = _measure(customers=None)
    for metric_id in ("finance.cac", "finance.ltv", "finance.cac_payback_months",
                      "finance.ltv_cac_ratio"):
        assert results[metric_id].status is Status.NOT_CALCULABLE
    assert "never a customer" in results["finance.cac"].reason


def test_cost_and_contracts_in_different_currencies() -> None:
    euro = CustomerFacts(SALES, (Account("x", (_new("x1", 1_000, _at(1, 5), currency="EUR"),)),))
    results = _measure(customers=euro)
    assert results["finance.cac"].value == 9_000  # one currency on each side
    assert results["finance.ltv"].currency == "EUR"
    for metric_id in ("finance.cac_payback_months", "finance.ltv_cac_ratio"):
        assert results[metric_id].status is Status.NOT_CALCULABLE
        assert "more than one currency" in results[metric_id].reason


def test_mixed_currency_cohort_contracts_are_not_calculable() -> None:
    mixed = CustomerFacts(SALES, (Account("x", (_new("x1", 1_000, _at(1, 5)),
                                                _expansion("x2", 1_000, _at(1, 6)))),
                                  Account("y", (_new("y1", 1_000, _at(1, 7), currency="EUR"),))))
    assert _measure(customers=mixed)["finance.ltv"].status is Status.NOT_CALCULABLE


def test_sources_not_observed_through_the_window_are_not_calculable() -> None:
    short = dataclasses.replace(SALES, observed_until=datetime(2026, 1, 20, tzinfo=UTC))
    results = _measure(customers=dataclasses.replace(CUSTOMERS, source=short))
    assert results["finance.cac"].status is Status.NOT_CALCULABLE
    assert "sales_pipeline:sales-1" in results["finance.cac"].reason
    unknown = _cost(source=dataclasses.replace(MARKETING, observed_until=None))
    assert _measure(costs=(unknown,))["finance.cac"].status is Status.NOT_CALCULABLE
    horizon = _measure(horizon_end=datetime(2026, 7, 1, tzinfo=UTC))["finance.ltv"]
    assert horizon.status is Status.NOT_CALCULABLE


def test_an_account_whose_first_signed_contract_is_expansion_is_not_acquired() -> None:
    account = Account("z", (_expansion("z1", 100, _at(1, 3)), _new("z2", 900, _at(1, 4))))
    assert account.acquired_at is None
    assert Account("u", (_new("u1", 1, None),)).acquiring_contract is None


def test_window_and_fact_validation() -> None:
    with pytest.raises(ValueError, match="window"):
        Window(JAN.end, JAN.start)
    with pytest.raises(ValueError, match="negative"):
        _cost(amount=-1)
    assert Window.month("2026-12") == Window(datetime(2026, 12, 1, tzinfo=UTC),
                                             datetime(2027, 1, 1, tzinfo=UTC))
    assert JAN.overlap(JAN.start - timedelta(days=3), None) == JAN.length


def test_ltv_and_cac_of_different_cohorts_are_never_combined() -> None:
    results = _measure()
    other = dataclasses.replace(results["finance.cac"], population=4)
    combined = ltv_cac_ratio(AcquisitionInputs((_cost(),), CUSTOMERS), JAN,
                             results["finance.ltv"], other)
    assert (combined.status, combined.reason) == (Status.NOT_CALCULABLE,
                                                  "LTV and CAC are of different cohorts")
    assert results["finance.cac"].unit == "minor currency units per acquired customer"


def test_ltv_and_cac_of_equal_size_but_different_windows_are_never_combined() -> None:
    # A cohort is named by its acquisition window, not only by its size: a CAC
    # measured over another window with the same number of acquired accounts is
    # still another cohort.
    results = _measure()
    cac = results["finance.cac"]
    shifted = Window(cac.window.start - timedelta(days=31), cac.window.start)
    other = dataclasses.replace(cac, window=shifted)
    combined = ltv_cac_ratio(AcquisitionInputs((_cost(),), CUSTOMERS), JAN,
                             results["finance.ltv"], other)
    assert (combined.status, combined.reason) == (Status.NOT_CALCULABLE,
                                                  "LTV and CAC are of different cohorts")
