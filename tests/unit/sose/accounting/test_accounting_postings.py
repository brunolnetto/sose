"""Source effects, posting entries and their deterministic identities (#739, ADR-0017)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from pydantic import ValidationError

from sose.accounting import (
    REFERENCE_CHART,
    AccountingContractError,
    PostingEntry,
    Side,
    SourceEffect,
    SourceUnavailable,
    UnmappedEffect,
    ValueStatus,
    effect_id,
    entry_id,
    post,
    to_minor_units,
)

PINNED_EFFECT_ID = "0542e67c-941b-508b-ac46-0fe8369a89af"
PINNED_ENTRY_ID = "cc3863a6-2e66-54f7-b4c0-5fe0aa38d9b0"


def effect(**overrides) -> SourceEffect:
    fields = {
        "owner_id": "org-1/o2c",
        "component_id": "sales",
        "domain": "order_to_cash",
        "entity_type": "sales_order",
        "entity_id": "order-1",
        "event": "invoice",
        "source_event_id": "command-invoice-1",
        "occurred_at": datetime(2026, 9, 3, 12, tzinfo=UTC),
        "period": "2026-09",
        "currency": "USD",
        "amount_minor": 25_000,
    }
    return SourceEffect(**{**fields, **overrides})


def test_identities_are_deterministic_and_pinned() -> None:
    first, again = effect(), effect()
    assert first.effect_id == again.effect_id == effect_id(first)
    assert post(first, REFERENCE_CHART).entry_id == post(again, REFERENCE_CHART).entry_id
    assert first.effect_id == PINNED_EFFECT_ID
    assert post(first, REFERENCE_CHART).entry_id == PINNED_ENTRY_ID


@pytest.mark.parametrize(
    "field",
    ["owner_id", "component_id", "domain", "entity_type", "entity_id", "event", "source_event_id"],
)
def test_every_source_identity_part_changes_the_identity(field) -> None:
    value = "sales_order2" if field in {"domain", "entity_type", "event"} else "other"
    assert effect(**{field: value}).effect_id != effect().effect_id


def test_amount_period_and_time_are_content_not_identity() -> None:
    changed = effect(amount_minor=1, period="2026-10", occurred_at=datetime(2026, 10, 1, tzinfo=UTC))
    assert changed.effect_id == effect().effect_id
    assert post(changed, REFERENCE_CHART).content_hash != post(effect(), REFERENCE_CHART).content_hash


def test_entry_identity_uses_chart_major_only() -> None:
    minor = REFERENCE_CHART.model_copy(update={"version": "1.4"})
    major = REFERENCE_CHART.model_copy(update={"version": "2.0"})
    base = post(effect(), REFERENCE_CHART)
    assert post(effect(), minor).entry_id == base.entry_id
    assert post(effect(), minor).content_hash == base.content_hash
    assert post(effect(), major).entry_id != base.entry_id
    assert entry_id("sose.reference", 1, effect()) == base.entry_id


def test_posting_is_balanced_double_entry_with_provenance() -> None:
    entry = post(effect(), REFERENCE_CHART)
    assert entry.rule_id == "o2c.sales_order.invoice"
    assert [(line.account, line.side, line.amount_minor) for line in entry.lines] == [
        ("accounts_receivable", Side.DEBIT, 25_000),
        ("sales_revenue", Side.CREDIT, 25_000),
    ]
    assert entry.total(Side.DEBIT) == entry.total(Side.CREDIT) == entry.amount_minor
    assert entry.source == effect()
    ids = {entry.posting_id(line) for line in entry.lines}
    assert len(ids) == 2
    assert PostingEntry.model_validate_json(entry.canonical_json()) == entry


def _tampered(**changes) -> dict:
    data = post(effect(), REFERENCE_CHART).model_dump()
    data.update(changes)
    return data


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"lines": ()}, "at least one debit"),
        (
            {"lines": ({"line": 1, "account": "cash", "side": "debit", "amount_minor": 25_000},)},
            "at least one debit and one credit",
        ),
        (
            {
                "lines": (
                    {"line": 1, "account": "cash", "side": "debit", "amount_minor": 25_000},
                    {"line": 2, "account": "sales_revenue", "side": "credit", "amount_minor": 24_999},
                )
            },
            "unbalanced",
        ),
        (
            {
                "lines": (
                    {"line": 1, "account": "cash", "side": "debit", "amount_minor": 1},
                    {"line": 2, "account": "sales_revenue", "side": "credit", "amount_minor": 1},
                )
            },
            "does not reconcile with its source",
        ),
        (
            {
                "lines": (
                    {"line": 2, "account": "cash", "side": "debit", "amount_minor": 25_000},
                    {"line": 1, "account": "sales_revenue", "side": "credit", "amount_minor": 25_000},
                )
            },
            "numbered",
        ),
        ({"entry_id": "not-derived"}, "deterministic identity"),
    ],
)
def test_malformed_entries_are_rejected(changes, message) -> None:
    with pytest.raises(ValidationError, match=message):
        PostingEntry.model_validate(_tampered(**changes), strict=False)


def test_entry_without_source_amount_is_rejected() -> None:
    data = _tampered()
    data["source"]["amount_minor"] = None
    with pytest.raises(ValidationError, match="recorded amount"):
        PostingEntry.model_validate(data, strict=False)


def test_missing_source_amount_is_never_posted_as_zero() -> None:
    missing = effect(amount_minor=None)
    assert not missing.available
    with pytest.raises(SourceUnavailable, match="recorded no amount"):
        post(missing, REFERENCE_CHART)


def test_unmapped_event_is_not_posted() -> None:
    with pytest.raises(UnmappedEffect, match="order_to_cash.sales_order.ship"):
        post(effect(event="ship"), REFERENCE_CHART)


def test_currency_must_be_in_the_chart() -> None:
    with pytest.raises(AccountingContractError, match="EUR"):
        post(effect(currency="EUR"), REFERENCE_CHART)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("amount_minor", 0),
        ("amount_minor", -5),
        ("amount_minor", 10.0),
        ("amount_minor", True),
        ("period", "2026-13"),
        ("period", "2026-9"),
        ("currency", "usd"),
        ("occurred_at", datetime(2026, 9, 3)),
        ("owner_id", ""),
        ("value_status", "estimated"),
    ],
)
def test_effect_schema(field, value) -> None:
    with pytest.raises(ValidationError):
        effect(**{field: value})


def test_effect_time_is_normalized_to_utc_and_status_defaults_to_observed() -> None:
    local = datetime(2026, 9, 3, 9, tzinfo=timezone(timedelta(hours=-3)))
    assert effect(occurred_at=local).occurred_at == datetime(2026, 9, 3, 12, tzinfo=UTC)
    assert effect().value_status is ValueStatus.OBSERVED
    assert effect(value_status=ValueStatus.ASSUMED).value_status is ValueStatus.ASSUMED


@pytest.mark.parametrize(
    ("value", "exponent", "expected"),
    [
        (1000.0, 2, 100_000),
        (1000.1, 2, 100_010),
        (0.07, 2, 7),
        ("12.34", 2, 1234),
        (Decimal("5.00"), 0, 5),
        (7, 3, 7000),
    ],
)
def test_to_minor_units_is_exact(value, exponent, expected) -> None:
    assert to_minor_units(value, exponent) == expected


@pytest.mark.parametrize(
    ("value", "message"),
    [
        (0.125, "decimal places"),
        (float("nan"), "finite"),
        (float("inf"), "finite"),
        ("Infinity", "finite"),
        ("abc", "not a decimal"),
        (True, "bool"),
    ],
)
def test_to_minor_units_refuses_rounding_and_non_numbers(value, message) -> None:
    with pytest.raises(AccountingContractError, match=message):
        to_minor_units(value, 2)
