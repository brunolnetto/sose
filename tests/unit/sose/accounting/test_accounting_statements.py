"""Statement classification of a chart and metric derivability (#740)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from sose.accounting import (
    METRICS,
    REFERENCE_CHART,
    REFERENCE_STATEMENT_MAPPING,
    Account,
    AccountingContractError,
    AccountType,
    CashActivity,
    CashDirection,
    Derivability,
    PnlLine,
    PostingRule,
    StatementMapping,
    classify,
)
from sose.accounting.statements import cash_direction
from tests.support.financial_books import BOOKS_CHART, BOOKS_MAPPING

REFERENCE_DERIVABILITY = {
    "finance.revenue": Derivability.COMPUTABLE,
    "finance.cash_received": Derivability.COMPUTABLE,
    "finance.net_cash_movement": Derivability.COMPUTABLE,
    "finance.gross_profit": Derivability.NOT_DERIVABLE,
    "finance.gross_margin": Derivability.NOT_DERIVABLE,
    "finance.ebitda": Derivability.NOT_DERIVABLE,
    "finance.ebitda_margin": Derivability.NOT_DERIVABLE,
    "finance.operating_income": Derivability.NOT_DERIVABLE,
    "finance.operating_margin": Derivability.NOT_DERIVABLE,
    "finance.net_income": Derivability.NOT_DERIVABLE,
    "finance.net_margin": Derivability.NOT_DERIVABLE,
    "finance.operating_cash_flow": Derivability.NOT_DERIVABLE,
    "finance.free_cash_flow": Derivability.NOT_DERIVABLE,
    "finance.burn_rate": Derivability.NOT_DERIVABLE,
    "finance.cash_balance": Derivability.NOT_DERIVABLE,
    "finance.runway": Derivability.NOT_DERIVABLE,
}


def _mapping(**changes) -> StatementMapping:
    return REFERENCE_STATEMENT_MAPPING.model_copy(update=changes)


def test_reference_mapping_classifies_exactly_what_the_reference_chart_maps() -> None:
    REFERENCE_STATEMENT_MAPPING.check(REFERENCE_CHART)
    assert REFERENCE_STATEMENT_MAPPING.covered_lines(REFERENCE_CHART) == {PnlLine.REVENUE}
    assert REFERENCE_STATEMENT_MAPPING.covered_cash(REFERENCE_CHART) == {
        (CashActivity.OPERATING, CashDirection.INFLOW)
    }
    assert not REFERENCE_STATEMENT_MAPPING.all_cash_classified(REFERENCE_CHART)
    assert set(REFERENCE_STATEMENT_MAPPING.unclassified_cash) == {
        "credit_loans.loan.disburse", "credit_loans.loan_payment.post",
    }


def test_every_metric_is_classified_and_the_reference_table_is_pinned() -> None:
    classes = classify(REFERENCE_CHART, REFERENCE_STATEMENT_MAPPING)
    assert [c.metric_id for c in classes] == [m.metric_id for m in METRICS]
    assert {c.metric_id: c.derivability for c in classes} == REFERENCE_DERIVABILITY
    by_id = {c.metric_id: c for c in classes}
    assert by_id["finance.gross_margin"].missing_lines == (PnlLine.COST_OF_GOODS_SOLD,)
    assert by_id["finance.burn_rate"].missing_cash == (
        (CashActivity.OPERATING, CashDirection.OUTFLOW),
    )
    assert by_id["finance.operating_cash_flow"].unclassified_cash
    assert by_id["finance.runway"].inputs == ("opening_cash_balance",)


def test_a_chart_covering_every_line_makes_cash_balance_and_runway_input_dependent() -> None:
    BOOKS_MAPPING.check(BOOKS_CHART)
    classes = {c.metric_id: c.derivability for c in classify(BOOKS_CHART, BOOKS_MAPPING)}
    assert classes.pop("finance.cash_balance") is Derivability.INPUT_DEPENDENT
    assert classes.pop("finance.runway") is Derivability.INPUT_DEPENDENT
    assert set(classes.values()) == {Derivability.COMPUTABLE}


def test_every_metric_declares_formula_basis_period_and_unit() -> None:
    for metric in METRICS:
        assert "=" in metric.formula
        assert metric.basis and metric.unit and "period" in metric.period
        accrual = bool(metric.lines)
        assert accrual == (metric.basis == "accrual")
        assert metric.reads_cash == (metric.basis == "cash")


def test_cash_direction_of_rules() -> None:
    rules = {rule.rule_id: rule for rule in BOOKS_CHART.rules}
    assert cash_direction(rules["books.receivable.collect"], BOOKS_CHART) is CashDirection.INFLOW
    assert cash_direction(rules["books.payroll.pay"], BOOKS_CHART) is CashDirection.OUTFLOW
    assert cash_direction(rules["books.sale.invoice"], BOOKS_CHART) is None
    assert cash_direction(rules["books.treasury.transfer"], BOOKS_CHART) is None


def test_mapping_is_for_one_chart_major() -> None:
    with pytest.raises(AccountingContractError, match="is for sose.reference 1"):
        REFERENCE_STATEMENT_MAPPING.check(BOOKS_CHART)
    with pytest.raises(AccountingContractError, match="is for sose.reference 2"):
        _mapping(chart_major=2).check(REFERENCE_CHART)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"pnl_accounts": {"sales_revenue": PnlLine.COST_OF_GOODS_SOLD}}, "cannot feed"),
        ({"pnl_accounts": {"sales_revenue": PnlLine.REVENUE, "cash": PnlLine.REVENUE}},
         "cannot feed"),
        ({"pnl_accounts": {"sales_revenue": PnlLine.REVENUE, "nope": PnlLine.REVENUE}},
         "not in chart"),
        ({"pnl_accounts": {}}, "without a line"),
        ({"cash_activities": {}}, "without an activity"),
        ({"unclassified_cash": {"credit_loans.loan.disburse": "x"}}, "without an activity"),
        ({"cash_activities": {"o2c.receivable.collect": CashActivity.OPERATING,
                              "o2c.sales_order.invoice": CashActivity.OPERATING}},
         "move no cash"),
    ],
)
def test_mapping_refuses_what_the_chart_does_not_support(changes, message) -> None:
    with pytest.raises(AccountingContractError, match=message):
        _mapping(**changes).check(REFERENCE_CHART)


def test_a_rule_is_classified_or_unclassified_not_both() -> None:
    with pytest.raises(ValidationError, match="both classified and unclassified"):
        StatementMapping(
            mapping_id="m", version="1.0", chart_id="sose.reference", chart_major=1,
            pnl_accounts={"sales_revenue": PnlLine.REVENUE},
            cash_activities={"o2c.receivable.collect": CashActivity.OPERATING},
            unclassified_cash={"o2c.receivable.collect": "unknown"},
        )


def test_interest_line_takes_revenue_and_expense_accounts_only() -> None:
    BOOKS_MAPPING.check(BOOKS_CHART)
    pnl = {**BOOKS_MAPPING.pnl_accounts, "receivables": PnlLine.INTEREST}
    with pytest.raises(AccountingContractError, match="asset account receivables"):
        BOOKS_MAPPING.model_copy(update={"pnl_accounts": pnl}).check(BOOKS_CHART)


def test_a_chart_minor_that_adds_a_cost_account_needs_a_new_mapping_version() -> None:
    cost = Account(key="cost_of_sales", code="5000", name="Cost of sales",
                   type=AccountType.EXPENSE)
    rule = PostingRule(
        rule_id="o2c.sales_order.cost", domain="order_to_cash", entity_type="sales_order",
        event="cost", debit="cost_of_sales", credit="accounts_receivable",
        description="hypothetical",
    )
    minor = REFERENCE_CHART.model_copy(update={
        "version": "1.1",
        "accounts": (*REFERENCE_CHART.accounts, cost),
        "rules": (*REFERENCE_CHART.rules, rule),
    })
    with pytest.raises(AccountingContractError, match="cost_of_sales"):
        REFERENCE_STATEMENT_MAPPING.check(minor)
    extended = _mapping(
        version="1.1",
        pnl_accounts={"sales_revenue": PnlLine.REVENUE, "cost_of_sales": PnlLine.COST_OF_GOODS_SOLD},
    )
    classes = {c.metric_id: c.derivability for c in classify(minor, extended)}
    assert classes["finance.gross_margin"] is Derivability.COMPUTABLE
    assert classes["finance.ebitda"] is Derivability.NOT_DERIVABLE
