"""Revenue per employee and per FTE over one window (#741).

The denominator is the time-weighted mean headcount: each employee counts for the
share of the window it was employed, so a leaver counts for its employed time and
is never dropped (no survivorship), and a hire mid-window counts only from its
hire. An absence does not end employment. Headcount and FTE are never mixed:
``hr.revenue_per_employee`` counts every employee as 1, and ``hr.revenue_per_fte``
needs a recorded FTE for all the employed time of every employee of the window
(a missing FTE is never taken as 1). FTE terms are effective-dated (#960): each
weighs the share of the window it was in force.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from fractions import Fraction

from .catalog import Derivability
from .facts import EmployeeSpan, RevenueFigure, SourceRef, Window, WorkforceFacts, as_fraction
from .results import (
    NotCalculable,
    Status,
    Undefined,
    UnitEconomicsResult,
    failed,
    ratio,
    require_coverage,
    weakest,
)


@dataclass(frozen=True, slots=True)
class ProductivityInputs:
    revenue: RevenueFigure | None = None
    workforce: WorkforceFacts | None = None


def _employed(workforce: WorkforceFacts, window: Window) -> list[tuple[EmployeeSpan, Fraction]]:
    """Each employee employed in the window, with its share of the window employed."""
    length = as_fraction(window.length)
    shares = [(item, as_fraction(window.overlap(item.hired_at, item.exited_at)) / length)
              for item in workforce.employees]
    return [(item, share) for item, share in shares if share > 0]


def mean_headcount(workforce: WorkforceFacts, window: Window) -> Fraction:
    return sum((share for _, share in _employed(workforce, window)), Fraction(0))


def _fte_share(item: EmployeeSpan, window: Window, length: Fraction) -> tuple[Fraction, Fraction]:
    """The window share covered by FTE terms, and the FTE-weighted share."""
    shares = [(fte, as_fraction(window.overlap(start, end)) / length)
              for start, end, fte in item.fte_segments()]
    return (sum((share for _, share in shares), Fraction(0)),
            sum((fte * share for fte, share in shares), Fraction(0)))


def mean_fte(workforce: WorkforceFacts, window: Window) -> Fraction:
    length = as_fraction(window.length)
    total, unknown = Fraction(0), []
    for item, share in _employed(workforce, window):
        covered, weighted = _fte_share(item, window, length)
        if covered != share:
            unknown.append(item.employee_id)
        total += weighted
    if unknown:
        raise NotCalculable(f"no FTE recorded for {len(unknown)} employee(s) for all their "
                            f"employed time in the window {sorted(unknown)}; a missing FTE is "
                            "never taken as 1")
    return total


def _terms_in_window(workforce: WorkforceFacts, window: Window) -> int:
    return sum(1 for item, _ in _employed(workforce, window)
               for start, end, _ in item.fte_segments() if window.overlap(start, end))


def _revenue(inputs: ProductivityInputs, window: Window) -> RevenueFigure:
    revenue = inputs.revenue
    if revenue is None:
        raise NotCalculable("no revenue source was supplied: workforce_recruiting produces none")
    if revenue.amount_minor is None:
        raise NotCalculable(f"revenue is missing: {revenue.reason}")
    if revenue.window != window:
        raise NotCalculable("the revenue period is not the window: revenue and employees must "
                            "cover the same period")
    return revenue


def _workforce(inputs: ProductivityInputs) -> WorkforceFacts:
    if inputs.workforce is None:
        raise NotCalculable("no workforce source was supplied")
    return inputs.workforce


def _refs(inputs: ProductivityInputs) -> tuple[SourceRef, ...]:
    found = (inputs.revenue, inputs.workforce)
    return tuple(item.source for item in found if item is not None)


def _caveats(metric_id: str, revenue: RevenueFigure) -> list[str]:
    caveats = []
    if metric_id == "hr.revenue_per_employee":
        caveats.append("headcount basis: every employee counts as 1, never as an FTE")
    if revenue.basis == "bookings":
        caveats.append("bookings (signed contract value) stand in for revenue")
    return caveats


def _measure(metric_id: str, inputs: ProductivityInputs, window: Window,
             denominator: Callable[[WorkforceFacts, Window], Fraction]) -> UnitEconomicsResult:
    refs = _refs(inputs)
    try:
        revenue = _revenue(inputs, window)
        workforce = _workforce(inputs)
        require_coverage(refs, window.end)
        people = denominator(workforce, window)
        value = ratio(revenue.amount_minor, people, "nobody was employed in the window")
    except (Undefined, NotCalculable) as error:
        return failed(metric_id, window, error, refs)
    derivability = Derivability.DERIVED if revenue.basis == "recognized" else Derivability.PROXY
    reason = "; ".join(_caveats(metric_id, revenue))
    coverage = {"employees_in_window": len(_employed(workforce, window))}
    if metric_id == "hr.revenue_per_fte":
        coverage["fte_terms_in_window"] = _terms_in_window(workforce, window)
    return UnitEconomicsResult(metric_id, Status.VALUE, value, derivability, weakest(refs),
                               window, revenue.currency, coverage["employees_in_window"], refs,
                               coverage, reason)


def measure_productivity(inputs: ProductivityInputs, window: Window
                         ) -> dict[str, UnitEconomicsResult]:
    return {
        "hr.revenue_per_employee": _measure("hr.revenue_per_employee", inputs, window,
                                            mean_headcount),
        "hr.revenue_per_fte": _measure("hr.revenue_per_fte", inputs, window, mean_fte),
    }
