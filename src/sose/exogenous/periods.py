"""Calendar periods of an exogenous input series (contract section 3).

A period is a UTC calendar day, month, quarter or year, written as a label:
``2026-03-15``, ``2026-03``, ``2026-Q1`` or ``2026``. Labels of one granularity
map one-to-one onto consecutive integer ordinals, so coverage and gaps are exact.
No period is ever converted into another granularity: a month is not a third of
a quarter here, and a value of one granularity never stands for another.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum

from .errors import ExogenousInputError


class Granularity(StrEnum):
    DAY = "day"
    MONTH = "month"
    QUARTER = "quarter"
    YEAR = "year"


_PATTERNS = {
    Granularity.DAY: re.compile(r"(\d{4})-(\d{2})-(\d{2})"),
    Granularity.MONTH: re.compile(r"(\d{4})-(\d{2})"),
    Granularity.QUARTER: re.compile(r"(\d{4})-Q([1-4])"),
    Granularity.YEAR: re.compile(r"(\d{4})"),
}
_EPOCH = date(1, 1, 1)


def _day(year: int, month: int, day: int) -> int:
    try:
        return (date(year, month, day) - _EPOCH).days
    except ValueError as exc:
        raise ExogenousInputError(f"invalid calendar day {year:04d}-{month:02d}-{day:02d}") from exc


def ordinal(label: str, granularity: Granularity) -> int:
    """The position of ``label`` on the grid of ``granularity``; refuses any other form."""
    granularity = Granularity(granularity)
    match = _PATTERNS[granularity].fullmatch(label) if isinstance(label, str) else None
    if match is None:
        raise ExogenousInputError(f"{label!r} is not a {granularity} period label")
    parts = [int(part) for part in match.groups()]
    if parts[0] < 1:
        raise ExogenousInputError(f"{label!r}: year must be >= 1")
    if granularity is Granularity.DAY:
        return _day(*parts)
    if granularity is Granularity.MONTH:
        if not 1 <= parts[1] <= 12:
            raise ExogenousInputError(f"{label!r}: month must be 01..12")
        return parts[0] * 12 + parts[1] - 1
    if granularity is Granularity.QUARTER:
        return parts[0] * 4 + parts[1] - 1
    return parts[0]


def label(index: int, granularity: Granularity) -> str:
    """Inverse of :func:`ordinal`."""
    granularity = Granularity(granularity)
    if granularity is Granularity.DAY:
        return (_EPOCH + timedelta(days=index)).isoformat()
    if granularity is Granularity.MONTH:
        return f"{index // 12:04d}-{index % 12 + 1:02d}"
    if granularity is Granularity.QUARTER:
        return f"{index // 4:04d}-Q{index % 4 + 1}"
    return f"{index:04d}"


def period_of(moment: datetime, granularity: Granularity) -> str:
    """The UTC calendar period containing a timezone-aware logical time."""
    if not isinstance(moment, datetime) or moment.tzinfo is None:
        raise ExogenousInputError("a period binding needs a timezone-aware logical time")
    utc = moment.astimezone(UTC)
    granularity = Granularity(granularity)
    if granularity is Granularity.DAY:
        return utc.date().isoformat()
    if granularity is Granularity.MONTH:
        return f"{utc.year:04d}-{utc.month:02d}"
    if granularity is Granularity.QUARTER:
        return f"{utc.year:04d}-Q{(utc.month - 1) // 3 + 1}"
    return f"{utc.year:04d}"


def span(start: str, end: str, granularity: Granularity) -> tuple[str, ...]:
    """Every label from ``start`` to ``end`` inclusive; ``start`` must not follow ``end``."""
    first, last = ordinal(start, granularity), ordinal(end, granularity)
    if first > last:
        raise ExogenousInputError(f"coverage start {start} is after its end {end}")
    return tuple(label(index, granularity) for index in range(first, last + 1))
