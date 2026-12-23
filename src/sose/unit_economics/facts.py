"""The facts unit economics reads, each with the source it came from (#741).

The projector never reads a store. Adapters in ``sources.py`` turn the persisted
records of ``marketing_funnel`` (#733), ``sales_pipeline`` (#732),
``workforce_recruiting`` (#734) and the #740 financial report into these facts; a
test may build them directly. Every fact names its :class:`SourceRef`, so a result
can say which domains and runs it combined.

Amounts are in minor units of an explicit ISO currency. Times are SOSE logical time
(timezone-aware); a :class:`Window` is half-open, ``[start, end)``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from itertools import pairwise
from typing import Literal

from sose.organizational.model_spec import EvidenceClass

CostCategory = Literal["marketing", "sales"]
RevenueBasis = Literal["recognized", "bookings"]
NEW_BUSINESS = "new_business"
_MICROSECONDS = timedelta(microseconds=1)


def as_fraction(delta: timedelta) -> Fraction:
    """A duration in seconds, exactly."""
    return Fraction(delta // _MICROSECONDS, 1_000_000)


@dataclass(frozen=True, slots=True)
class Window:
    """A half-open period ``[start, end)`` of logical time."""

    start: datetime
    end: datetime

    def __post_init__(self) -> None:
        if self.start.tzinfo is None or self.end.tzinfo is None or self.end <= self.start:
            raise ValueError("a window is timezone-aware and ends after it starts")

    def contains(self, at: datetime | None) -> bool:
        return at is not None and self.start <= at < self.end

    def overlap(self, start: datetime, end: datetime | None) -> timedelta:
        """Time of ``[start, end)`` inside the window; ``end=None`` is still open."""
        stop = self.end if end is None else min(end, self.end)
        return max(stop - max(start, self.start), timedelta(0))

    @property
    def length(self) -> timedelta:
        return self.end - self.start

    @classmethod
    def month(cls, period: str) -> Window:
        """The UTC calendar month of a ``YYYY-MM`` accounting period."""
        year, month = (int(part) for part in period.split("-"))
        start = datetime(year, month, 1, tzinfo=UTC)
        end = datetime(year + month // 12, month % 12 + 1, 1, tzinfo=UTC)
        return cls(start, end)


@dataclass(frozen=True, slots=True)
class SourceRef:
    """Which domain and run a fact came from, how far it was observed, how much to trust it.

    ``observed_until`` is the logical time up to which the source recorded facts (a
    job's committed position); ``None`` means unknown, and such a source covers no
    window.
    """

    domain: str
    source_id: str
    evidence: EvidenceClass
    observed_until: datetime | None
    note: str = ""


@dataclass(frozen=True, slots=True)
class AcquisitionCost:
    """Acquisition spend of one cost object (a campaign, a sales team) over ``window``.

    ``amount_minor=None`` marks a cost the source recorded but that cannot be used
    (another currency or value status, a net reversal); ``reason`` says why, and any
    such item makes the cost total not calculable.
    """

    cost_id: str
    category: CostCategory
    currency: str
    amount_minor: Fraction | None
    window: Window
    source: SourceRef
    reason: str = ""

    def __post_init__(self) -> None:
        if (self.amount_minor is None) != bool(self.reason):
            raise ValueError(f"{self.cost_id}: a cost has an amount or a reason it is unusable")
        if self.amount_minor is not None and self.amount_minor < 0:
            raise ValueError(f"{self.cost_id}: a cost is not negative")


@dataclass(frozen=True, slots=True)
class Contract:
    """One contract of a customer account: what was signed, when, for how long."""

    contract_id: str
    opportunity_kind: str
    currency: str
    amount_minor: int
    term_months: int
    signed_at: datetime | None

    @property
    def monthly_minor(self) -> Fraction:
        """Contract value spread evenly over its term (straight line)."""
        return Fraction(self.amount_minor, self.term_months)


@dataclass(frozen=True, slots=True)
class Account:
    """A sales account and its contracts; ``acquired`` is derived, never stored."""

    account_id: str
    contracts: tuple[Contract, ...]

    def _signed(self) -> list[Contract]:
        return sorted((item for item in self.contracts if item.signed_at is not None),
                      key=lambda item: (item.signed_at, item.contract_id))

    @property
    def acquiring_contract(self) -> Contract | None:
        """The first signed contract, if it is new business (else the account was a customer before)."""
        signed = self._signed()
        if not signed or signed[0].opportunity_kind != NEW_BUSINESS:
            return None
        return signed[0]

    @property
    def acquired_at(self) -> datetime | None:
        contract = self.acquiring_contract
        return None if contract is None else contract.signed_at


@dataclass(frozen=True, slots=True)
class CustomerFacts:
    """Accounts of one sales pipeline, plus what was seen but is not a customer."""

    source: SourceRef
    accounts: tuple[Account, ...]
    won_opportunities: int = 0
    open_opportunities: int = 0


@dataclass(frozen=True, slots=True)
class FteTerm:
    """A contracted FTE from ``effective_from`` until the next term or the exit (#960).

    ``owner`` answers for the term and ``provenance`` says where it was recorded;
    neither is ever blank.
    """

    effective_from: datetime
    fte: Fraction
    owner: str
    provenance: str

    def __post_init__(self) -> None:
        if not 0 < self.fte <= 1:
            raise ValueError(f"an FTE is in (0, 1], not {self.fte}")
        if not self.owner or not self.provenance:
            raise ValueError("an FTE term names its owner and its provenance")


def _earliest(first: datetime | None, second: datetime | None) -> datetime | None:
    return min((item for item in (first, second) if item is not None), default=None)


@dataclass(frozen=True, slots=True)
class EmployeeSpan:
    """Employment of one person: hired, exited (``None`` while employed) and FTE terms if recorded.

    ``terms`` are effective-dated, in increasing ``effective_from``; employed time
    before the first term has no FTE.
    """

    employee_id: str
    hired_at: datetime
    exited_at: datetime | None
    terms: tuple[FteTerm, ...] = ()

    def __post_init__(self) -> None:
        if self.exited_at is not None and self.exited_at < self.hired_at:
            raise ValueError(f"{self.employee_id}: exits before being hired")
        starts = [term.effective_from for term in self.terms]
        if any(later <= earlier for earlier, later in pairwise(starts)):
            raise ValueError(f"{self.employee_id}: FTE terms are in effective order, one per date")

    def fte_segments(self) -> tuple[tuple[datetime, datetime | None, Fraction], ...]:
        """``(start, end, fte)`` of each term within employment; ``end=None`` is still open."""
        ends = [*(term.effective_from for term in self.terms[1:]), None]
        return tuple((max(term.effective_from, self.hired_at), _earliest(end, self.exited_at),
                      term.fte) for term, end in zip(self.terms, ends, strict=False))


@dataclass(frozen=True, slots=True)
class WorkforceFacts:
    source: SourceRef
    employees: tuple[EmployeeSpan, ...]


@dataclass(frozen=True, slots=True)
class RevenueFigure:
    """Revenue of one period from one source; ``amount_minor=None`` names why it is missing."""

    basis: RevenueBasis
    currency: str
    window: Window
    amount_minor: int | None
    source: SourceRef
    reason: str = ""

    def __post_init__(self) -> None:
        if (self.amount_minor is None) != bool(self.reason):
            raise ValueError("a revenue figure has an amount or a reason it is missing")
