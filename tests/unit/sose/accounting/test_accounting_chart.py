"""Chart of accounts v1: schema, versioning and source mapping (#739, ADR-0017)."""

from __future__ import annotations

import importlib
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from sose.accounting import (
    CONTRACT,
    CONTRACT_VERSION,
    NORMAL_SIDE,
    REFERENCE_CHART,
    Account,
    AccountingContractError,
    AccountType,
    ChartOfAccounts,
    PostingRule,
    Side,
    check_compatible,
    parse_chart,
)
from sose.persistence.memory import MemoryPersistence

PINNED_REFERENCE_FINGERPRINT = (
    "sha256:61d64c9ab2026cfe3eb751abc4758c1668bb9362a92205f70218c52610f810cf"
)


def _doc() -> dict:
    return REFERENCE_CHART.model_dump(mode="json")


def _rule(**overrides) -> PostingRule:
    fields = {
        "rule_id": "o2c.receivable.refund",
        "domain": "order_to_cash",
        "entity_type": "receivable",
        "event": "refund",
        "debit": "sales_revenue",
        "credit": "cash",
        "description": "A refund reverses revenue and pays cash.",
    }
    return PostingRule(**{**fields, **overrides})


def _next(**changes) -> ChartOfAccounts:
    return REFERENCE_CHART.model_copy(update={"version": "1.1", **changes})


def test_reference_chart_is_versioned_and_pinned() -> None:
    assert (CONTRACT, CONTRACT_VERSION) == ("sose.accounting-postings", "1.0")
    assert REFERENCE_CHART.chart_id == "sose.reference"
    assert REFERENCE_CHART.version == "1.0"
    assert REFERENCE_CHART.major == 1
    assert REFERENCE_CHART.recognition_basis == "accrual"
    # Editing the v1 chart in place is forbidden: a change is a new version.
    assert REFERENCE_CHART.fingerprint() == PINNED_REFERENCE_FINGERPRINT


def test_chart_round_trips_through_json_and_mapping() -> None:
    assert parse_chart(REFERENCE_CHART.canonical_json()) == REFERENCE_CHART
    assert parse_chart(_doc()) == REFERENCE_CHART
    assert parse_chart(REFERENCE_CHART.canonical_json().encode()) == REFERENCE_CHART


@pytest.mark.parametrize(
    ("path", "value", "message"),
    [
        (("version",), "1", "version"),
        (("version",), "01.0", "version"),
        (("currencies",), {}, "at least one currency"),
        (("currencies",), {"usd": 2}, "currencies"),
        (("currencies",), {"USD": 5}, "currencies"),
        (("recognition_basis",), "cash", "recognition_basis"),
        (("contract_version",), "2.0", "contract_version"),
        (("accounts", 0, "code"), "2000", "asset account codes start with 1"),
        (("accounts", 3, "cash"), True, "only an asset account"),
        (("accounts", 1, "key"), "cash", "duplicate account key"),
        (("accounts", 1, "code"), "1000", "duplicate account code"),
        (("rules", 1, "rule_id"), "o2c.sales_order.invoice", "duplicate rule id"),
        (("rules", 0, "debit"), "inventory", "unknown account"),
        (("rules", 0, "credit"), "accounts_receivable", "same account"),
        (("rules", 0, "debit"), "cash", "revenue against cash"),
        (("extra",), 1, "extra"),
    ],
)
def test_invalid_charts_are_rejected(path, value, message) -> None:
    doc = _doc()
    target = doc
    for part in path[:-1]:
        target = target[part]
    target[path[-1]] = value
    with pytest.raises(AccountingContractError, match=message):
        parse_chart(doc)


def test_one_rule_per_source_event() -> None:
    doc = _doc()
    doc["rules"].append({**doc["rules"][0], "rule_id": "o2c.invoice.again"})
    with pytest.raises(AccountingContractError, match="duplicate rule source"):
        parse_chart(doc)


def test_account_semantics() -> None:
    assert NORMAL_SIDE[AccountType.ASSET] is Side.DEBIT
    assert REFERENCE_CHART.account("cash").cash
    assert REFERENCE_CHART.account("sales_revenue").normal_side is Side.CREDIT
    with pytest.raises(AccountingContractError, match="not in chart"):
        REFERENCE_CHART.account("inventory")
    with pytest.raises(ValidationError):
        Account(key="x", code="1999", name=" ", type=AccountType.ASSET)


def test_currency_exponent_is_declared_not_assumed() -> None:
    assert REFERENCE_CHART.exponent("USD") == 2
    with pytest.raises(AccountingContractError, match="EUR"):
        REFERENCE_CHART.exponent("EUR")


def test_rule_lookup_by_source_event() -> None:
    rule = REFERENCE_CHART.rule_for("order_to_cash", "sales_order", "invoice")
    assert rule is not None and (rule.debit, rule.credit) == ("accounts_receivable", "sales_revenue")
    assert REFERENCE_CHART.rule_for("order_to_cash", "sales_order", "ship") is None


def test_revenue_recognition_and_cash_receipt_are_separate_rules() -> None:
    cash = {a.key for a in REFERENCE_CHART.accounts if a.cash}
    revenue = {a.key for a in REFERENCE_CHART.accounts if a.type is AccountType.REVENUE}
    for rule in REFERENCE_CHART.rules:
        assert not (rule.credit in revenue and rule.debit in cash)


def test_reference_rules_name_real_domain_events() -> None:
    """Every rule maps an event the domain's own StateChart defines."""
    for rule in REFERENCE_CHART.rules:
        module = importlib.import_module(f"sose.examples.{rule.domain}.definition")
        definition = module.definition
        _, engine = definition.build_runtime(
            MemoryPersistence(),
            definition.config_model(),
            datetime(2026, 9, 1, tzinfo=UTC),
            0,
            "owner",
        )
        chart = engine.registry.get(rule.entity_type).chart_factory
        assert rule.event in {event.id for event in chart.events}, rule.rule_id


def test_minor_version_may_only_add() -> None:
    refund = _rule()
    extra = Account(key="inventory", code="1300", name="Inventory", type=AccountType.ASSET)
    added = _next(
        rules=(*REFERENCE_CHART.rules, refund),
        accounts=(*REFERENCE_CHART.accounts, extra),
        currencies={"USD": 2, "BRL": 2},
    )
    check_compatible(REFERENCE_CHART, added)

    renamed = REFERENCE_CHART.accounts[0].model_copy(update={"name": "Cash at bank"})
    with pytest.raises(AccountingContractError, match="only adds"):
        check_compatible(REFERENCE_CHART, _next(accounts=(renamed, *REFERENCE_CHART.accounts[1:])))
    with pytest.raises(AccountingContractError, match="only adds"):
        check_compatible(REFERENCE_CHART, _next(rules=REFERENCE_CHART.rules[1:]))
    with pytest.raises(AccountingContractError, match="only adds"):
        check_compatible(REFERENCE_CHART, _next(currencies={"USD": 3}))


def test_major_version_may_change_and_ids_and_order_are_checked() -> None:
    check_compatible(REFERENCE_CHART, _next(version="2.0", rules=REFERENCE_CHART.rules[1:]))
    with pytest.raises(AccountingContractError, match="increase"):
        check_compatible(REFERENCE_CHART, REFERENCE_CHART)
    with pytest.raises(AccountingContractError, match="chart_id"):
        check_compatible(REFERENCE_CHART, _next(chart_id="other"))
