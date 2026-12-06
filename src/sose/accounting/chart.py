"""The versioned chart of accounts and its source mapping (ADR-0017 sections 1-3).

A chart declares the accounts, the currencies with their minor-unit exponent, the
recognition basis and the posting rules that map one domain event to one balanced
debit/credit pair. Pure: no persistence, no I/O.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

CONTRACT = "sose.accounting-postings"
CONTRACT_VERSION = "1.0"

STRICT = ConfigDict(extra="forbid", frozen=True, strict=True)
Slug = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_.-]*$", max_length=64)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Version = Annotated[str, StringConstraints(pattern=r"^[1-9][0-9]*\.(0|[1-9][0-9]*)$")]
CurrencyCode = Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
AccountCode = Annotated[str, StringConstraints(pattern=r"^[1-9][0-9]{3}$")]


class AccountingContractError(ValueError):
    """A chart, effect, posting or ledger operation breaks the posting contract."""


class AccountType(StrEnum):
    ASSET = "asset"
    LIABILITY = "liability"
    EQUITY = "equity"
    REVENUE = "revenue"
    EXPENSE = "expense"


class Side(StrEnum):
    DEBIT = "debit"
    CREDIT = "credit"


NORMAL_SIDE: dict[AccountType, Side] = {
    AccountType.ASSET: Side.DEBIT,
    AccountType.EXPENSE: Side.DEBIT,
    AccountType.LIABILITY: Side.CREDIT,
    AccountType.EQUITY: Side.CREDIT,
    AccountType.REVENUE: Side.CREDIT,
}
"""The side that increases an account of each type."""

_CODE_PREFIX: dict[AccountType, str] = {
    AccountType.ASSET: "1",
    AccountType.LIABILITY: "2",
    AccountType.EQUITY: "3",
    AccountType.REVENUE: "4",
    AccountType.EXPENSE: "5",
}


class Account(BaseModel):
    """One account. ``cash`` marks cash and cash equivalents (the cash-flow scope)."""

    model_config = STRICT
    key: Slug
    code: AccountCode
    name: Text
    type: AccountType
    cash: bool = False

    @model_validator(mode="after")
    def _consistent(self) -> Account:
        if not self.code.startswith(_CODE_PREFIX[self.type]):
            raise ValueError(f"{self.type} account codes start with {_CODE_PREFIX[self.type]}")
        if self.cash and self.type is not AccountType.ASSET:
            raise ValueError("only an asset account can be a cash account")
        return self

    @property
    def normal_side(self) -> Side:
        return NORMAL_SIDE[self.type]


class PostingRule(BaseModel):
    """Map one domain event to one debit and one credit of the effect's amount.

    The rule names the source fact (``domain``, ``entity_type``, ``event``) exactly as
    the domain's StateChart records it. It never reads or infers an amount: the
    domain adapter supplies the amount the domain persisted.
    """

    model_config = STRICT
    rule_id: Slug
    domain: Slug
    entity_type: Slug
    event: Slug
    debit: Slug
    credit: Slug
    description: Text

    @property
    def source_key(self) -> tuple[str, str, str]:
        return (self.domain, self.entity_type, self.event)


class ChartOfAccounts(BaseModel):
    """A versioned chart: accounts, currencies, recognition basis and source mapping.

    A minor version only adds accounts, currencies or rules; anything else is a new
    major (see :func:`check_compatible`). Posting identities use the major only.
    """

    model_config = STRICT
    contract: Literal["sose.accounting-postings"] = CONTRACT
    contract_version: Literal["1.0"] = CONTRACT_VERSION
    chart_id: Slug
    version: Version
    recognition_basis: Literal["accrual"] = "accrual"
    currencies: Mapping[CurrencyCode, Annotated[int, Field(ge=0, le=4)]]
    accounts: tuple[Account, ...]
    rules: tuple[PostingRule, ...] = ()

    @model_validator(mode="after")
    def _valid(self) -> ChartOfAccounts:
        if not self.currencies:
            raise ValueError("a chart declares at least one currency")
        _unique([account.key for account in self.accounts], "account key")
        _unique([account.code for account in self.accounts], "account code")
        _unique([rule.rule_id for rule in self.rules], "rule id")
        _unique([rule.source_key for rule in self.rules], "rule source (domain, entity, event)")
        accounts = {account.key: account for account in self.accounts}
        for rule in self.rules:
            _check_rule(rule, accounts)
        return self

    @property
    def major(self) -> int:
        return int(self.version.split(".", 1)[0])

    def account(self, key: str) -> Account:
        for account in self.accounts:
            if account.key == key:
                return account
        raise AccountingContractError(f"account {key!r} is not in chart {self.chart_id}")

    def rule_for(self, domain: str, entity_type: str, event: str) -> PostingRule | None:
        for rule in self.rules:
            if rule.source_key == (domain, entity_type, event):
                return rule
        return None

    def exponent(self, currency: str) -> int:
        if currency not in self.currencies:
            raise AccountingContractError(f"currency {currency} is not in chart {self.chart_id}")
        return self.currencies[currency]

    def canonical_json(self) -> str:
        payload = self.model_dump(mode="json")
        payload["currencies"] = dict(sorted(payload["currencies"].items()))
        return json.dumps(payload, sort_keys=True, separators=(",", ":"))

    def fingerprint(self) -> str:
        """``sha256:`` of the canonical JSON of the whole chart."""
        return "sha256:" + hashlib.sha256(self.canonical_json().encode()).hexdigest()


def _unique(values: list, label: str) -> None:
    seen: set = set()
    for value in values:
        if value in seen:
            raise ValueError(f"duplicate {label}: {value!r}")
        seen.add(value)


def _check_rule(rule: PostingRule, accounts: Mapping[str, Account]) -> None:
    for key in (rule.debit, rule.credit):
        if key not in accounts:
            raise ValueError(f"rule {rule.rule_id} names unknown account {key!r}")
    if rule.debit == rule.credit:
        raise ValueError(f"rule {rule.rule_id} debits and credits the same account")
    debit, credit = accounts[rule.debit], accounts[rule.credit]
    if credit.type is AccountType.REVENUE and debit.cash:
        raise ValueError(
            f"rule {rule.rule_id} recognizes revenue against cash; revenue recognition and "
            "cash receipt are separate source effects"
        )


def check_compatible(previous: ChartOfAccounts, current: ChartOfAccounts) -> None:
    """Refuse a version step that breaks the chart's evolution rule.

    Same major: every earlier account, currency and rule is kept unchanged, and the
    minor increases. A new major may change anything; its postings get new identities.
    """
    if previous.chart_id != current.chart_id:
        raise AccountingContractError("a chart version keeps its chart_id")
    old_major, old_minor = (int(part) for part in previous.version.split("."))
    new_major, new_minor = (int(part) for part in current.version.split("."))
    if (new_major, new_minor) <= (old_major, old_minor):
        raise AccountingContractError("a chart version must increase")
    if new_major != old_major:
        return
    kept = (
        set(previous.accounts) <= set(current.accounts)
        and set(previous.rules) <= set(current.rules)
        and previous.currencies.items() <= current.currencies.items()
    )
    if not kept:
        raise AccountingContractError(
            "a minor version only adds accounts, currencies or rules; changes need a new major"
        )


def parse_chart(data: str | bytes | Mapping) -> ChartOfAccounts:
    """Validate a chart document; every violation becomes :class:`AccountingContractError`."""
    try:
        if isinstance(data, Mapping):
            return ChartOfAccounts.model_validate(data, strict=False)
        return ChartOfAccounts.model_validate_json(data)
    except ValueError as error:
        raise AccountingContractError(str(error)) from error


__all__ = [
    "CONTRACT",
    "CONTRACT_VERSION",
    "NORMAL_SIDE",
    "STRICT",
    "Account",
    "AccountType",
    "AccountingContractError",
    "ChartOfAccounts",
    "CurrencyCode",
    "PostingRule",
    "Side",
    "Slug",
    "Text",
    "Version",
    "check_compatible",
    "parse_chart",
]
