"""Record to Report's period lifecycle as the gate for new postings (#739, ADR-0017 section 8).

Record to Report (R2R) keeps the authority over its periods: an
``accounting_period`` entity is ``open``, ``close_ready``, ``closed`` or
``reopened``. :class:`R2RPeriodGate` reads that state inside the posting's own
unit of work and accepts a new entry only while its period is ``open`` or
``reopened``. It never writes R2R entities, and it never infers a period: each
period label is bound explicitly to the R2R period entity that governs it.

The gate reads the period with ``uow.get_entity_for_share``. On PostgreSQL that
locks the committed period record until the posting's unit of work ends, so a
concurrent close either commits first and is seen, or waits for the posting to
commit (#869). Memory and SQLite serialize their write transactions already.

An identical replay of an entry that is already stored stays a no-op after the
period closes, since it changes nothing. Postings into a closed period, such as a
prior-period adjustment, are not modeled in v1.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from sose.accounting.chart import AccountingContractError
from sose.accounting.posting import PostingEntry
from sose.core.capability import supports

PERIOD_ENTITY_TYPE = "accounting_period"
POSTABLE_PERIOD_STATES = frozenset({"open", "reopened"})
_PERIOD_LABEL = re.compile(r"^[0-9]{4}-(0[1-9]|1[0-2])$")


class PeriodNotPostable(AccountingContractError):
    """Record to Report does not accept new postings into this period."""


@runtime_checkable
class SharedEntityReader(Protocol):
    """Twin of ``sose.persistence.base.SharedEntityReads`` (``shared_entity_reads``).

    ``accounting`` may not import ``persistence`` (ADR-0021); a test keeps the two
    method sets equal (#978, ADR-0022).
    """

    def get_entity_for_share(self, entity_type: str, entity_id: str) -> Any: ...


@dataclass(frozen=True, slots=True)
class R2RPeriodGate:
    """Binds period labels (``YYYY-MM``) to the R2R ``accounting_period`` entity ids."""

    periods: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for label, period_id in self.periods.items():
            if not isinstance(label, str) or not _PERIOD_LABEL.fullmatch(label):
                raise AccountingContractError(f"not a period label: {label!r}")
            if not isinstance(period_id, str) or not period_id.strip():
                raise AccountingContractError(f"period {label} needs an R2R period id")
        object.__setattr__(self, "periods", dict(sorted(self.periods.items())))

    def check(self, uow: Any, entry: PostingEntry) -> None:
        """Raise :class:`PeriodNotPostable` unless R2R has the entry's period open."""
        label = entry.source.period
        period_id = self.periods.get(label)
        if period_id is None:
            raise PeriodNotPostable(f"no Record to Report period is bound to {label}")
        if not supports(uow, SharedEntityReader):
            # A plain read could miss a concurrent close; refuse rather than guess.
            raise TypeError(
                f"unit of work {type(uow).__name__} lacks the 'shared_entity_reads' "
                "persistence capability; the period gate needs it"
            )
        period = uow.get_entity_for_share(PERIOD_ENTITY_TYPE, period_id)
        if period is None:
            raise PeriodNotPostable(f"Record to Report period {period_id} does not exist")
        if period.attributes.get("period") != label:
            raise AccountingContractError(
                f"Record to Report period {period_id} is "
                f"{period.attributes.get('period')!r}, not {label}"
            )
        if period.state not in POSTABLE_PERIOD_STATES:
            raise PeriodNotPostable(
                f"Record to Report period {label} is {period.state}; no new postings"
            )


__all__ = [
    "PERIOD_ENTITY_TYPE",
    "POSTABLE_PERIOD_STATES",
    "PeriodNotPostable",
    "R2RPeriodGate",
    "SharedEntityReader",
]
