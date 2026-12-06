"""#710: calendar period labels, coverage spans and temporal binding of logical time."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest

from sose.exogenous import ExogenousInputError, Granularity, ordinal, period_of, span
from sose.exogenous.periods import label

CASES = [("day", "2024-02-29"), ("month", "2026-12"), ("quarter", "2026-Q4"), ("year", "2026")]


@pytest.mark.parametrize(("granularity", "text"), CASES)
def test_label_and_ordinal_are_inverse_and_consecutive(granularity, text):
    index = ordinal(text, granularity)
    assert label(index, granularity) == text
    assert ordinal(label(index + 1, granularity), granularity) == index + 1


def test_span_crosses_year_boundaries_without_gaps():
    assert span("2025-11", "2026-02", Granularity.MONTH) == ("2025-11", "2025-12", "2026-01",
                                                           "2026-02")
    assert span("2025-Q4", "2026-Q1", "quarter") == ("2025-Q4", "2026-Q1")
    assert span("2024-02-28", "2024-03-01", "day") == ("2024-02-28", "2024-02-29", "2024-03-01")
    assert span("2026", "2026", "year") == ("2026",)


@pytest.mark.parametrize(("text", "granularity"), [
    ("2026-1", "month"), ("2026-13", "month"), ("2026-00", "month"), ("2026-Q5", "quarter"),
    ("2026-01", "quarter"), ("2026", "month"), ("2026-02-30", "day"), ("0000", "year"),
    ("26", "year"), (202601, "month"), ("2026-03", "day"),
])
def test_invalid_labels_are_refused(text, granularity):
    with pytest.raises(ExogenousInputError):
        ordinal(text, granularity)


def test_unknown_granularity_is_refused():
    with pytest.raises(ValueError):
        ordinal("2026", "week")


def test_reversed_span_is_refused():
    with pytest.raises(ExogenousInputError, match="after its end"):
        span("2026-03", "2026-01", "month")


def test_period_of_uses_the_utc_calendar():
    moment = datetime(2026, 3, 31, 23, 30, tzinfo=timezone(timedelta(hours=-3)))
    assert period_of(moment, "day") == "2026-04-01"
    assert period_of(moment, "month") == "2026-04"
    assert period_of(moment, "quarter") == "2026-Q2"
    assert period_of(datetime(2026, 12, 31, tzinfo=UTC), "quarter") == "2026-Q4"
    assert period_of(moment, "year") == "2026"


@pytest.mark.parametrize("moment", [datetime(2026, 1, 1), "2026-01-01T00:00:00+00:00"])
def test_period_of_needs_an_aware_datetime(moment):
    with pytest.raises(ExogenousInputError, match="timezone-aware"):
        period_of(moment, "month")
