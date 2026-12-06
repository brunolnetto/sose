"""Idempotent recording, balances and reconciliation of postings (#739, ADR-0017)."""

from __future__ import annotations

import random
from datetime import UTC, datetime

import pytest

from sose.accounting import (
    REFERENCE_CHART,
    AccountBalance,
    AccountingContractError,
    BalanceKey,
    PostingConflict,
    PostingEntry,
    PostingLedger,
    PostingRule,
    ReconciliationStatus,
    RecordOutcome,
    SourceEffect,
    ValueStatus,
    post,
    reconcile,
    trial_balance,
)

T0 = datetime(2026, 9, 3, tzinfo=UTC)


def effect(domain, entity_type, entity_id, event, amount, **overrides) -> SourceEffect:
    fields = {
        "owner_id": "org-1",
        "component_id": domain,
        "domain": domain,
        "entity_type": entity_type,
        "entity_id": entity_id,
        "event": event,
        "source_event_id": f"{entity_id}:{event}",
        "occurred_at": T0,
        "period": "2026-09",
        "currency": "USD",
        "amount_minor": amount,
    }
    return SourceEffect(**{**fields, **overrides})


def multi_domain_effects() -> list[SourceEffect]:
    return [
        effect("order_to_cash", "sales_order", "order-1", "invoice", 25_000),
        effect("order_to_cash", "receivable", "receivable-1", "collect", 25_000),
        effect("order_to_cash", "sales_order", "order-2", "invoice", 10_050),
        effect("credit_loans", "loan", "loan-1", "disburse", 120_000),
        effect("credit_loans", "loan_payment", "payment-1", "post", 11_000),
    ]


def ledger_with(effects) -> PostingLedger:
    ledger = PostingLedger(REFERENCE_CHART)
    ledger.record_all(post(e, REFERENCE_CHART) for e in effects)
    return ledger


def key(component: str, **overrides) -> BalanceKey:
    fields = {
        "owner_id": "org-1",
        "component_id": component,
        "period": "2026-09",
        "currency": "USD",
        "value_status": ValueStatus.OBSERVED,
    }
    return BalanceKey(**{**fields, **overrides})


def test_identical_duplicate_is_idempotent() -> None:
    ledger = PostingLedger(REFERENCE_CHART)
    entry = post(multi_domain_effects()[0], REFERENCE_CHART)
    assert ledger.record(entry) is RecordOutcome.APPLIED
    assert ledger.record(entry) is RecordOutcome.DUPLICATE
    assert ledger.record(post(multi_domain_effects()[0], REFERENCE_CHART)) is RecordOutcome.DUPLICATE
    assert ledger.entries() == (entry,)
    assert ledger.get(entry.entry_id) == entry


def test_same_identity_with_different_content_is_rejected() -> None:
    ledger = ledger_with(multi_domain_effects()[:1])
    before = ledger.entries()
    changed = effect("order_to_cash", "sales_order", "order-1", "invoice", 24_999)
    with pytest.raises(PostingConflict, match="already recorded"):
        ledger.record(post(changed, REFERENCE_CHART))
    assert ledger.entries() == before


def test_replay_after_restart_is_order_independent_and_adds_nothing() -> None:
    effects = multi_domain_effects()
    first = ledger_with(effects)
    stored = [entry.canonical_json() for entry in first.entries()]

    restarted = PostingLedger(REFERENCE_CHART)
    restored = [PostingEntry.model_validate_json(text) for text in stored]
    random.Random(7).shuffle(restored)
    assert restarted.record_all(restored) == {RecordOutcome.APPLIED: 5, RecordOutcome.DUPLICATE: 0}
    replayed = [post(e, REFERENCE_CHART) for e in reversed(effects)]
    assert restarted.record_all(replayed) == {RecordOutcome.APPLIED: 0, RecordOutcome.DUPLICATE: 5}
    assert restarted.entries() == first.entries()
    assert restarted.balances() == first.balances()


def test_entries_of_another_chart_or_mapping_are_refused() -> None:
    ledger = PostingLedger(REFERENCE_CHART)
    other = REFERENCE_CHART.model_copy(update={"chart_id": "other"})
    with pytest.raises(AccountingContractError, match="ledger uses"):
        ledger.record(post(multi_domain_effects()[0], other))
    major = REFERENCE_CHART.model_copy(update={"version": "2.0"})
    with pytest.raises(AccountingContractError, match="ledger uses"):
        ledger.record(post(multi_domain_effects()[0], major))

    remapped = PostingRule(
        **{**REFERENCE_CHART.rules[0].model_dump(), "debit": "loans_receivable"}
    )
    bypass = REFERENCE_CHART.model_copy(update={"rules": (remapped, *REFERENCE_CHART.rules[1:])})
    with pytest.raises(AccountingContractError, match="not the sose.reference projection"):
        ledger.record(post(multi_domain_effects()[0], bypass))
    assert ledger.entries() == ()


def test_entries_from_a_minor_version_are_duplicates_not_conflicts() -> None:
    ledger = ledger_with(multi_domain_effects())
    minor = REFERENCE_CHART.model_copy(update={"version": "1.1"})
    newer = PostingLedger(minor)
    newer.record_all(ledger.entries())
    again = [post(e, minor) for e in multi_domain_effects()]
    assert newer.record_all(again) == {RecordOutcome.APPLIED: 0, RecordOutcome.DUPLICATE: 5}


def test_balances_debit_equals_credit_per_owner_component_period_currency() -> None:
    ledger = ledger_with(multi_domain_effects())
    balances = ledger.balances()
    assert balances[key("order_to_cash")] == {
        "accounts_receivable": AccountBalance(35_050, 25_000),
        "cash": AccountBalance(25_000, 0),
        "sales_revenue": AccountBalance(0, 35_050),
    }
    assert balances[key("credit_loans")]["cash"].net_debit_minor == 11_000 - 120_000
    assert ledger.trial_balance() == {key("credit_loans"): 131_000, key("order_to_cash"): 60_050}


def test_periods_currencies_and_assumed_values_are_never_summed_together() -> None:
    effects = [
        effect("order_to_cash", "sales_order", "a", "invoice", 100),
        effect("order_to_cash", "sales_order", "b", "invoice", 200, period="2026-10"),
        effect("order_to_cash", "sales_order", "c", "invoice", 300, currency="BRL"),
        effect("order_to_cash", "sales_order", "d", "invoice", 400,
               value_status=ValueStatus.ASSUMED),
    ]
    chart = REFERENCE_CHART.model_copy(update={"currencies": {"USD": 2, "BRL": 2}})
    ledger = PostingLedger(chart)
    ledger.record_all(post(e, chart) for e in effects)
    assert sorted(ledger.trial_balance().values()) == [100, 200, 300, 400]
    assert key("order_to_cash", value_status=ValueStatus.ASSUMED) in ledger.balances()


def test_trial_balance_detects_an_unbalanced_unit() -> None:
    broken = {key("x"): {"cash": AccountBalance(10, 0), "sales_revenue": AccountBalance(0, 9)}}
    with pytest.raises(AccountingContractError, match="does not balance"):
        trial_balance(broken)


def test_reconciliation_matches_source_effects() -> None:
    effects = multi_domain_effects()
    report = reconcile(effects + effects[:2], ledger_with(effects))
    assert report.ok
    assert {item.status for item in report.items} == {ReconciliationStatus.RECONCILED}
    totals = {total.key: total for total in report.totals}
    assert totals[key("order_to_cash")].source_minor == 60_050
    assert totals[key("order_to_cash")].posted_minor == 60_050
    assert all(total.reconciled for total in report.totals)


def test_reconciliation_reports_every_gap_without_inventing_values() -> None:
    posted = multi_domain_effects()
    ledger = ledger_with(posted)
    missing_amount = effect("order_to_cash", "sales_order", "order-3", "invoice", None)
    unmapped = effect("order_to_cash", "sales_order", "order-1", "ship", 25_000)
    unposted = effect("credit_loans", "loan_payment", "payment-2", "post", 11_000)
    mismatched = effect("credit_loans", "loan", "loan-1", "disburse", 100_000)
    effects = [*posted[:3], posted[4], missing_amount, unmapped, unposted, mismatched]

    report = reconcile(effects, ledger)
    status = {item.effect_id: item.status for item in report.items}
    assert status[missing_amount.effect_id] is ReconciliationStatus.UNAVAILABLE
    assert status[unmapped.effect_id] is ReconciliationStatus.UNMAPPED
    assert status[unposted.effect_id] is ReconciliationStatus.UNPOSTED
    assert status[mismatched.effect_id] is ReconciliationStatus.MISMATCHED
    assert report.orphan_entry_ids == ()
    assert not report.ok

    totals = {total.key: total for total in report.totals}
    o2c = totals[key("order_to_cash")]
    assert (o2c.source_minor, o2c.unavailable, o2c.unmapped) == (None, 1, 1)
    assert not o2c.reconciled
    loans = totals[key("credit_loans")]
    assert (loans.source_minor, loans.posted_minor) == (122_000, 131_000)
    item = next(i for i in report.items if i.effect_id == missing_amount.effect_id)
    assert (item.source_minor, item.posted_minor) == (None, None)


def test_reconciliation_flags_entries_without_a_source_effect() -> None:
    effects = multi_domain_effects()
    report = reconcile(effects[1:], ledger_with(effects))
    assert report.orphan_entry_ids == (post(effects[0], REFERENCE_CHART).entry_id,)
    assert not report.ok


def test_conflicting_source_reports_are_rejected() -> None:
    first = multi_domain_effects()[0]
    second = effect("order_to_cash", "sales_order", "order-1", "invoice", 1)
    with pytest.raises(AccountingContractError, match="different content"):
        reconcile([first, second], ledger_with([first]))


def test_refund_is_a_separate_mapped_event_that_reverses_revenue() -> None:
    refund = PostingRule(
        rule_id="o2c.receivable.refund",
        domain="order_to_cash",
        entity_type="receivable",
        event="refund",
        debit="sales_revenue",
        credit="cash",
        description="Test-only refund rule.",
    )
    chart = REFERENCE_CHART.model_copy(
        update={"version": "1.1", "rules": (*REFERENCE_CHART.rules, refund)}
    )
    effects = [
        effect("order_to_cash", "sales_order", "order-1", "invoice", 25_000),
        effect("order_to_cash", "receivable", "receivable-1", "collect", 25_000),
        effect("order_to_cash", "receivable", "receivable-1", "refund", 5_000),
    ]
    ledger = PostingLedger(chart)
    ledger.record_all(post(e, chart) for e in effects)
    balances = ledger.balances()[key("order_to_cash")]
    assert balances["sales_revenue"] == AccountBalance(5_000, 25_000)
    assert balances["cash"].net_debit_minor == 20_000
    assert reconcile(effects, ledger).ok
