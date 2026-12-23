"""Sales and marketing cost posted through a #739 chart make CAC derived (#961).

The chart is hypothetical (``sose.test-acquisition``): its rules name a fictitious
``test_acquisition`` domain, because no SOSE domain records sales cost. Entries go
through a durable posting ledger and are read back from its replay, also after the
store is reopened.
"""

from __future__ import annotations

from datetime import UTC, datetime
from fractions import Fraction

import pytest

from sose.accounting import (
    REFERENCE_CHART,
    Account,
    AccountingContractError,
    AccountType,
    ChartOfAccounts,
    DurablePostingLedger,
    PostingRule,
    RecordOutcome,
    SourceEffect,
    ValueStatus,
    post,
)
from sose.organizational.model_spec import EvidenceClass
from sose.persistence.memory import MemoryPersistence
from sose.unit_economics import Account as SalesAccount
from sose.unit_economics import (
    AcquisitionAccounts,
    AcquisitionCost,
    CustomerFacts,
    Derivability,
    SourceRef,
    Status,
    Window,
    measure_unit_economics,
    posted_acquisition_costs,
)
from sose.unit_economics import Contract as SalesContract

PERIOD = "2026-03"
MARCH = Window.month(PERIOD)
CLOSED = {PERIOD: "closed"}
T0 = datetime(2026, 3, 10, tzinfo=UTC)

_ACCOUNTS = (
    ("cash", "1000", AccountType.ASSET),
    ("accrued_compensation", "2100", AccountType.LIABILITY),
    ("sales_compensation", "5100", AccountType.EXPENSE),
    ("sales_expense", "5110", AccountType.EXPENSE),
    ("marketing_expense", "5200", AccountType.EXPENSE),
    ("rent", "5900", AccountType.EXPENSE),
)
_RULES = (
    ("sales_rep", "accrue_commission", "sales_compensation", "accrued_compensation"),
    ("sales_trip", "pay", "sales_expense", "cash"),
    ("campaign", "invoice", "marketing_expense", "cash"),
    ("lease", "pay", "rent", "cash"),
    ("sales_rep", "reverse_commission", "accrued_compensation", "sales_compensation"),
)
CHART = ChartOfAccounts(
    chart_id="sose.test-acquisition", version="1.0", currencies={"USD": 2, "EUR": 2},
    accounts=tuple(Account(key=key, code=code, name=key.replace("_", " "), type=kind,
                           cash=key == "cash") for key, code, kind in _ACCOUNTS),
    rules=tuple(PostingRule(rule_id=f"acq.{entity}.{event}", domain="test_acquisition",
                            entity_type=entity, event=event, debit=debit, credit=credit,
                            description=f"{entity} {event}")
                for entity, event, debit, credit in _RULES),
)
SALES_ONLY = AcquisitionAccounts(CHART.chart_id, CHART.major, {
    "sales_compensation": "sales", "sales_expense": "sales"})
FULL = AcquisitionAccounts(CHART.chart_id, CHART.major, {
    **SALES_ONLY.accounts, "marketing_expense": "marketing"})

CUSTOMER_SOURCE = SourceRef("sales_pipeline", "sales-1", EvidenceClass.OBSERVED,
                            datetime(2026, 6, 1, tzinfo=UTC))
CUSTOMERS = CustomerFacts(CUSTOMER_SOURCE, tuple(
    SalesAccount(f"acct-{index}", (SalesContract(f"c-{index}", "new_business", "USD", 12_000,
                                                 12, datetime(2026, 3, day, tzinfo=UTC)),))
    for index, day in enumerate((3, 17))))
FUNNEL = SourceRef("marketing_funnel", "mkt-1", EvidenceClass.ASSUMED,
                   datetime(2026, 6, 1, tzinfo=UTC))


def _effect(entity: str, event: str, amount: int, ref: str, **overrides) -> SourceEffect:
    fields = {
        "owner_id": "org-1", "component_id": "sales", "domain": "test_acquisition",
        "entity_type": entity, "entity_id": f"{entity}-{ref}", "event": event,
        "source_event_id": f"{entity}-{ref}:{event}", "occurred_at": T0, "period": PERIOD,
        "currency": "USD", "amount_minor": amount,
    }
    return SourceEffect(**{**fields, **overrides})


EFFECTS = (
    _effect("sales_rep", "accrue_commission", 30_000, "r1"),
    _effect("sales_rep", "accrue_commission", 10_000, "r2", component_id="field"),
    _effect("sales_trip", "pay", 2_000, "t1"),
    _effect("campaign", "invoice", 18_000, "m1", component_id="marketing"),
    _effect("lease", "pay", 50_000, "l1"),                                     # not acquisition
    _effect("sales_rep", "accrue_commission", 7_000, "r3", owner_id="org-2"),  # another owner
    _effect("sales_rep", "accrue_commission", 9_000, "r4", period="2026-04"),  # another period
)
EURO = _effect("sales_rep", "accrue_commission", 4_000, "r5", currency="EUR")
ASSUMED = _effect("sales_rep", "accrue_commission", 5_000, "r6",
                  value_status=ValueStatus.ASSUMED)


def _durable(store, effects=EFFECTS) -> DurablePostingLedger:
    durable = DurablePostingLedger(store, CHART)
    durable.record_all(post(effect, CHART) for effect in effects)
    return durable


@pytest.fixture(scope="module")
def ledger():
    return _durable(MemoryPersistence()).replay()


def _cac(costs):
    return measure_unit_economics(MARCH, costs=tuple(costs), customers=CUSTOMERS)["finance.cac"]


def test_sales_cost_is_read_per_account_component_owner_and_period(ledger) -> None:
    costs = posted_acquisition_costs(ledger, CLOSED, SALES_ONLY, owner_id="org-1",
                                     period=PERIOD, currency="USD")
    assert {(cost.cost_id, cost.category, cost.amount_minor) for cost in costs} == {
        ("accounting:org-1:field:2026-03:sales_compensation", "sales", 10_000),
        ("accounting:org-1:sales:2026-03:sales_compensation", "sales", 30_000),
        ("accounting:org-1:sales:2026-03:sales_expense", "sales", 2_000),
    }
    (source,) = {cost.source for cost in costs}
    assert (source.domain, source.source_id, source.evidence, source.observed_until) == (
        "accounting", "org-1:2026-03", EvidenceClass.OBSERVED, MARCH.end)
    assert "sose.test-acquisition 1.0" in source.note and "closed" in source.note
    only_assumed = _durable(MemoryPersistence(), (ASSUMED,)).replay()
    assumed = posted_acquisition_costs(only_assumed, CLOSED, SALES_ONLY, owner_id="org-1",
                                       period=PERIOD, currency="USD",
                                       value_status=ValueStatus.ASSUMED)
    assert [(cost.amount_minor, cost.source.evidence) for cost in assumed] == [
        (5_000, EvidenceClass.ASSUMED)]


@pytest.mark.parametrize(("extra", "named"), [
    (EURO, "posted in EUR, not USD"),
    (ASSUMED, "value status assumed, not observed"),
])
def test_mapped_postings_in_another_currency_or_status_make_cac_not_calculable(
        extra, named) -> None:
    books = _durable(MemoryPersistence(), (*EFFECTS, extra)).replay()
    costs = posted_acquisition_costs(books, CLOSED, FULL, owner_id="org-1", period=PERIOD,
                                     currency="USD")
    (unusable,) = [cost for cost in costs if cost.amount_minor is None]
    assert (unusable.category, unusable.reason) == ("sales", named)
    result = _cac(costs)
    assert (result.status, result.value) == (Status.NOT_CALCULABLE, None)
    assert "recorded but unusable" in result.reason and named in result.reason
    # Dropped, the posting would leave a derived 60 000 / 2: the clean fixture's value.
    clean = posted_acquisition_costs(_durable(MemoryPersistence()).replay(), CLOSED, FULL,
                                     owner_id="org-1", period=PERIOD, currency="USD")
    assert _cac(clean).value == Fraction(60_000, 2)


def test_a_net_reversal_is_not_calculable_and_a_net_zero_is_no_cost() -> None:
    over = _effect("sales_rep", "reverse_commission", 31_000, "x1")
    books = _durable(MemoryPersistence(), (*EFFECTS, over)).replay()
    costs = posted_acquisition_costs(books, CLOSED, FULL, owner_id="org-1", period=PERIOD,
                                     currency="USD")
    (reversed_cost,) = [cost for cost in costs if cost.amount_minor is None]
    assert "net credit of 1000" in reversed_cost.reason
    result = _cac(costs)
    assert result.status is Status.NOT_CALCULABLE and "net credit" in result.reason
    # Only sales compensation of the sales component, reversed to exactly zero.
    zeroed = (EFFECTS[0], EFFECTS[3], _effect("sales_rep", "reverse_commission", 30_000, "x2"))
    books = _durable(MemoryPersistence(), zeroed).replay()
    costs = posted_acquisition_costs(books, CLOSED, FULL, owner_id="org-1", period=PERIOD,
                                     currency="USD")
    assert [cost.category for cost in costs] == ["marketing"]  # the zero is no sales item
    result = _cac(costs)
    assert (result.derivability, result.coverage["sales_cost_items"]) == (Derivability.PROXY, 0)
    assert "no sales cost source" in result.reason


def test_cac_with_posted_sales_and_marketing_cost_is_derived(ledger) -> None:
    costs = posted_acquisition_costs(ledger, CLOSED, FULL, owner_id="org-1", period=PERIOD,
                                     currency="USD")
    result = _cac(costs)
    assert (result.status, result.value, result.derivability, result.reason) == (
        Status.VALUE, Fraction(60_000, 2), Derivability.DERIVED, "")
    assert result.coverage["sales_cost_items"] == 3
    assert result.coverage["marketing_cost_items"] == 1
    assert result.evidence is EvidenceClass.INFERABLE  # observed postings, combined
    # Wrong: the unmapped rent, or the other owner, period or currency, counted in.
    assert result.value not in (Fraction(110_000, 2), Fraction(67_000, 2))


def test_posted_sales_cost_with_funnel_marketing_spend_is_derived(ledger) -> None:
    sales = posted_acquisition_costs(ledger, CLOSED, SALES_ONLY, owner_id="org-1",
                                     period=PERIOD, currency="USD")
    funnel = AcquisitionCost("marketing_funnel:spring", "marketing", "USD", Fraction(8_000),
                             MARCH, FUNNEL)
    result = _cac((*sales, funnel))
    assert (result.value, result.derivability) == (Fraction(50_000, 2), Derivability.DERIVED)
    assert result.evidence is EvidenceClass.ASSUMED  # the assumed budget pacing decides


def test_without_marketing_cost_cac_stays_a_proxy_naming_it(ledger) -> None:
    sales = posted_acquisition_costs(ledger, CLOSED, SALES_ONLY, owner_id="org-1",
                                     period=PERIOD, currency="USD")
    result = _cac(sales)
    assert (result.value, result.derivability) == (Fraction(42_000, 2), Derivability.PROXY)
    assert result.reason == ("no marketing cost source for the window: sales-only CAC: "
                             "understates CAC by the marketing cost")
    assert (result.coverage["sales_cost_items"], result.coverage["marketing_cost_items"]) == (3, 0)


def test_no_sales_posting_is_a_missing_sales_cost_never_zero() -> None:
    marketing_only = _durable(MemoryPersistence(), EFFECTS[3:4]).replay()
    costs = posted_acquisition_costs(marketing_only, CLOSED, FULL, owner_id="org-1",
                                     period=PERIOD, currency="USD")
    assert [cost.category for cost in costs] == ["marketing"]  # no zero sales item
    result = _cac(costs)
    assert (result.value, result.derivability) == (Fraction(18_000, 2), Derivability.PROXY)
    assert "no sales cost source" in result.reason
    empty = posted_acquisition_costs(marketing_only, CLOSED, SALES_ONLY, owner_id="org-1",
                                     period=PERIOD, currency="USD")
    assert empty == ()
    missing = _cac(empty)
    assert (missing.status, missing.value) == (Status.NOT_CALCULABLE, None)
    assert "never 0" in missing.reason


@pytest.mark.parametrize("states", [{}, {PERIOD: "open"}])
def test_an_unclosed_period_is_not_observed_and_cac_is_not_calculable(ledger, states) -> None:
    costs = posted_acquisition_costs(ledger, states, FULL, owner_id="org-1", period=PERIOD,
                                     currency="USD")
    assert {cost.source.observed_until for cost in costs} == {None}
    result = _cac(costs)
    assert (result.status, result.value) == (Status.NOT_CALCULABLE, None)
    assert "accounting:org-1:2026-03" in result.reason


def test_the_same_category_from_two_source_domains_is_not_calculable(ledger) -> None:
    posted = posted_acquisition_costs(ledger, CLOSED, FULL, owner_id="org-1", period=PERIOD,
                                      currency="USD")
    funnel = AcquisitionCost("marketing_funnel:spring", "marketing", "USD", Fraction(8_000),
                             MARCH, FUNNEL)
    result = _cac((*posted, funnel))
    assert (result.status, result.value) == (Status.NOT_CALCULABLE, None)
    assert "count the same spend twice" in result.reason
    assert "accounting" in result.reason and "marketing_funnel" in result.reason


def test_posted_costs_survive_a_restart(tmp_path) -> None:
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    path = tmp_path / "acquisition.sqlite"
    first = SQLiteIncrementalPersistence(path)
    before = posted_acquisition_costs(_durable(first).replay(), CLOSED, FULL, owner_id="org-1",
                                      period=PERIOD, currency="USD")
    first.close()
    reopened = SQLiteIncrementalPersistence(path)
    try:
        durable = DurablePostingLedger(reopened, CHART)
        # Posting the same effects again after the restart adds nothing.
        counts = durable.record_all(post(effect, CHART) for effect in EFFECTS)
        assert counts == {RecordOutcome.APPLIED: 0, RecordOutcome.DUPLICATE: len(EFFECTS)}
        after = posted_acquisition_costs(durable.replay(), CLOSED, FULL, owner_id="org-1",
                                         period=PERIOD, currency="USD")
    finally:
        reopened.close()
    assert after == before and len(after) == 4
    assert all(cost.amount_minor is not None for cost in after)


@pytest.mark.parametrize(("accounts", "message"), [
    (AcquisitionAccounts("sose.reference", 1, {"sales_compensation": "sales"}), "are for"),
    (AcquisitionAccounts(CHART.chart_id, 2, {"sales_compensation": "sales"}), "are for"),
    (AcquisitionAccounts(CHART.chart_id, 1, {"cash": "sales"}), "not an expense account"),
    (AcquisitionAccounts(CHART.chart_id, 1, {"travel": "sales"}), "not in chart"),
])
def test_the_account_mapping_is_checked_against_the_chart(ledger, accounts, message) -> None:
    with pytest.raises(AccountingContractError, match=message):
        posted_acquisition_costs(ledger, CLOSED, accounts, owner_id="org-1", period=PERIOD,
                                 currency="USD")


def test_the_reference_chart_maps_no_acquisition_expense() -> None:
    assert not [account for account in REFERENCE_CHART.accounts
                if account.type is AccountType.EXPENSE]
    with pytest.raises(ValueError, match="at least one account"):
        AcquisitionAccounts(CHART.chart_id, 1, {})
    with pytest.raises(ValueError, match="amount or a reason"):
        AcquisitionCost("x", "sales", "USD", None, MARCH, FUNNEL)
    with pytest.raises(ValueError, match="amount or a reason"):
        AcquisitionCost("x", "sales", "USD", Fraction(1), MARCH, FUNNEL, "why")
