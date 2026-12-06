"""Temporal binding of input series and input-dependent results (contract sections 5, 6).

A *binding* takes one period of one pinned series version. A *result* combines
bindings with SOSE measures by one declared operation (``ratio`` or
``difference``). Operands must share unit (so currency), granularity, period and
dimensions: nothing is converted, summed across units or periods, or filled in.
A missing input gives a ``missing_input`` result and a zero denominator an
``undefined`` one, both with a reason and no value.

Every result is labelled ``input_dependent``, keeps the series, version and
content hash of each input it read, and stores its operands, so it can be
recomputed exactly from its own record (replay).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from .contract import (
    CONTRACT,
    CONTRACT_VERSION,
    DERIVABILITY,
    GROUND_TRUTH,
    NAME,
    RATIO,
    STATEMENT,
    InputSeries,
    Unit,
    freeze_dimensions,
    is_sha256,
)
from .errors import ExogenousInputError, IncompatibleInputError
from .periods import Granularity, ordinal, period_of


@dataclass(frozen=True)
class InputRef:
    """The exact series version a value was read from."""

    series_id: str
    name: str
    version: int
    content_sha256: str
    source: str

    def __post_init__(self) -> None:
        if not is_sha256(self.content_sha256):
            raise ExogenousInputError("an input reference needs the series content_sha256")

    def to_dict(self) -> dict[str, object]:
        return {"series_id": self.series_id, "name": self.name, "version": self.version,
                "content_sha256": self.content_sha256, "source": self.source}


@dataclass(frozen=True)
class Operand:
    """One operand of a result: an exogenous binding (``ref`` set) or a SOSE measure.

    A SOSE measure names the export dataset, metric or computation it came from in
    ``source``; it is simulation output and carries no series reference.
    """

    source: str
    value: int | float | None
    unit: Unit
    granularity: Granularity
    period: str
    dimensions: Mapping[str, str]
    ref: InputRef | None = None
    missing_reason: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "granularity", Granularity(self.granularity))
        object.__setattr__(self, "dimensions", freeze_dimensions(self.dimensions))
        ordinal(self.period, self.granularity)
        if not self.source:
            raise ExogenousInputError("an operand needs a source")
        if self.value is None and (self.ref is None or not self.missing_reason):
            raise ExogenousInputError("only an exogenous operand may be missing, with a reason")
        if self.value is not None and (self.missing_reason is not None or not self.unit.accepts(self.value)):
            raise ExogenousInputError(f"{self.source}: value {self.value!r} is not a {self.unit}")

    @property
    def exogenous(self) -> bool:
        return self.ref is not None

    def to_dict(self) -> dict[str, object]:
        return {"origin": "exogenous" if self.exogenous else "sose", "source": self.source,
                "value": self.value, "unit": str(self.unit), "granularity": str(self.granularity),
                "period": self.period, "dimensions": dict(self.dimensions),
                "ref": None if self.ref is None else self.ref.to_dict(),
                "missing_reason": self.missing_reason}

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> Operand:
        ref = data["ref"]
        operand = cls(source=data["source"], value=data["value"], unit=Unit.parse(data["unit"]),
                      granularity=data["granularity"], period=data["period"],
                      dimensions=data["dimensions"],
                      ref=None if ref is None else InputRef(**dict(ref)),
                      missing_reason=data["missing_reason"])
        if operand.to_dict()["origin"] != data["origin"]:
            raise ExogenousInputError(f"{operand.source}: origin does not recompute")
        return operand


def sose_measure(source: str, value: float, unit: Unit, granularity: Granularity,
                 period: str, dimensions: Mapping[str, str] | None = None) -> Operand:
    """A value SOSE produced (simulation output), to combine with exogenous bindings."""
    return Operand(source, value, unit, granularity, period, dimensions or {})


def bind(series: InputSeries, period: str) -> Operand:
    """The operand of one covered period of a pinned series version."""
    point = series.point(period)
    ref = InputRef(series.series_id, series.name, series.version, series.content_sha256,
                   series.provenance.source)
    return Operand(f"exogenous:{series.name}@v{series.version}", point.value, series.unit,
                   series.granularity, period, series.dimensions, ref, point.missing_reason)


def bind_at(series: InputSeries, moment: datetime) -> Operand:
    """Bind the series period that contains a timezone-aware logical time (UTC calendar)."""
    return bind(series, period_of(moment, series.granularity))


class ResultStatus(StrEnum):
    PUBLISHED = "published"
    MISSING_INPUT = "missing_input"
    UNDEFINED = "undefined"


class Operation(StrEnum):
    RATIO = "ratio"  # a / b, same unit; result is a fraction
    DIFFERENCE = "difference"  # a - b, same unit; result keeps the unit


def check_same_basis(left: Operand, right: Operand) -> None:
    """Refuse to combine operands of different unit, currency, period or dimensions."""
    if left.unit != right.unit:
        raise IncompatibleInputError(
            f"unit {left.unit} of {left.source} differs from {right.unit} of {right.source}; "
            "no conversion is applied")
    if (left.granularity, left.period) != (right.granularity, right.period):
        raise IncompatibleInputError(
            f"period {left.granularity} {left.period} of {left.source} differs from "
            f"{right.granularity} {right.period} of {right.source}")
    if left.dimensions != right.dimensions:
        raise IncompatibleInputError(
            f"dimensions {dict(left.dimensions)} of {left.source} differ from "
            f"{dict(right.dimensions)} of {right.source}")


def _outcome(operation: Operation, left: Operand, right: Operand):
    """``(status, value, reason)`` of one operation."""
    missing = [operand for operand in (left, right) if operand.value is None]
    if missing:
        reasons = "; ".join(f"{o.source} {o.period}: {o.missing_reason}" for o in missing)
        return ResultStatus.MISSING_INPUT, None, f"missing exogenous input ({reasons})"
    if operation is Operation.DIFFERENCE:
        return ResultStatus.PUBLISHED, left.value - right.value, None
    if right.value == 0:
        return ResultStatus.UNDEFINED, None, f"denominator {right.source} is zero"
    return ResultStatus.PUBLISHED, left.value / right.value, None


@dataclass(frozen=True)
class InputDependentResult:
    """A value computed from at least one exogenous input. Never simulation output."""

    metric_id: str
    formula: str
    operation: Operation
    operands: tuple[Operand, Operand]

    def __post_init__(self) -> None:
        object.__setattr__(self, "operation", Operation(self.operation))
        object.__setattr__(self, "operands", tuple(self.operands))
        if not isinstance(self.metric_id, str) or not NAME.fullmatch(self.metric_id):
            raise ExogenousInputError(f"metric_id must match {NAME.pattern}")
        if not self.formula or len(self.operands) != 2:
            raise ExogenousInputError(f"{self.metric_id}: a formula and two operands are required")
        if not any(operand.exogenous for operand in self.operands):
            raise ExogenousInputError(
                f"{self.metric_id}: no exogenous operand; this is not an input-dependent result")
        check_same_basis(*self.operands)

    @property
    def outcome(self) -> tuple[ResultStatus, int | float | None, str | None]:
        return _outcome(self.operation, *self.operands)

    @property
    def unit(self) -> Unit:
        return RATIO if self.operation is Operation.RATIO else self.operands[0].unit

    @property
    def inputs(self) -> tuple[InputRef, ...]:
        return tuple(operand.ref for operand in self.operands if operand.ref is not None)

    def to_dict(self) -> dict[str, object]:
        status, value, reason = self.outcome
        first = self.operands[0]
        return {"contract": CONTRACT, "contract_version": CONTRACT_VERSION,
                "metric_id": self.metric_id, "formula": self.formula,
                "operation": str(self.operation), "status": str(status), "value": value,
                "reason": reason, "unit": str(self.unit), "granularity": str(first.granularity),
                "period": first.period, "dimensions": dict(first.dimensions),
                "derivability": DERIVABILITY, "ground_truth": GROUND_TRUTH,
                "simulated_by_sose": False, "statement": STATEMENT,
                "inputs": [ref.to_dict() for ref in self.inputs],
                "operands": [operand.to_dict() for operand in self.operands]}

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> InputDependentResult:
        """Rebuild a result from its record and recompute it; any disagreement is an error."""
        try:
            result = cls(metric_id=data["metric_id"], formula=data["formula"],
                         operation=data["operation"],
                         operands=tuple(Operand.from_dict(o) for o in data["operands"]))
        except ExogenousInputError:
            raise
        except (KeyError, TypeError, ValueError) as exc:
            raise ExogenousInputError(f"malformed input-dependent result: {exc}") from exc
        if result.to_dict() != dict(data):
            raise ExogenousInputError(f"{result.metric_id}: the record does not recompute")
        return result


def ratio(metric_id: str, numerator: Operand, denominator: Operand, *,
          formula: str) -> InputDependentResult:
    """``numerator / denominator`` over one period, unit, currency and dimension set."""
    return InputDependentResult(metric_id, formula, Operation.RATIO, (numerator, denominator))


def difference(metric_id: str, minuend: Operand, subtrahend: Operand, *,
               formula: str) -> InputDependentResult:
    """``minuend - subtrahend`` over one period, unit, currency and dimension set."""
    return InputDependentResult(metric_id, formula, Operation.DIFFERENCE, (minuend, subtrahend))
