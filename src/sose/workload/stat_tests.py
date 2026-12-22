"""Pure-Python reference distributions for workload characterization (#906).

No scipy and no numpy (maintainer decision, 2026-12-22). Each function is
pinned by a unit test against published table values:

- chi-square and Poisson tails through the regularized incomplete gamma
  function (series below ``a + 1``, Lentz continued fraction above, as in
  Press et al., *Numerical Recipes*, section 6.2);
- the one-sample Kolmogorov-Smirnov statistic, whose tail is bounded by the
  Dvoretzky-Kiefer-Wolfowitz inequality with Massart's constant,
  ``P(D_n > d) <= 2 exp(-2 n d^2)``. The bound is conservative for every ``n``
  and continuous ``F``, so a rejection at level ``alpha`` keeps its false-alarm
  rate at or below ``alpha``;
- the standard normal quantile, used only to state power, never a verdict.

The Poisson tail is exact and the DKW bound conservative, so a test built on them
keeps its level for any sample. The chi-square tail is exact for a chi-square
variable, but a goodness-of-fit or dispersion statistic is chi-square only
asymptotically: callers enforce an expected count of at least 5 per cell.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence

_EPS = 1e-15
_TINY = 1e-300
_MAX_ITER = 100_000


def _gamma_series(a: float, x: float) -> float:
    """Lower regularized gamma ``P(a, x)`` by its series; converges for ``x < a + 1``."""
    term = total = 1.0 / a
    denominator = a
    for _ in range(_MAX_ITER):
        denominator += 1.0
        term *= x / denominator
        total += term
        if abs(term) < abs(total) * _EPS:
            break
    return total * math.exp(-x + a * math.log(x) - math.lgamma(a))


def _gamma_fraction(a: float, x: float) -> float:
    """Upper regularized gamma ``Q(a, x)`` by its continued fraction; for ``x >= a + 1``."""
    b = x + 1.0 - a
    c = 1.0 / _TINY
    d = 1.0 / b
    h = d
    for i in range(1, _MAX_ITER):
        an = -i * (i - a)
        b += 2.0
        d = an * d + b
        d = _TINY if abs(d) < _TINY else d
        c = b + an / c
        c = _TINY if abs(c) < _TINY else c
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < _EPS:
            break
    return h * math.exp(-x + a * math.log(x) - math.lgamma(a))


def gamma_p(a: float, x: float) -> float:
    """Lower regularized incomplete gamma function ``P(a, x)``."""
    if a <= 0 or x < 0:
        raise ValueError("gamma_p needs a > 0 and x >= 0")
    if x == 0:
        return 0.0
    if x < a + 1.0:
        return min(1.0, _gamma_series(a, x))
    return max(0.0, 1.0 - _gamma_fraction(a, x))


def gamma_q(a: float, x: float) -> float:
    """Upper regularized incomplete gamma function ``Q(a, x) = 1 - P(a, x)``."""
    if a <= 0 or x < 0:
        raise ValueError("gamma_q needs a > 0 and x >= 0")
    if x == 0:
        return 1.0
    if x < a + 1.0:
        return max(0.0, 1.0 - _gamma_series(a, x))
    return min(1.0, _gamma_fraction(a, x))


def chi2_sf(x: float, df: int) -> float:
    """``P(X >= x)`` for ``X ~ chi-square(df)``."""
    if df < 1:
        raise ValueError("chi-square needs df >= 1")
    return 1.0 if x <= 0 else gamma_q(df / 2.0, x / 2.0)


def chi2_cdf(x: float, df: int) -> float:
    """``P(X <= x)`` for ``X ~ chi-square(df)``."""
    return 1.0 - chi2_sf(x, df)


def poisson_cdf(k: int, mu: float) -> float:
    """``P(X <= k)`` for ``X ~ Poisson(mu)``: ``Q(k + 1, mu)``."""
    if mu <= 0:
        raise ValueError("Poisson mean must be > 0")
    return 0.0 if k < 0 else gamma_q(k + 1.0, mu)


def poisson_sf(k: int, mu: float) -> float:
    """``P(X >= k)`` for ``X ~ Poisson(mu)``: ``P(k, mu)``."""
    if mu <= 0:
        raise ValueError("Poisson mean must be > 0")
    return 1.0 if k <= 0 else gamma_p(float(k), mu)


def poisson_two_sided(k: int, mu: float) -> float:
    """Exact two-sided Poisson p-value by doubling the smaller tail (conservative)."""
    return min(1.0, 2.0 * min(poisson_cdf(k, mu), poisson_sf(k, mu)))


def chi2_two_sided(x: float, df: int) -> float:
    """Two-sided p-value of a statistic that is chi-square(df) under the null."""
    return min(1.0, 2.0 * min(chi2_sf(x, df), chi2_cdf(x, df)))


def ks_statistic(sample: Sequence[float], cdf: Callable[[float], float]) -> float:
    """One-sample Kolmogorov-Smirnov ``D_n = sup |F_n(x) - F(x)|``."""
    if not sample:
        raise ValueError("the KS statistic needs a non-empty sample")
    ordered = sorted(sample)
    n = len(ordered)
    distance = 0.0
    for i, value in enumerate(ordered):
        f = cdf(value)
        distance = max(distance, (i + 1) / n - f, f - i / n)
    return distance


def dkw_bound(n: int, d: float) -> float:
    """Massart's DKW bound on ``P(D_n >= d)``: ``min(1, 2 exp(-2 n d^2))``."""
    if n < 1:
        raise ValueError("the DKW bound needs n >= 1")
    return min(1.0, 2.0 * math.exp(-2.0 * n * d * d))


def normal_sf(z: float) -> float:
    return 0.5 * math.erfc(z / math.sqrt(2.0))


def normal_quantile(p: float) -> float:
    """``z`` with ``P(Z <= z) = p`` for a standard normal ``Z``, by bisection."""
    if not 0.0 < p < 1.0:
        raise ValueError("normal_quantile needs 0 < p < 1")
    low, high = -40.0, 40.0
    for _ in range(200):
        mid = (low + high) / 2.0
        if 1.0 - normal_sf(mid) < p:
            low = mid
        else:
            high = mid
    return (low + high) / 2.0
