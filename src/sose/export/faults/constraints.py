"""Declared validity constraints of a fault profile (TRD-0009, section 4)."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TypeGuard

from ..schema import Column, ExportContractError

_NUMERIC_TYPES = frozenset({"integer", "number"})
_TEXT_TYPES = frozenset({"string", "timestamp"})


class FaultProfileError(ExportContractError):
    """A fault profile is malformed or does not fit the dataset it targets."""


def is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def is_number(value: object) -> TypeGuard[int | float]:
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


@dataclass(frozen=True)
class ColumnConstraint:
    """A declared validity rule: exactly one of ``enum``, a range, or ``pattern``."""

    enum: tuple[object, ...] | None = None
    minimum: float | None = None
    maximum: float | None = None
    pattern: str | None = None

    def __post_init__(self) -> None:
        has_range = self.minimum is not None or self.maximum is not None
        kinds = [self.enum is not None, has_range, self.pattern is not None]
        if kinds.count(True) != 1:
            raise FaultProfileError("a constraint is exactly one of enum, min/max or pattern")
        if self.enum is not None and not self.enum:
            raise FaultProfileError("an enum constraint needs at least one value")
        _check_bounds(self.minimum, self.maximum)
        if self.pattern is not None:
            _check_pattern(self.pattern)

    @property
    def kind(self) -> str:
        if self.enum is not None:
            return "enum"
        return "pattern" if self.pattern is not None else "range"

    def holds(self, value: object) -> bool:
        if self.enum is not None:
            return any(type(value) is type(v) and value == v for v in self.enum)
        if self.pattern is not None:
            return isinstance(value, str) and re.fullmatch(self.pattern, value) is not None
        low = -math.inf if self.minimum is None else self.minimum
        high = math.inf if self.maximum is None else self.maximum
        return is_number(value) and low <= value <= high

    def fits(self, column: Column) -> bool:
        """Whether this kind of constraint can apply to the column's type."""
        if self.kind == "range":
            return column.type in _NUMERIC_TYPES
        return self.kind == "enum" or column.type in _TEXT_TYPES

    @classmethod
    def from_dict(cls, data: Mapping) -> ColumnConstraint:
        unknown = set(data) - {"enum", "min", "max", "pattern"}
        if unknown:
            raise FaultProfileError(f"unknown constraint keys {sorted(unknown)}")
        enum = data.get("enum")
        return cls(enum=None if enum is None else tuple(enum), minimum=data.get("min"),
                   maximum=data.get("max"), pattern=data.get("pattern"))

    def to_dict(self) -> dict:
        raw = {"enum": None if self.enum is None else list(self.enum), "min": self.minimum,
               "max": self.maximum, "pattern": self.pattern}
        return {key: value for key, value in raw.items() if value is not None}


def _check_bounds(minimum: object, maximum: object) -> None:
    bounds = [b for b in (minimum, maximum) if b is not None]
    numbers = [b for b in bounds if is_number(b)]
    if numbers != bounds or numbers != sorted(numbers):
        raise FaultProfileError("range bounds must be finite numbers with min <= max")


def _check_pattern(pattern: str) -> None:
    try:
        re.compile(pattern)
    except (re.error, TypeError) as exc:
        raise FaultProfileError(f"invalid pattern {pattern!r}: {exc}") from exc
