"""Balanced, idempotent posting entries derived from source effects (ADR-0017 section 5).

An entry is the double-entry projection of exactly one :class:`SourceEffect` under
one chart major. Its ``entry_id`` is the idempotency key; its ``content_hash``
detects a conflicting second version of the same identity.
"""

from __future__ import annotations

import hashlib
import json
from typing import Annotated

from pydantic import BaseModel, Field, model_validator

from sose.accounting.chart import (
    CONTRACT_VERSION,
    STRICT,
    AccountingContractError,
    ChartOfAccounts,
    Side,
    Slug,
    Version,
)
from sose.accounting.effects import Identity, SourceEffect, effect_id
from sose.core.identity import deterministic_id

CONTRACT_MAJOR = int(CONTRACT_VERSION.split(".", 1)[0])


class UnmappedEffect(AccountingContractError):
    """No rule of the chart maps this source event; nothing is posted or guessed."""


class SourceUnavailable(AccountingContractError):
    """The source did not record an amount; it is not posted as zero."""


class PostingLine(BaseModel):
    model_config = STRICT
    line: Annotated[int, Field(ge=1)]
    account: Slug
    side: Side
    amount_minor: Annotated[int, Field(gt=0)]


class PostingEntry(BaseModel):
    """One balanced entry: debits equal credits, one period, one currency, one source."""

    model_config = STRICT
    entry_id: Identity
    chart_id: Slug
    chart_version: Version
    rule_id: Slug
    source: SourceEffect
    lines: tuple[PostingLine, ...]

    @model_validator(mode="after")
    def _balanced(self) -> PostingEntry:
        if self.source.amount_minor is None:
            raise ValueError("an entry needs a source with a recorded amount")
        if [line.line for line in self.lines] != list(range(1, len(self.lines) + 1)):
            raise ValueError("entry lines are numbered 1..n in order")
        debit, credit = self.total(Side.DEBIT), self.total(Side.CREDIT)
        if debit == 0 or credit == 0:
            raise ValueError("an entry has at least one debit and one credit")
        if debit != credit:
            raise ValueError(f"unbalanced entry: debit {debit} != credit {credit}")
        if debit != self.source.amount_minor:
            raise ValueError("entry amount does not reconcile with its source effect")
        expected = entry_id(self.chart_id, self.chart_major, self.source)
        if self.entry_id != expected:
            raise ValueError("entry_id is not the deterministic identity of its source")
        return self

    @property
    def chart_major(self) -> int:
        return int(self.chart_version.split(".", 1)[0])

    @property
    def amount_minor(self) -> int:
        return self.total(Side.DEBIT)

    def total(self, side: Side) -> int:
        return sum(line.amount_minor for line in self.lines if line.side is side)

    def posting_id(self, line: PostingLine) -> str:
        return deterministic_id("accounting-posting", self.entry_id, line.line)

    def canonical_json(self) -> str:
        return json.dumps(self.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))

    @property
    def content_hash(self) -> str:
        """``sha256:`` of the posted content; equal identity with another hash is a conflict.

        ``chart_version`` is provenance and is left out: a minor version keeps every
        rule, so re-posting under it is a duplicate, not a conflict.
        """
        content = self.model_dump(mode="json", exclude={"chart_version"})
        canonical = json.dumps(content, sort_keys=True, separators=(",", ":"))
        return "sha256:" + hashlib.sha256(canonical.encode()).hexdigest()


def entry_id(chart_id: str, chart_major: int, source: SourceEffect) -> str:
    """Idempotency key: contract major, chart and chart major, and the source fact.

    The rule and the chart minor are not part of it. Re-mapping the same fact under
    the same major is therefore a conflict, never a second entry.
    """
    return deterministic_id(
        "accounting-entry",
        CONTRACT_MAJOR,
        chart_id,
        chart_major,
        effect_id(source),
    )


def post(effect: SourceEffect, chart: ChartOfAccounts) -> PostingEntry:
    """Project one source effect to its balanced entry under ``chart``.

    Raises :class:`UnmappedEffect` when no rule maps the event and
    :class:`SourceUnavailable` when the source recorded no amount.
    """
    rule = chart.rule_for(effect.domain, effect.entity_type, effect.event)
    if rule is None:
        raise UnmappedEffect(
            f"{chart.chart_id} {chart.version} maps no "
            f"{effect.domain}.{effect.entity_type}.{effect.event}"
        )
    if effect.amount_minor is None:
        raise SourceUnavailable(
            f"{effect.domain}.{effect.entity_type} {effect.entity_id} recorded no amount"
        )
    chart.exponent(effect.currency)
    return PostingEntry(
        entry_id=entry_id(chart.chart_id, chart.major, effect),
        chart_id=chart.chart_id,
        chart_version=chart.version,
        rule_id=rule.rule_id,
        source=effect,
        lines=(
            PostingLine(line=1, account=rule.debit, side=Side.DEBIT,
                        amount_minor=effect.amount_minor),
            PostingLine(line=2, account=rule.credit, side=Side.CREDIT,
                        amount_minor=effect.amount_minor),
        ),
    )


__all__ = [
    "CONTRACT_MAJOR",
    "PostingEntry",
    "PostingLine",
    "SourceUnavailable",
    "UnmappedEffect",
    "entry_id",
    "post",
]
