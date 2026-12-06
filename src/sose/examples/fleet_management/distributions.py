"""Bounded distribution families of the Fleet operational quantities (#773).

Each family maps one ``U[0, 1)`` draw to one value by its inverse CDF, so a value is
a pure function of one ``CounterRandomSource`` draw and never of draw order. Normal
and log-normal families are *truncated*, not clipped: the inverse CDF is evaluated on
``[F(low), F(high)]``, so no probability mass piles up on a bound and every value lies
in ``[low, high]``. A truncation must keep at least ``MIN_MASS`` of the untruncated
distribution, so a bound can only cut a tail, never redefine the distribution.

``cdf`` and ``mean`` are exact, for the statistical tests and for documentation.
No process-global random state is used: a family never draws, it only transforms.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from statistics import NormalDist
from typing import ClassVar, Protocol

MIN_MASS = 0.01
_EPS = 1e-12
_STANDARD = NormalDist()


class DistributionError(ValueError):
    """A distribution parameter is missing, not finite, or inconsistent."""


class Distribution(Protocol):
    family: ClassVar[str]

    def quantile(self, u: float) -> float: ...
    def cdf(self, x: float) -> float: ...
    def mean(self) -> float: ...
    def support(self) -> tuple[float, float]: ...


def describe(distribution: Distribution) -> dict[str, object]:
    """The family and parameters of ``distribution`` as a JSON-ready mapping."""
    return {"family": distribution.family, **asdict(distribution)}  # type: ignore[call-overload]


def _finite(**values: float) -> None:
    for name, value in values.items():
        if not isinstance(value, int | float) or isinstance(value, bool) or not math.isfinite(
            value
        ):
            raise DistributionError(f"{name} must be a finite number, got {value!r}")


def _ordered(low: float, high: float) -> None:
    if not low < high:
        raise DistributionError(f"low ({low}) must be below high ({high})")


def _clamp(value: float, low: float, high: float) -> float:
    return min(max(value, low), high)


@dataclass(frozen=True)
class Fixed:
    """A degenerate distribution: always ``value``. For explicit deterministic scenarios."""

    family: ClassVar[str] = "fixed"
    value: float

    def __post_init__(self) -> None:
        _finite(value=self.value)

    def quantile(self, u: float) -> float:
        return self.value

    def cdf(self, x: float) -> float:
        return 1.0 if x >= self.value else 0.0

    def mean(self) -> float:
        return self.value

    def support(self) -> tuple[float, float]:
        return (self.value, self.value)


@dataclass(frozen=True)
class Uniform:
    """Continuous uniform on ``[low, high)``."""

    family: ClassVar[str] = "uniform"
    low: float
    high: float

    def __post_init__(self) -> None:
        _finite(low=self.low, high=self.high)
        _ordered(self.low, self.high)

    def quantile(self, u: float) -> float:
        return _clamp(self.low + u * (self.high - self.low), self.low, self.high)

    def cdf(self, x: float) -> float:
        return _clamp((x - self.low) / (self.high - self.low), 0.0, 1.0)

    def mean(self) -> float:
        return (self.low + self.high) / 2

    def support(self) -> tuple[float, float]:
        return (self.low, self.high)


@dataclass(frozen=True)
class Triangular:
    """Triangular on ``[low, high]`` with its peak at ``mode``."""

    family: ClassVar[str] = "triangular"
    low: float
    mode: float
    high: float

    def __post_init__(self) -> None:
        _finite(low=self.low, mode=self.mode, high=self.high)
        _ordered(self.low, self.high)
        if not self.low <= self.mode <= self.high:
            raise DistributionError(f"mode ({self.mode}) must lie in [low, high]")

    def quantile(self, u: float) -> float:
        low, mode, high = self.low, self.mode, self.high
        width = high - low
        if u < (mode - low) / width:
            value = low + math.sqrt(u * width * (mode - low))
        else:
            value = high - math.sqrt((1 - u) * width * (high - mode))
        return _clamp(value, low, high)

    def cdf(self, x: float) -> float:
        low, mode, high = self.low, self.mode, self.high
        if x <= low:
            return 0.0
        if x >= high:
            return 1.0
        if x <= mode:
            return (x - low) ** 2 / ((high - low) * (mode - low))
        return 1 - (high - x) ** 2 / ((high - low) * (high - mode))

    def mean(self) -> float:
        return (self.low + self.mode + self.high) / 3

    def support(self) -> tuple[float, float]:
        return (self.low, self.high)


@dataclass(frozen=True)
class TruncatedNormal:
    """Normal(``mu``, ``sd``) truncated to ``[low, high]``.

    ``mu`` and ``sd`` are the parameters of the untruncated normal; ``mean()`` is the
    mean after truncation.
    """

    family: ClassVar[str] = "truncated_normal"
    mu: float
    sd: float
    low: float
    high: float

    def __post_init__(self) -> None:
        _finite(mu=self.mu, sd=self.sd, low=self.low, high=self.high)
        if self.sd <= 0:
            raise DistributionError(f"sd must be > 0, got {self.sd}")
        _ordered(self.low, self.high)
        if self._mass() < MIN_MASS:
            raise DistributionError(
                f"[{self.low}, {self.high}] keeps less than {MIN_MASS} of the distribution"
            )

    def _z(self, x: float) -> float:
        return (x - self.mu) / self.sd

    def _bounds(self) -> tuple[float, float]:
        return _STANDARD.cdf(self._z(self.low)), _STANDARD.cdf(self._z(self.high))

    def _mass(self) -> float:
        lower, upper = self._bounds()
        return upper - lower

    def quantile(self, u: float) -> float:
        lower, upper = self._bounds()
        p = _clamp(lower + u * (upper - lower), _EPS, 1 - _EPS)
        return _clamp(self.mu + self.sd * _STANDARD.inv_cdf(p), self.low, self.high)

    def cdf(self, x: float) -> float:
        lower, upper = self._bounds()
        x = _clamp(x, self.low, self.high)
        return _clamp((_STANDARD.cdf(self._z(x)) - lower) / (upper - lower), 0.0, 1.0)

    def mean(self) -> float:
        alpha, beta = self._z(self.low), self._z(self.high)
        shift = (_STANDARD.pdf(alpha) - _STANDARD.pdf(beta)) / self._mass()
        return self.mu + self.sd * shift

    def support(self) -> tuple[float, float]:
        return (self.low, self.high)


@dataclass(frozen=True)
class TruncatedLogNormal:
    """Log-normal with median ``median`` and log-scale ``sigma``, truncated to ``[low, high]``.

    ``log(X)`` is Normal(``log(median)``, ``sigma``) truncated to
    ``[log(low), log(high)]``; ``low`` must be positive.
    """

    family: ClassVar[str] = "truncated_lognormal"
    median: float
    sigma: float
    low: float
    high: float

    def __post_init__(self) -> None:
        _finite(median=self.median, sigma=self.sigma, low=self.low, high=self.high)
        if self.median <= 0 or self.low <= 0:
            raise DistributionError("median and low must be > 0 for a log-normal")
        self._log()

    def _log(self) -> TruncatedNormal:
        _ordered(self.low, self.high)
        return TruncatedNormal(math.log(self.median), self.sigma, math.log(self.low),
                               math.log(self.high))

    def quantile(self, u: float) -> float:
        return _clamp(math.exp(self._log().quantile(u)), self.low, self.high)

    def cdf(self, x: float) -> float:
        return self._log().cdf(math.log(_clamp(x, self.low, self.high)))

    def mean(self) -> float:
        inner = self._log()
        alpha, beta = inner._z(inner.low), inner._z(inner.high)
        kept = _STANDARD.cdf(beta - self.sigma) - _STANDARD.cdf(alpha - self.sigma)
        return math.exp(inner.mu + self.sigma**2 / 2) * kept / inner._mass()

    def support(self) -> tuple[float, float]:
        return (self.low, self.high)
