"""A test-only chart that covers every statement line, and a known accounting case (#740).

The reference chart ``sose.reference`` 1.0 covers revenue and two cash flows only,
so most financial formulas are not derivable from it. To check the formulas
themselves, these tests use a hypothetical chart (``sose.test-books``) whose rules
name a fictitious ``test_books`` domain. It is never used outside tests and claims
nothing about what SOSE domains record.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sose.accounting import (
    Account,
    AccountType,
    CashActivity,
    ChartOfAccounts,
    PnlLine,
    PostingLedger,
    PostingRule,
    SourceEffect,
    StatementMapping,
    post,
)

T0 = datetime(2026, 9, 3, tzinfo=UTC)

_ACCOUNTS = (
    ("cash", "1000", AccountType.ASSET, True),
    ("bank", "1010", AccountType.ASSET, True),
    ("receivables", "1100", AccountType.ASSET, False),
    ("inventory", "1300", AccountType.ASSET, False),
    ("equipment", "1500", AccountType.ASSET, False),
    ("payables", "2000", AccountType.LIABILITY, False),
    ("borrowings", "2100", AccountType.LIABILITY, False),
    ("tax_payable", "2200", AccountType.LIABILITY, False),
    ("sales", "4000", AccountType.REVENUE, False),
    ("interest_income", "4100", AccountType.REVENUE, False),
    ("cogs", "5000", AccountType.EXPENSE, False),
    ("salaries", "5100", AccountType.EXPENSE, False),
    ("depreciation", "5200", AccountType.EXPENSE, False),
    ("interest_expense", "5300", AccountType.EXPENSE, False),
    ("income_tax", "5400", AccountType.EXPENSE, False),
)

_RULES = (
    ("sale", "invoice", "receivables", "sales"),
    ("receivable", "collect", "cash", "receivables"),
    ("shipment", "cost", "cogs", "inventory"),
    ("purchase", "pay", "inventory", "cash"),
    ("payroll", "pay", "salaries", "cash"),
    ("asset", "depreciate", "depreciation", "equipment"),
    ("asset", "buy", "equipment", "cash"),
    ("deposit", "accrue", "receivables", "interest_income"),
    ("borrowing", "accrue", "interest_expense", "payables"),
    ("tax", "accrue", "income_tax", "tax_payable"),
    ("borrowing", "draw", "cash", "borrowings"),
    ("treasury", "transfer", "bank", "cash"),
)

BOOKS_CHART = ChartOfAccounts(
    chart_id="sose.test-books",
    version="1.0",
    currencies={"USD": 2, "EUR": 2},
    accounts=tuple(
        Account(key=key, code=code, name=key.replace("_", " "), type=kind, cash=cash)
        for key, code, kind, cash in _ACCOUNTS
    ),
    rules=tuple(
        PostingRule(
            rule_id=f"books.{entity}.{event}", domain="test_books", entity_type=entity,
            event=event, debit=debit, credit=credit, description=f"{entity} {event}",
        )
        for entity, event, debit, credit in _RULES
    ),
)

BOOKS_MAPPING = StatementMapping(
    mapping_id="sose.test-books-statements",
    version="1.0",
    chart_id="sose.test-books",
    chart_major=1,
    pnl_accounts={
        "sales": PnlLine.REVENUE,
        "interest_income": PnlLine.INTEREST,
        "cogs": PnlLine.COST_OF_GOODS_SOLD,
        "salaries": PnlLine.OPERATING_EXPENSE,
        "depreciation": PnlLine.DEPRECIATION_AMORTIZATION,
        "interest_expense": PnlLine.INTEREST,
        "income_tax": PnlLine.INCOME_TAX,
    },
    cash_activities={
        "books.receivable.collect": CashActivity.OPERATING,
        "books.purchase.pay": CashActivity.OPERATING,
        "books.payroll.pay": CashActivity.OPERATING,
        "books.asset.buy": CashActivity.CAPITAL_EXPENDITURE,
        "books.borrowing.draw": CashActivity.FINANCING,
    },
)


def books_effect(entity: str, event: str, amount: int | None, ref: str, **overrides) -> SourceEffect:
    fields = {
        "owner_id": "org-1", "component_id": "sales", "domain": "test_books",
        "entity_type": entity, "entity_id": f"{entity}-{ref}", "event": event,
        "source_event_id": f"{entity}-{ref}:{event}", "occurred_at": T0,
        "period": "2026-09", "currency": "USD", "amount_minor": amount,
    }
    return SourceEffect(**{**fields, **overrides})


def september() -> list[SourceEffect]:
    """Known case, USD, owner ``org-1``, components ``sales``, ``ops`` and ``finance``.

    Revenue 100 000; COGS 40 000; salaries 20 000; depreciation 5 000; interest
    income 1 000; interest expense 3 000; tax 6 000. Cash in: collection 60 000 and
    borrowing 50 000. Cash out: purchases 30 000, payroll 20 000, equipment 15 000.
    A 10 000 transfer between two cash accounts moves no cash in total.
    """
    ops, fin = {"component_id": "ops"}, {"component_id": "finance"}
    return [
        books_effect("sale", "invoice", 100_000, "1"),
        books_effect("receivable", "collect", 60_000, "1"),
        books_effect("shipment", "cost", 40_000, "1", **ops),
        books_effect("purchase", "pay", 30_000, "1", **ops),
        books_effect("payroll", "pay", 20_000, "1", **ops),
        books_effect("asset", "depreciate", 5_000, "1", **ops),
        books_effect("asset", "buy", 15_000, "1", **ops),
        books_effect("deposit", "accrue", 1_000, "1", **fin),
        books_effect("borrowing", "accrue", 3_000, "1", **fin),
        books_effect("tax", "accrue", 6_000, "1", **fin),
        books_effect("borrowing", "draw", 50_000, "1", **fin),
        books_effect("treasury", "transfer", 10_000, "1", **fin),
    ]


def october() -> list[SourceEffect]:
    """No revenue; collection 10 000; payroll 30 000: a net burn of 20 000."""
    oct_ = {"period": "2026-10", "occurred_at": datetime(2026, 10, 2, tzinfo=UTC)}
    return [
        books_effect("receivable", "collect", 10_000, "2", **oct_),
        books_effect("payroll", "pay", 30_000, "2", component_id="ops", **oct_),
    ]


def ledger_of(effects: list[SourceEffect], chart: ChartOfAccounts = BOOKS_CHART) -> PostingLedger:
    ledger = PostingLedger(chart)
    ledger.record_all(
        post(effect, chart)
        for effect in effects
        if effect.available and chart.rule_for(effect.domain, effect.entity_type, effect.event)
    )
    return ledger


CLOSED = {"2026-09": "closed", "2026-10": "closed"}
