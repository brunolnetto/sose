"""Validation before publication: balance, cash buckets, rules and R2R periods (#740).

A real ledger refuses unbalanced or hand-built entries, so these tests read a stub
ledger holding unvalidated entries: consolidation must still catch them.
"""

from __future__ import annotations

import pytest

from sose.accounting import (
    REFERENCE_CHART,
    REFERENCE_STATEMENT_MAPPING,
    AccountingContractError,
    FigureStatus,
    IssueKind,
    PostingEntry,
    PostingLine,
    Side,
    consolidate,
    financial_report,
    post,
    read_period_states,
)
from sose.examples.record_to_report.entities import AccountingPeriod
from sose.examples.record_to_report.simulation import run_happy_path
from sose.persistence.memory import MemoryPersistence
from tests.support.financial_books import BOOKS_CHART, BOOKS_MAPPING, CLOSED, books_effect


class StubLedger:
    """Duck-typed read side of a ledger whose entries skipped validation."""

    def __init__(self, chart, entries) -> None:
        self.chart = chart
        self._entries = {entry.entry_id: entry for entry in entries}

    def entries(self):
        return tuple(self._entries[key] for key in sorted(self._entries))

    def get(self, entry_id):
        return self._entries.get(entry_id)


def tampered(effect, lines, **changes) -> PostingEntry:
    entry = post(effect, BOOKS_CHART)
    fields = {**dict(entry), "lines": tuple(PostingLine.model_construct(
        line=n, account=account, side=side, amount_minor=amount)
        for n, (account, side, amount) in enumerate(lines, start=1)), **changes}
    return PostingEntry.model_construct(**fields)


COLLECT = books_effect("receivable", "collect", 100, "1")


def issue_kinds(statement) -> set:
    return {issue.kind for issue in statement.issues}


def test_an_unbalanced_entry_withholds_the_whole_unit() -> None:
    entry = tampered(COLLECT, [("cash", Side.DEBIT, 100), ("receivables", Side.CREDIT, 90)])
    result = consolidate(StubLedger(BOOKS_CHART, [entry]), [COLLECT], BOOKS_MAPPING, CLOSED)
    (statement,) = result.components
    assert IssueKind.UNBALANCED in issue_kinds(statement)
    assert not statement.validated
    assert IssueKind.UNBALANCED in issue_kinds(result.owners[0])


def test_cash_buckets_must_match_the_cash_accounts() -> None:
    entry = tampered(COLLECT, [("receivables", Side.DEBIT, 100), ("sales", Side.CREDIT, 100)])
    ledger = StubLedger(BOOKS_CHART, [entry])
    report = financial_report(ledger, [COLLECT], BOOKS_MAPPING, CLOSED)
    (statement, *_) = report.consolidation.components
    assert IssueKind.CASH_UNRECONCILED in issue_kinds(statement)
    assert report.value("finance.cash_received", statement.key).status is FigureStatus.WITHHELD


def test_an_entry_that_does_not_follow_its_rule_is_refused() -> None:
    entry = tampered(COLLECT, [("cash", Side.DEBIT, 100), ("receivables", Side.CREDIT, 100)],
                     rule_id="books.sale.invoice")
    with pytest.raises(AccountingContractError, match="does not follow"):
        consolidate(StubLedger(BOOKS_CHART, [entry]), [COLLECT], BOOKS_MAPPING, CLOSED)


def test_a_clean_unit_is_validated() -> None:
    entry = post(COLLECT, BOOKS_CHART)
    result = consolidate(StubLedger(BOOKS_CHART, [entry]), [COLLECT], BOOKS_MAPPING, CLOSED)
    assert all(s.validated for s in (*result.components, *result.owners))


def test_period_states_are_read_from_record_to_report() -> None:
    store, entities = run_happy_path(owner_id="r2r")
    with store.transaction() as uow:
        uow.save_entity(AccountingPeriod(id="p-10", state="open",
                                         attributes={"period": "2026-10"}))
    states = read_period_states(
        store, {"2026-09": entities.period_id, "2026-10": "p-10", "2026-11": "missing"}
    )
    assert states == {"2026-09": "closed", "2026-10": "open"}
    with pytest.raises(AccountingContractError, match="not 2026-12"):
        read_period_states(store, {"2026-12": "p-10"})


def test_a_period_closed_by_record_to_report_publishes_reference_metrics() -> None:
    store, entities = run_happy_path(owner_id="r2r")
    states = read_period_states(store, {"2026-09": entities.period_id})
    effect = books_effect("sales_order", "invoice", 25_000, "1", domain="order_to_cash",
                          component_id="o2c")
    ledger = StubLedger(REFERENCE_CHART, [post(effect, REFERENCE_CHART)])
    report = financial_report(ledger, [effect], REFERENCE_STATEMENT_MAPPING, states)
    published = {(v.metric_id, v.key.component_id): v.value for v in report.published()}
    assert published[("finance.revenue", None)] == 25_000


def test_reading_period_states_writes_nothing() -> None:
    store = MemoryPersistence()
    with store.transaction() as uow:
        uow.save_entity(AccountingPeriod(id="p", state="closed", attributes={"period": "2026-09"}))
    before = store.entities()
    assert read_period_states(store, {"2026-09": "p"}) == {"2026-09": "closed"}
    assert store.entities() == before
