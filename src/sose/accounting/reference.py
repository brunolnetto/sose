"""The v1 reference chart of accounts (``sose.reference`` 1.0, ADR-0017 section 3).

Rules exist only for domain events whose amount the domain already persists
(inventory in ADR-0017). Every other monetary fact is unmapped on purpose: posting
it would need an invented amount or a classification the domain does not record.
"""

from __future__ import annotations

from sose.accounting.chart import Account, AccountType, ChartOfAccounts, PostingRule

REFERENCE_CHART = ChartOfAccounts(
    chart_id="sose.reference",
    version="1.0",
    currencies={"USD": 2},
    accounts=(
        Account(key="cash", code="1000", name="Cash", type=AccountType.ASSET, cash=True),
        Account(
            key="accounts_receivable",
            code="1100",
            name="Accounts receivable",
            type=AccountType.ASSET,
        ),
        Account(
            key="loans_receivable",
            code="1200",
            name="Loans receivable",
            type=AccountType.ASSET,
        ),
        Account(
            key="sales_revenue",
            code="4000",
            name="Sales revenue",
            type=AccountType.REVENUE,
        ),
    ),
    rules=(
        PostingRule(
            rule_id="o2c.sales_order.invoice",
            domain="order_to_cash",
            entity_type="sales_order",
            event="invoice",
            debit="accounts_receivable",
            credit="sales_revenue",
            description="Revenue is recognized when the order is invoiced (accrual).",
        ),
        PostingRule(
            rule_id="o2c.receivable.collect",
            domain="order_to_cash",
            entity_type="receivable",
            event="collect",
            debit="cash",
            credit="accounts_receivable",
            description="Cash receipt settles the receivable; it recognizes no revenue.",
        ),
        PostingRule(
            rule_id="credit_loans.loan.disburse",
            domain="credit_loans",
            entity_type="loan",
            event="disburse",
            debit="loans_receivable",
            credit="cash",
            description="Disbursing the principal moves cash into a loan receivable.",
        ),
        PostingRule(
            rule_id="credit_loans.loan_payment.post",
            domain="credit_loans",
            entity_type="loan_payment",
            event="post",
            debit="cash",
            credit="loans_receivable",
            description=(
                "A posted repayment reduces the receivable. The domain does not split "
                "interest from principal, so no interest income is recognized."
            ),
        ),
    ),
)

__all__ = ["REFERENCE_CHART"]
