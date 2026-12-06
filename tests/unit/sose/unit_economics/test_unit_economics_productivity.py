"""Revenue per employee and per FTE on hand-built facts (#741).

The workforce mixes a full-timer, a part-time hire mid-window, a leaver
mid-window and people outside the window, so the point headcount, a headcount
that drops leavers and an FTE count each differ from the time-weighted mean
headcount.
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime
from fractions import Fraction

import pytest

from sose.organizational.model_spec import EvidenceClass
from sose.unit_economics import (
    Derivability,
    EmployeeSpan,
    RevenueFigure,
    SourceRef,
    Status,
    Window,
    WorkforceFacts,
    mean_fte,
    mean_headcount,
    measure_unit_economics,
)

WINDOW = Window(datetime(2026, 4, 1, tzinfo=UTC), datetime(2026, 5, 1, tzinfo=UTC))  # 30 days
FAR = datetime(2026, 6, 1, tzinfo=UTC)
PEOPLE = SourceRef("workforce_recruiting", "wf-1", EvidenceClass.OBSERVED, FAR)
BOOKS = SourceRef("accounting", "org-1:2026-04", EvidenceClass.OBSERVED, WINDOW.end)


def _day(day: int, month: int = 4) -> datetime:
    return datetime(2026, month, day, tzinfo=UTC)


STAFF = (
    EmployeeSpan("full", datetime(2025, 1, 1, tzinfo=UTC), None, Fraction(1)),
    EmployeeSpan("part", _day(11), None, Fraction(1, 2)),  # 20 of 30 days
    EmployeeSpan("leaver", datetime(2025, 6, 1, tzinfo=UTC), _day(16), Fraction(1)),  # 15 days
    EmployeeSpan("later", _day(5, 5), None, Fraction(1)),
    EmployeeSpan("gone", datetime(2025, 3, 1, tzinfo=UTC), _day(20, 3), Fraction(1)),
)
WORKFORCE = WorkforceFacts(PEOPLE, STAFF)
REVENUE = RevenueFigure("recognized", "USD", WINDOW, 13_000, BOOKS)


def _measure(revenue=REVENUE, workforce=WORKFORCE):
    return measure_unit_economics(WINDOW, revenue=revenue, workforce=workforce)


def test_revenue_per_employee_divides_by_time_weighted_headcount() -> None:
    assert mean_headcount(WORKFORCE, WINDOW) == 1 + Fraction(2, 3) + Fraction(1, 2)
    result = _measure()["hr.revenue_per_employee"]
    assert (result.status, result.value, result.currency) == (Status.VALUE, 6_000, "USD")
    assert (result.derivability, result.evidence) == (Derivability.DERIVED,
                                                      EvidenceClass.INFERABLE)
    assert result.population == 3 and result.coverage == {"employees_in_window": 3}
    assert "never as an FTE" in result.reason
    assert result.sources == (BOOKS, PEOPLE)
    # Wrong: the point headcount at the end, or dropping the leaver (survivorship).
    at_end = sum(1 for item in STAFF if item.hired_at < WINDOW.end
                 and (item.exited_at is None or item.exited_at >= WINDOW.end))
    assert 13_000 / at_end == 6_500 != result.value
    assert Fraction(13_000) / (1 + Fraction(2, 3)) == 7_800 != result.value


def test_revenue_per_fte_weights_each_employee_by_its_fte() -> None:
    assert mean_fte(WORKFORCE, WINDOW) == 1 + Fraction(1, 3) + Fraction(1, 2)
    result = _measure()["hr.revenue_per_fte"]
    assert result.value == Fraction(13_000 * 6, 11)
    assert result.value != _measure()["hr.revenue_per_employee"].value  # FTE is not headcount
    assert (result.derivability, result.reason) == (Derivability.DERIVED, "")


def test_a_missing_fte_is_never_taken_as_one() -> None:
    unknown = WorkforceFacts(PEOPLE, (*STAFF[:2], dataclasses.replace(STAFF[2], fte=None)))
    results = _measure(workforce=unknown)
    fte = results["hr.revenue_per_fte"]
    assert (fte.status, fte.value) == (Status.NOT_CALCULABLE, None)
    assert "never taken as 1" in fte.reason
    assert fte.derivability is Derivability.NOT_DERIVABLE
    assert results["hr.revenue_per_employee"].value == 6_000  # headcount is unaffected
    # An employee outside the window needs no FTE.
    outside = WorkforceFacts(PEOPLE, (*STAFF[:3], dataclasses.replace(STAFF[3], fte=None)))
    assert _measure(workforce=outside)["hr.revenue_per_fte"].status is Status.VALUE


def test_bookings_as_revenue_is_a_proxy() -> None:
    bookings = RevenueFigure("bookings", "USD", WINDOW, 13_000, PEOPLE)
    result = _measure(revenue=bookings)["hr.revenue_per_employee"]
    assert (result.value, result.derivability) == (6_000, Derivability.PROXY)
    assert "bookings" in result.reason


def test_assumed_revenue_keeps_the_assumed_evidence() -> None:
    assumed = dataclasses.replace(REVENUE, source=dataclasses.replace(
        BOOKS, evidence=EvidenceClass.ASSUMED))
    assert _measure(revenue=assumed)["hr.revenue_per_employee"].evidence is EvidenceClass.ASSUMED


@pytest.mark.parametrize(("revenue", "workforce", "reason"), [
    (None, WORKFORCE, "no revenue source"),
    (RevenueFigure("recognized", "USD", WINDOW, None, BOOKS, "period not closed"), WORKFORCE,
     "period not closed"),
    (dataclasses.replace(REVENUE, window=Window(WINDOW.start, _day(15))), WORKFORCE,
     "not the window"),
    (REVENUE, None, "no workforce source"),
    (REVENUE, dataclasses.replace(WORKFORCE, source=dataclasses.replace(
        PEOPLE, observed_until=_day(20))), "not observed until"),
])
def test_missing_or_misaligned_sources_are_not_calculable(revenue, workforce, reason) -> None:
    for result in (_measure(revenue, workforce)[metric_id]
                   for metric_id in ("hr.revenue_per_employee", "hr.revenue_per_fte")):
        assert (result.status, result.value) == (Status.NOT_CALCULABLE, None)
        assert reason in result.reason


def test_nobody_employed_is_undefined_never_zero() -> None:
    result = _measure(workforce=WorkforceFacts(PEOPLE, STAFF[3:]))["hr.revenue_per_employee"]
    assert (result.status, result.value) == (Status.UNDEFINED, None)
    assert "nobody was employed" in result.reason


def test_employee_validation() -> None:
    with pytest.raises(ValueError, match="exits before"):
        EmployeeSpan("x", _day(2), _day(1))
    with pytest.raises(ValueError, match="FTE"):
        EmployeeSpan("x", _day(1), None, Fraction(3, 2))
    with pytest.raises(ValueError, match="amount or a reason"):
        RevenueFigure("recognized", "USD", WINDOW, None, BOOKS)
