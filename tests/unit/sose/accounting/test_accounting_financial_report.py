"""Per-period P&L, margins, EBITDA, cash flow, burn and runway from postings (#740)."""

from __future__ import annotations

from fractions import Fraction

import pytest

from sose.accounting import (
    REFERENCE_CHART,
    REFERENCE_STATEMENT_MAPPING,
    AccountingContractError,
    FigureStatus,
    IssueKind,
    OpeningCash,
    PnlLine,
    StatementKey,
    ValueStatus,
    consolidate,
    financial_report,
    post,
)
from sose.accounting.financial_report import next_period
from tests.support.financial_books import (
    BOOKS_MAPPING,
    CLOSED,
    books_effect,
    ledger_of,
    october,
    september,
)

USD = ValueStatus.OBSERVED


def owner(period: str = "2026-09", currency: str = "USD", status=USD, org="org-1") -> StatementKey:
    return StatementKey(org, period, currency, status, None)


def component(name: str, period: str = "2026-09") -> StatementKey:
    return StatementKey("org-1", period, "USD", USD, name)


def report(effects, period_states=CLOSED, opening=(), ledger=None):
    ledger = ledger_of(effects) if ledger is None else ledger
    return financial_report(ledger, effects, BOOKS_MAPPING, period_states, opening)


def values(rep, key) -> dict:
    return {v.metric_id: v.value for v in rep.values if v.key == key}


def statuses(rep, key) -> dict:
    return {v.metric_id: v.status for v in rep.values if v.key == key}


def opening(period: str, amount: int, **overrides) -> OpeningCash:
    fields = {"owner_id": "org-1", "period": period, "currency": "USD",
              "amount_minor": amount, "source": "bank statement"}
    return OpeningCash(**{**fields, **overrides})


def test_known_case_formulas_for_the_owner() -> None:
    rep = report(september(), opening=[opening("2026-09", 100_000)])
    assert values(rep, owner()) == {
        "finance.revenue": 100_000,
        "finance.cash_received": 110_000,
        "finance.net_cash_movement": 45_000,
        "finance.gross_profit": 60_000,
        "finance.gross_margin": Fraction(3, 5),
        "finance.ebitda": 40_000,
        "finance.ebitda_margin": Fraction(2, 5),
        "finance.operating_income": 35_000,
        "finance.operating_margin": Fraction(7, 20),
        "finance.net_income": 27_000,
        "finance.net_margin": Fraction(27, 100),
        "finance.operating_cash_flow": 10_000,
        "finance.free_cash_flow": -5_000,
        "finance.burn_rate": -45_000,
        "finance.cash_balance": 145_000,
        "finance.runway": None,
    }
    runway = rep.value("finance.runway", owner())
    assert runway.status is FigureStatus.UNDEFINED and "positive burn" in runway.reason
    balance = rep.value("finance.cash_balance", owner())
    assert balance.input_source == "bank statement"


def test_revenue_and_cash_received_are_separate_figures() -> None:
    effects = [books_effect("sale", "invoice", 100_000, "1"),
               books_effect("receivable", "collect", 25_000, "1")]
    got = values(report(effects), owner())
    assert (got["finance.revenue"], got["finance.cash_received"]) == (100_000, 25_000)


def test_owner_adds_each_component_once_and_keeps_provenance() -> None:
    rep = report(september())
    consolidation = rep.consolidation
    owners = {s.key: s for s in consolidation.owners}
    parts = [s for s in consolidation.components if s.key.owner_id == "org-1"]
    whole = owners[owner()]
    assert whole.components == ("finance", "ops", "sales")
    assert sorted(whole.entry_ids) == sorted(e for p in parts for e in p.entry_ids)
    assert len(set(whole.entry_ids)) == len(whole.entry_ids) == 12
    for line in PnlLine:
        assert whole.pnl[line] == sum(p.pnl[line] for p in parts)
    assert whole.cash_inflow_minor == sum(p.cash_inflow_minor for p in parts)
    assert values(rep, component("sales"))["finance.revenue"] == 100_000
    assert values(rep, component("ops"))["finance.revenue"] == 0
    assert rep.value("finance.revenue", owner()).components == ("finance", "ops", "sales")


def test_covered_line_without_postings_is_zero_and_margin_is_undefined() -> None:
    rep = report(october(), opening=[opening("2026-10", 145_000)])
    got = values(rep, owner("2026-10"))
    assert got["finance.revenue"] == 0
    assert got["finance.ebitda"] == -30_000
    assert got["finance.burn_rate"] == 20_000
    assert got["finance.cash_balance"] == 125_000
    assert got["finance.runway"] == Fraction(25, 4)
    margin = rep.value("finance.gross_margin", owner("2026-10"))
    assert margin.status is FigureStatus.UNDEFINED and margin.value is None


def test_runway_is_undefined_when_closing_cash_is_negative() -> None:
    rep = report(october(), opening=[opening("2026-10", -1)])
    runway = rep.value("finance.runway", owner("2026-10"))
    assert runway.status is FigureStatus.UNDEFINED and "closing cash" in runway.reason


def test_not_derivable_metrics_are_none_never_zero() -> None:
    effects = [
        books_effect("sales_order", "invoice", 1_000, "r", domain="order_to_cash",
                     component_id="o2c"),
    ]
    ledger = ledger_of(effects, REFERENCE_CHART)
    rep = financial_report(ledger, effects, REFERENCE_STATEMENT_MAPPING, CLOSED)
    for value in rep.values:
        if rep.derivability(value.metric_id) == "not_derivable":
            assert value.status is FigureStatus.NOT_DERIVABLE
            assert value.value is None and "maps no" in value.reason
    assert rep.value("finance.revenue", owner()).value == 1_000
    assert "cost_of_goods_sold" not in rep.consolidation.owners[0].pnl
    assert len(rep.published()) == 6  # 3 computable metrics x (component + owner)
    with pytest.raises(KeyError):
        rep.derivability("finance.nope")
    with pytest.raises(KeyError):
        rep.value("finance.revenue", owner("2030-01"))


def test_currencies_periods_and_value_statuses_are_never_added() -> None:
    effects = [
        *september(),
        books_effect("sale", "invoice", 7_000, "eur", currency="EUR"),
        books_effect("sale", "invoice", 3_000, "assumed", value_status=ValueStatus.ASSUMED),
        *october(),
    ]
    rep = report(effects)
    revenue = {v.key: v.value for v in rep.values
               if v.metric_id == "finance.revenue" and v.key.component_id is None}
    assert revenue == {
        owner(): 100_000,
        owner(status=ValueStatus.ASSUMED): 3_000,
        owner(currency="EUR"): 7_000,
        owner("2026-10"): 0,
    }


@pytest.mark.parametrize(
    ("states", "kind"),
    [({}, IssueKind.PERIOD_UNBOUND),
     ({"2026-09": "open"}, IssueKind.PERIOD_NOT_CLOSED),
     ({"2026-09": "close_ready"}, IssueKind.PERIOD_NOT_CLOSED),
     ({"2026-09": "reopened"}, IssueKind.PERIOD_NOT_CLOSED)],
)
def test_metrics_wait_for_the_r2r_period_close(states, kind) -> None:
    rep = report(september(), period_states=states)
    assert rep.published() == ()
    revenue = rep.value("finance.revenue", owner())
    assert revenue.status is FigureStatus.WITHHELD and kind in revenue.reason
    assert revenue.value is None


def test_an_unposted_collection_withholds_cash_figures_only() -> None:
    effects = september()
    ledger = ledger_of([e for e in effects if e.event != "collect"])
    got = statuses(report(effects, ledger=ledger), owner())
    assert got["finance.revenue"] is FigureStatus.PUBLISHED
    assert got["finance.ebitda"] is FigureStatus.PUBLISHED
    assert got["finance.cash_received"] is FigureStatus.WITHHELD
    assert got["finance.burn_rate"] is FigureStatus.WITHHELD
    assert statuses(report(effects, ledger=ledger), component("ops"))[
        "finance.cash_received"] is FigureStatus.PUBLISHED


def test_an_unavailable_amount_withholds_the_lines_it_feeds() -> None:
    effects = [*september(), books_effect("shipment", "cost", None, "2", component_id="ops")]
    rep = report(effects)
    got = statuses(rep, owner())
    assert got["finance.revenue"] is FigureStatus.PUBLISHED
    assert got["finance.gross_profit"] is FigureStatus.WITHHELD
    assert got["finance.net_margin"] is FigureStatus.WITHHELD
    assert got["finance.cash_received"] is FigureStatus.PUBLISHED
    assert "unavailable" in rep.value("finance.gross_profit", owner()).reason


def test_mismatched_and_orphan_entries_are_withheld() -> None:
    effects = september()
    ledger = ledger_of(effects)
    changed = [e.model_copy(update={"amount_minor": 99}) if e.event == "invoice" else e
               for e in effects if e.event != "draw"]
    rep = report(changed, ledger=ledger)
    got = statuses(rep, owner())
    assert got["finance.revenue"] is FigureStatus.WITHHELD
    assert "mismatched" in rep.value("finance.revenue", owner()).reason
    assert got["finance.cash_received"] is FigureStatus.WITHHELD
    assert "no source effect" in rep.value("finance.cash_received", owner()).reason
    assert got["finance.gross_profit"] is FigureStatus.WITHHELD


def test_a_mismatched_period_withholds_both_periods() -> None:
    effects = september()
    ledger = ledger_of(effects)
    moved = [e.model_copy(update={"period": "2026-10"}) if e.event == "invoice" else e
             for e in effects]
    rep = report(moved, ledger=ledger)
    for period in ("2026-09", "2026-10"):
        revenue = rep.value("finance.revenue", owner(period))
        assert revenue.status is FigureStatus.WITHHELD and "mismatched" in revenue.reason


def test_unmapped_effects_are_counted_and_do_not_block() -> None:
    effects = [*september(), books_effect("refund", "issue", 500, "1")]
    rep = report(effects)
    assert rep.consolidation.owners[0].unmapped_effects == 1
    assert statuses(rep, owner())["finance.revenue"] is FigureStatus.PUBLISHED


def test_the_same_source_fact_from_two_components_is_not_counted_twice() -> None:
    first = books_effect("sale", "invoice", 1_000, "dup")
    effects = [first, first.model_copy(update={"component_id": "shop"})]
    rep = report(effects)
    assert statuses(rep, component("sales"))["finance.revenue"] is FigureStatus.PUBLISHED
    revenue = rep.value("finance.revenue", owner())
    assert revenue.status is FigureStatus.WITHHELD
    assert IssueKind.DUPLICATE_SOURCE in revenue.reason


def test_opening_cash_is_an_owner_input_of_the_same_unit() -> None:
    rep = report(september(), opening=[opening("2026-09", 1, value_status=ValueStatus.ASSUMED)])
    balance = rep.value("finance.cash_balance", owner())
    assert balance.status is FigureStatus.MISSING_INPUT and balance.value is None
    part = rep.value("finance.cash_balance", component("sales"))
    assert part.status is FigureStatus.MISSING_INPUT and "owner-level" in part.reason
    with pytest.raises(AccountingContractError, match="two opening"):
        report(september(), opening=[opening("2026-09", 1), opening("2026-09", 2)])


def test_consecutive_openings_must_roll_forward() -> None:
    effects = [*september(), *october()]
    good = report(effects, opening=[opening("2026-09", 100_000), opening("2026-10", 145_000)])
    assert good.value("finance.runway", owner("2026-10")).value == Fraction(25, 4)
    bad = report(effects, opening=[opening("2026-09", 100_000), opening("2026-10", 1)])
    for period in ("2026-09", "2026-10"):
        balance = bad.value("finance.cash_balance", owner(period))
        assert balance.status is FigureStatus.WITHHELD
        assert IssueKind.CASH_DISCONTINUITY in balance.reason
    assert bad.value("finance.burn_rate", owner("2026-10")).status is FigureStatus.PUBLISHED


def test_consolidation_is_read_only_and_deterministic() -> None:
    effects = september()
    ledger = ledger_of(effects)
    before = ledger.entries()
    first = consolidate(ledger, reversed(effects), BOOKS_MAPPING, CLOSED)
    assert ledger.entries() == before
    assert first == consolidate(ledger, effects, BOOKS_MAPPING, CLOSED)


def test_conflicting_source_effects_are_refused() -> None:
    effects = september()
    with pytest.raises(AccountingContractError, match="different content"):
        report([*effects, effects[0].model_copy(update={"amount_minor": 1})],
               ledger=ledger_of(effects))


def test_mapping_must_match_the_ledger_chart() -> None:
    with pytest.raises(AccountingContractError, match="is for"):
        financial_report(ledger_of(september()), [], REFERENCE_STATEMENT_MAPPING, CLOSED)


def test_next_period_rolls_over_the_year() -> None:
    assert next_period("2026-09") == "2026-10"
    assert next_period("2026-12") == "2027-01"


def test_reference_chart_report_from_o2c_and_loan_effects() -> None:
    def ref(domain, entity, event, amount, ref):
        return books_effect(entity, event, amount, ref, domain=domain, component_id=domain)

    effects = [
        ref("order_to_cash", "sales_order", "invoice", 25_000, "1"),
        ref("order_to_cash", "receivable", "collect", 20_000, "1"),
        ref("credit_loans", "loan", "disburse", 5_000, "1"),
    ]
    ledger = ledger_of(effects, REFERENCE_CHART)
    assert [post(e, REFERENCE_CHART) for e in effects]
    rep = financial_report(ledger, effects, REFERENCE_STATEMENT_MAPPING, CLOSED)
    got = values(rep, owner())
    assert (got["finance.revenue"], got["finance.cash_received"],
            got["finance.net_cash_movement"]) == (25_000, 20_000, 15_000)
    assert got["finance.burn_rate"] is None and got["finance.ebitda"] is None
