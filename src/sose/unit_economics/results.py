"""Result of one unit-economics metric, with its provenance (#741).

A metric has a value, is ``undefined`` (a zero denominator such as an empty
cohort) or is ``not_calculable`` (a source is missing, duplicated, in another
currency or for another period). Neither of the last two is ever reported as 0.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from fractions import Fraction

from sose.organizational.model_spec import EvidenceClass

from .catalog import BY_ID, Derivability
from .facts import SourceRef, Window

_STRENGTH = (EvidenceClass.ASSUMED, EvidenceClass.INFERABLE, EvidenceClass.OBSERVED)


class Status(StrEnum):
    VALUE = "value"
    UNDEFINED = "undefined"
    NOT_CALCULABLE = "not_calculable"


class Undefined(Exception):
    """The formula has no value here, for example an empty cohort."""


class NotCalculable(Exception):
    """A source the formula needs is missing or cannot be combined."""


@dataclass(frozen=True, slots=True)
class UnitEconomicsResult:
    metric_id: str
    status: Status
    value: Fraction | None
    derivability: Derivability
    evidence: EvidenceClass | None
    window: Window
    currency: str | None = None
    population: int | None = None
    sources: tuple[SourceRef, ...] = ()
    coverage: Mapping[str, int] = field(default_factory=dict)
    reason: str = ""

    @property
    def unit(self) -> str:
        return BY_ID[self.metric_id].unit


def weakest(refs: Iterable[SourceRef], *, combined: bool = True) -> EvidenceClass:
    """The weakest evidence of ``refs``; a combination of observed facts is inferable."""
    weakest_class = min((ref.evidence for ref in refs), key=_STRENGTH.index)
    if combined and weakest_class is EvidenceClass.OBSERVED:
        return EvidenceClass.INFERABLE
    return weakest_class


def single_currency(currencies: Iterable[str], what: str) -> str:
    found = sorted(set(currencies))
    if len(found) > 1:
        raise NotCalculable(f"{what} in more than one currency {found}, and no exchange rate")
    return found[0]


def require_coverage(refs: Iterable[SourceRef], until: datetime) -> None:
    """Every source was observed at least until ``until``; else facts may be missing, not 0."""
    short = sorted(f"{ref.domain}:{ref.source_id}" for ref in refs
                   if ref.observed_until is None or ref.observed_until < until)
    if short:
        raise NotCalculable(f"sources not observed until {until.isoformat()}: {short}")


def ratio(numerator: Fraction | int, denominator: Fraction | int, empty: str) -> Fraction:
    if denominator == 0:
        raise Undefined(empty)
    return Fraction(numerator) / Fraction(denominator)


def failed(metric_id: str, window: Window, error: Exception,
           sources: tuple[SourceRef, ...] = ()) -> UnitEconomicsResult:
    """A result without a value, labelled with the metric's derivability on main."""
    status = Status.UNDEFINED if isinstance(error, Undefined) else Status.NOT_CALCULABLE
    definition = BY_ID[metric_id]
    return UnitEconomicsResult(metric_id, status, None, definition.on_main, None, window,
                               sources=sources, reason=str(error))
