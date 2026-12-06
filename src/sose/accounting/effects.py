"""Source monetary effects: what a domain recorded, with owner and provenance.

A :class:`SourceEffect` is the input of the posting contract (ADR-0017 section 4).
It names the owner-qualified source fact and carries the amount exactly as the
domain persisted it, in integer minor units. An amount the domain did not record
is ``None``: it is never replaced by zero or by an estimate.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints, field_validator

from sose.accounting.chart import STRICT, AccountingContractError, CurrencyCode, Slug
from sose.core.identity import deterministic_id

Identity = Annotated[str, StringConstraints(min_length=1, max_length=256)]
Period = Annotated[str, StringConstraints(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")]
"""A monthly accounting period ``YYYY-MM``, as Record to Report labels its periods."""


class ValueStatus(StrEnum):
    """Whether the amount is a fact the domain observed or an explicit assumption."""

    OBSERVED = "observed"
    ASSUMED = "assumed"


class SourceEffect(BaseModel):
    """One monetary effect of one domain event, owner-qualified.

    ``source_event_id`` is the deterministic identity of the domain command or event
    that caused the effect; retries of the same business fact reuse it.
    ``period`` is the accounting period the source assigned; it is never inferred
    from wall-clock time. ``occurred_at`` is SOSE logical time (UTC).
    """

    model_config = STRICT
    owner_id: Identity
    component_id: Identity
    domain: Slug
    entity_type: Slug
    entity_id: Identity
    event: Slug
    source_event_id: Identity
    occurred_at: datetime
    period: Period
    currency: CurrencyCode
    amount_minor: Annotated[int, Field(gt=0)] | None
    value_status: ValueStatus = ValueStatus.OBSERVED

    @field_validator("occurred_at")
    @classmethod
    def _utc(cls, value: datetime) -> datetime:
        if value.utcoffset() is None:
            raise ValueError("occurred_at must be timezone-aware logical time")
        return value.astimezone(UTC)

    @property
    def available(self) -> bool:
        return self.amount_minor is not None

    @property
    def effect_id(self) -> str:
        return effect_id(self)


def effect_id(effect: SourceEffect) -> str:
    """Deterministic identity of the source fact (owner, component, domain, entity, event)."""
    return deterministic_id(
        "accounting-source-effect",
        effect.owner_id,
        effect.component_id,
        effect.domain,
        effect.entity_type,
        effect.entity_id,
        effect.event,
        effect.source_event_id,
    )


def to_minor_units(value: float | str | Decimal, exponent: int) -> int:
    """Convert a persisted decimal amount to integer minor units, exactly.

    A float is read through its shortest ``repr`` (``1000.1`` is ``1000.10``). A value
    with more decimals than the currency allows, or a non-finite value, is refused:
    rounding would change the recorded fact.
    """
    if isinstance(value, bool):
        raise AccountingContractError("an amount is a number, not a bool")
    if isinstance(value, float) and not math.isfinite(value):
        raise AccountingContractError("an amount must be finite")
    try:
        number = Decimal(str(value))
    except InvalidOperation as error:
        raise AccountingContractError(f"not a decimal amount: {value!r}") from error
    if not number.is_finite():
        raise AccountingContractError("an amount must be finite")
    scaled = number.scaleb(exponent)
    if scaled != scaled.to_integral_value():
        raise AccountingContractError(
            f"{value!r} has more than {exponent} decimal places; refusing to round"
        )
    return int(scaled)


__all__ = [
    "Identity",
    "Period",
    "SourceEffect",
    "ValueStatus",
    "effect_id",
    "to_minor_units",
]
