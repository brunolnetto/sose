"""Exogenous input series contract v1 (#710): units, provenance and the typed series.

An *input series* is a set of values that SOSE does **not** simulate (market
totals, competitor shares, wallet sizes, search volumes, KPI targets, external
forecasts, other configured numbers). It is supplied by configuration with its
unit, calendar period grid, dimensions, version and provenance, and every
result computed from it is ``input_dependent`` (tier 5 of
``docs/architecture/metric-catalog-derivation.md``). It is never simulated
output and never EMPIRICAL ground truth by itself (ADR-0003).

Every model validates on construction. Nothing here reads persistence.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from types import MappingProxyType

from sose.accounting.financial_metrics import Derivability
from sose.core.identity import deterministic_id

from .errors import ExogenousInputError
from .periods import Granularity, ordinal, span

CONTRACT = "sose.exogenous_input"
CONTRACT_VERSION = "1.0"
CONTRACT_MAJOR = 1
DATA_ORIGIN = "exogenous"
# The financial metrics' derivability (#740): a value that needs a configured input is
# input-dependent. One vocabulary, not a parallel classification.
DERIVABILITY = Derivability.INPUT_DEPENDENT.value
GROUND_TRUTH = "ineligible"
STATEMENT = ("Configured exogenous input; SOSE did not simulate or observe it "
             "(no market, competitor, customer wallet or target is simulated).")
# Wall-clock fields would make equal inputs serialize differently.
FORBIDDEN_FIELDS = frozenset({"exported_at", "generated_at", "created_on", "wall_time", "now"})
NAME = re.compile(r"[a-z0-9][a-z0-9_.:-]*")
_CURRENCY = re.compile(r"[A-Z]{3}")
# Fields a serialized series carries but a configured one may omit; they must recompute.
_COMPUTED = frozenset({"series_id", "content_sha256", "data_origin", "derivability",
                       "ground_truth", "statement"})
_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_DURATIONS = frozenset({"seconds", "minutes", "hours", "days"})


class Dimension(StrEnum):
    """Physical kind of a unit. Values of different units are never combined."""

    MONEY = "money"
    COUNT = "count"
    QUANTITY = "quantity"
    DURATION = "duration"
    RATIO = "ratio"


class SeriesKind(StrEnum):
    MARKET_SIZE = "market_size"
    COMPETITOR_SHARE = "competitor_share"
    WALLET_SIZE = "wallet_size"
    SEARCH_VOLUME = "search_volume"
    KPI_TARGET = "kpi_target"
    EXTERNAL_FORECAST = "external_forecast"
    CONFIGURED_VALUE = "configured_value"


class MissingPolicy(StrEnum):
    """How a gap in coverage is handled. No policy interpolates or fills a gap."""

    REJECT = "reject"  # every period of the coverage must hold a value
    MARK = "mark"  # a gap is an explicit missing point with a reason


_ANY = frozenset(Dimension)
_LEVELS = frozenset({Dimension.MONEY, Dimension.COUNT, Dimension.QUANTITY})
# kind -> (allowed unit dimensions, lower bound, upper bound)
KIND_RULES: Mapping[SeriesKind, tuple[frozenset[Dimension], float | None, float | None]] = (
    MappingProxyType({
        SeriesKind.MARKET_SIZE: (_LEVELS, 0, None),
        SeriesKind.COMPETITOR_SHARE: (frozenset({Dimension.RATIO}), 0, 1),
        SeriesKind.WALLET_SIZE: (frozenset({Dimension.MONEY}), 0, None),
        SeriesKind.SEARCH_VOLUME: (frozenset({Dimension.COUNT}), 0, None),
        SeriesKind.KPI_TARGET: (_ANY, None, None),
        SeriesKind.EXTERNAL_FORECAST: (_LEVELS, 0, None),
        SeriesKind.CONFIGURED_VALUE: (_ANY, None, None),
    }))


def canonical_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False)


def sha256_hex(value: object) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def is_sha256(value: object) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def _text(value: object, what: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ExogenousInputError(f"{what} is required")
    return value


def _name(value: object, what: str) -> str:
    if not isinstance(value, str) or not NAME.fullmatch(value):
        raise ExogenousInputError(f"{what} must match {NAME.pattern}")
    return value


def _date(value: object, what: str) -> date:
    if not isinstance(value, str) or not _ISO_DATE.fullmatch(value):
        raise ExogenousInputError(f"{what} must be an ISO date YYYY-MM-DD")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ExogenousInputError(f"{what} {value!r} is not a calendar date") from exc


@dataclass(frozen=True)
class Unit:
    """``money:<ISO 4217>`` (integer minor units), ``count:<thing>``,
    ``quantity:<unit>``, ``duration:<seconds|minutes|hours|days>`` or ``ratio:fraction``."""

    dimension: Dimension
    measure: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "dimension", Dimension(self.dimension))
        if self.dimension is Dimension.MONEY and not (
                isinstance(self.measure, str) and _CURRENCY.fullmatch(self.measure)):
            raise ExogenousInputError("a money unit needs an ISO 4217 currency code")
        if self.dimension is Dimension.RATIO and self.measure != "fraction":
            raise ExogenousInputError("a ratio unit is 'fraction' (1.0 is 100%)")
        if self.dimension is Dimension.DURATION and self.measure not in _DURATIONS:
            raise ExogenousInputError(f"a duration unit is one of {sorted(_DURATIONS)}")
        if self.dimension in {Dimension.COUNT, Dimension.QUANTITY}:
            _name(self.measure, f"{self.dimension} unit")

    @classmethod
    def parse(cls, text: str) -> Unit:
        dimension, sep, measure = text.partition(":") if isinstance(text, str) else ("", "", "")
        if not sep:
            raise ExogenousInputError(f"unit must be '<dimension>:<measure>', got {text!r}")
        try:
            return cls(Dimension(dimension), measure)
        except ValueError as exc:
            raise ExogenousInputError(f"invalid unit {text!r}: {exc}") from exc

    def __str__(self) -> str:
        return f"{self.dimension}:{self.measure}"

    def accepts(self, value: object) -> bool:
        """Money and counts are integers; other units are finite numbers."""
        if isinstance(value, bool) or not isinstance(value, int | float):
            return False
        if self.dimension in {Dimension.MONEY, Dimension.COUNT}:
            return isinstance(value, int)
        return math.isfinite(value)


RATIO = Unit(Dimension.RATIO, "fraction")


@dataclass(frozen=True)
class Provenance:
    """Where a series version came from. ``ingested_on`` is when it entered SOSE's
    configuration; ``as_of`` is the date its source describes or published it."""

    source: str
    reference: str
    as_of: str
    ingested_on: str
    note: str | None = None

    def __post_init__(self) -> None:
        _text(self.source, "provenance source")
        _text(self.reference, "provenance reference")
        if _date(self.ingested_on, "ingested_on") < _date(self.as_of, "as_of"):
            raise ExogenousInputError("ingested_on cannot precede the source's as_of date")
        if self.note is not None:
            _text(self.note, "provenance note")

    def to_dict(self) -> dict[str, object]:
        return {"source": self.source, "reference": self.reference, "as_of": self.as_of,
                "ingested_on": self.ingested_on, "note": self.note}


@dataclass(frozen=True)
class Point:
    """The value of one period, or an explicit gap with its reason (never a filled value)."""

    period: str
    value: int | float | None
    missing_reason: str | None = None

    def __post_init__(self) -> None:
        if (self.value is None) == (self.missing_reason is None):
            raise ExogenousInputError(
                f"{self.period}: a point holds a value or a missing_reason, exactly one")
        if self.missing_reason is not None:
            _text(self.missing_reason, f"{self.period}: missing_reason")

    @property
    def missing(self) -> bool:
        return self.value is None

    def to_dict(self) -> dict[str, object]:
        return {"period": self.period, "value": self.value, "missing_reason": self.missing_reason}


def series_id(name: str) -> str:
    """Identity of a series across its versions."""
    return deterministic_id("sose.exogenous.series", name, CONTRACT_MAJOR)


def freeze_dimensions(values: Mapping[str, str]) -> Mapping[str, str]:
    if not isinstance(values, Mapping):
        raise ExogenousInputError("dimensions must be a mapping")
    for key, value in values.items():
        _name(key, "dimension name")
        _text(value, f"dimension {key}")
    return MappingProxyType(dict(sorted(values.items())))


@dataclass(frozen=True)
class InputSeries:
    """One version of one exogenous series over a contiguous coverage of periods."""

    name: str
    kind: SeriesKind
    unit: Unit
    granularity: Granularity
    dimensions: Mapping[str, str]
    start: str
    end: str
    points: tuple[Point, ...]
    missing_policy: MissingPolicy
    version: int
    provenance: Provenance
    contract: str = CONTRACT
    contract_version: str = CONTRACT_VERSION

    def __post_init__(self) -> None:
        object.__setattr__(self, "kind", SeriesKind(self.kind))
        object.__setattr__(self, "granularity", Granularity(self.granularity))
        object.__setattr__(self, "missing_policy", MissingPolicy(self.missing_policy))
        object.__setattr__(self, "dimensions", freeze_dimensions(self.dimensions))
        object.__setattr__(self, "points", tuple(self.points))
        if (self.contract, self.contract_version) != (CONTRACT, CONTRACT_VERSION):
            raise ExogenousInputError("unsupported contract or contract_version")
        _name(self.name, "series name")
        if isinstance(self.version, bool) or not isinstance(self.version, int) or self.version < 1:
            raise ExogenousInputError("version must be an integer >= 1")
        self._check_coverage()
        self._check_values()

    def _check_coverage(self) -> None:
        expected = span(self.start, self.end, self.granularity)
        actual = tuple(point.period for point in self.points)
        if actual != expected:
            raise ExogenousInputError(
                f"{self.name}: points must cover every {self.granularity} from {self.start} "
                f"to {self.end} once, in order; a gap is an explicit missing point")

    def _check_values(self) -> None:
        dimensions, low, high = KIND_RULES[self.kind]
        if self.unit.dimension not in dimensions:
            raise ExogenousInputError(f"{self.name}: a {self.kind} series cannot be in {self.unit}")
        for point in self.points:
            if point.missing:
                if self.missing_policy is MissingPolicy.REJECT:
                    raise ExogenousInputError(
                        f"{self.name}: {point.period} is missing under the reject policy")
                continue
            if not self.unit.accepts(point.value):
                raise ExogenousInputError(
                    f"{self.name}: {point.period} value {point.value!r} is not a {self.unit}")
            if (low is not None and point.value < low) or (high is not None and point.value > high):
                raise ExogenousInputError(
                    f"{self.name}: {point.period} value {point.value!r} is outside "
                    f"[{low}, {high}] for a {self.kind}")

    @property
    def series_id(self) -> str:
        return series_id(self.name)

    def point(self, period: str) -> Point:
        """The point of ``period``; a period outside the coverage is an error, never a default."""
        index = ordinal(period, self.granularity) - ordinal(self.start, self.granularity)
        if not 0 <= index < len(self.points):
            raise ExogenousInputError(
                f"{self.name} v{self.version} does not cover {period} ({self.start}..{self.end})")
        return self.points[index]

    def _content(self) -> dict[str, object]:
        return {"contract": self.contract, "contract_version": self.contract_version,
                "series_id": self.series_id, "name": self.name, "kind": str(self.kind),
                "unit": str(self.unit), "granularity": str(self.granularity),
                "dimensions": dict(self.dimensions), "start": self.start, "end": self.end,
                "points": [point.to_dict() for point in self.points],
                "missing_policy": str(self.missing_policy), "version": self.version,
                "provenance": self.provenance.to_dict(), "data_origin": DATA_ORIGIN,
                "derivability": DERIVABILITY, "ground_truth": GROUND_TRUTH,
                "statement": STATEMENT}

    @property
    def content_sha256(self) -> str:
        """SHA-256 of the canonical content: pins this version's values and provenance."""
        return sha256_hex(self._content())

    def to_dict(self) -> dict[str, object]:
        return {**self._content(), "content_sha256": self.content_sha256}

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> InputSeries:
        """Validate a configured or serialized series; recomputed fields must agree."""
        if not isinstance(data, Mapping) or not FORBIDDEN_FIELDS.isdisjoint(data):
            raise ExogenousInputError("a series is a mapping without wall-clock fields")
        try:
            series = cls(
                name=data["name"], kind=data["kind"], unit=Unit.parse(data["unit"]),
                granularity=data["granularity"], dimensions=data.get("dimensions", {}),
                start=data["start"], end=data["end"],
                points=tuple(Point(**dict(point)) for point in data["points"]),
                missing_policy=data["missing_policy"], version=data["version"],
                provenance=Provenance(**dict(data["provenance"])),
                contract=data.get("contract", CONTRACT),
                contract_version=data.get("contract_version", CONTRACT_VERSION))
        except ExogenousInputError:
            raise
        except (KeyError, TypeError, ValueError) as exc:
            raise ExogenousInputError(f"malformed series: {exc}") from exc
        expected = series.to_dict()
        unknown = sorted(set(data) - set(expected))
        if unknown:
            raise ExogenousInputError(f"{series.name}: unknown fields {unknown}")
        for key in _COMPUTED & data.keys():
            if data[key] != expected[key]:
                raise ExogenousInputError(f"{series.name}: {key} does not recompute")
        return series
