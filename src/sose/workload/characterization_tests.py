"""One declared statistical test per characterized quantity (#906).

Each builder pools the samples of every seed of one configuration and returns a
``Quantity``: its mechanistic source (the ground-truth claim ids of #699), the
test, the expectation derived from the configuration alone, a summary of what
was observed, the statistic and its p-value or bound. Verdicts are assigned
later, once the family's per-test level is known (``characterization``).
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace

from sose.workload import stat_tests
from sose.workload.characterization_samples import (
    ServiceDistribution,
    ServiceProbe,
    arrival_span,
    interval_counts,
    service_distribution,
    service_durations,
    service_values,
)
from sose.workload.ground_truth import _deterministic_count, _normalized_weights
from sose.workload.observation import WorkloadObservation
from sose.workload.spec import PoissonArrivals

PASS, REJECT = "pass", "reject"
INSUFFICIENT, NOT_DERIVABLE = "insufficient", "not_derivable"
ARRIVAL_SOURCE = "workload.mechanistic.arrival_count"
SERVICE_SOURCE = "workload.mechanistic.offered_load"
# Cochran's rule: every expected cell count of a chi-square goodness-of-fit test, and
# the expected count per interval of the dispersion test, must be >= 5; otherwise
# the quantity is reported ``insufficient``.
MIN_EXPECTED = 5.0
MIN_KS_SAMPLE = 20


@dataclass(frozen=True, slots=True)
class Quantity:
    name: str
    sources: tuple[str, ...]
    test: str
    statistical: bool = False  # True: its test spends a share of the family's alpha
    expected: object = None
    observed: Mapping[str, object] = field(default_factory=dict)
    statistic: float | None = None
    df: int | None = None
    p_value: float | None = None
    p_kind: str | None = None  # "exact", "asymptotic" or "bound"
    verdict: str | None = None
    reason: str | None = None
    power: Mapping[str, object] | None = None


def not_derivable(name: str, sources: tuple[str, ...], reason: str) -> Quantity:
    return Quantity(name, sources, test="none", verdict=NOT_DERIVABLE, reason=reason)


def summary(values: Sequence[float]) -> dict[str, object]:
    """Distribution summary of a pooled sample."""
    if not values:
        return {"n": 0}
    ordered = sorted(values)
    q1, median, q3 = statistics.quantiles(ordered, n=4, method="inclusive") if len(ordered) > 1 else [
        ordered[0]] * 3
    return {"n": len(ordered), "min": ordered[0], "q1": q1, "median": median, "q3": q3,
            "max": ordered[-1], "mean": statistics.fmean(ordered),
            "sd": statistics.stdev(ordered) if len(ordered) > 1 else 0.0}


# -- arrivals --------------------------------------------------------------------

def _poisson_reason(observation: WorkloadObservation) -> str | None:
    spec = observation.spec
    if not isinstance(spec.arrival, PoissonArrivals):
        return "arrivals are not a Poisson process"
    if spec.horizon is not None and spec.horizon.max_cases is not None:
        return "horizon.max_cases can truncate the Poisson count"
    return None


def _poisson_mean(observation: WorkloadObservation) -> float:
    arrival = observation.spec.arrival
    return arrival.rate * (arrival_span(observation) / arrival.per)


def arrival_total(observations: Sequence[WorkloadObservation]) -> Quantity:
    name, sources = "arrivals.total", (ARRIVAL_SOURCE,)
    counts = [sum(interval_counts(o, 1)) for o in observations]
    observed = {"total": sum(counts), "per_seed": summary(counts)}
    if not isinstance(observations[0].spec.arrival, PoissonArrivals):
        expected = sum(_deterministic_count(o) for o in observations)
        verdict = PASS if expected == sum(counts) else REJECT
        return Quantity(name, sources, "exact count", expected=expected, observed=observed,
                        verdict=verdict)
    reason = _poisson_reason(observations[0])
    if reason is not None:
        return not_derivable(name, sources, reason)
    mu = sum(_poisson_mean(o) for o in observations)
    return Quantity(name, sources, "two-sided exact Poisson test of the pooled count",
                    statistical=True, expected=mu, observed=observed, statistic=float(sum(counts)),
                    p_value=stat_tests.poisson_two_sided(sum(counts), mu), p_kind="exact")


def arrival_dispersion(observations: Sequence[WorkloadObservation], bins: int) -> Quantity:
    name, sources = "arrivals.dispersion", (ARRIVAL_SOURCE,)
    reason = _poisson_reason(observations[0])
    if reason is not None:
        return not_derivable(name, sources, reason)
    test = f"two-sided index of dispersion over {bins} equal intervals per seed, chi-square(k - 1)"
    if len({arrival_span(o) for o in observations}) != 1:
        return Quantity(name, sources, test, statistical=True, verdict=INSUFFICIENT,
                        reason="seeds observed different arrival spans; intervals are not comparable")
    per_interval = _poisson_mean(observations[0]) / bins
    if per_interval < MIN_EXPECTED:
        return Quantity(name, sources, test, statistical=True, expected=1.0, verdict=INSUFFICIENT,
                        reason=f"the expected count per interval {per_interval:.3g} is below {MIN_EXPECTED}")
    counts = [c for o in observations for c in interval_counts(o, bins)]
    mean = statistics.fmean(counts)
    observed = {"intervals": len(counts), "mean": mean, "variance": statistics.variance(counts)}
    if mean <= 0:
        return Quantity(name, sources, test, statistical=True, observed=observed,
                        verdict=INSUFFICIENT, reason="no arrival observed")
    statistic = sum((c - mean) ** 2 for c in counts) / mean
    df = len(counts) - 1
    return Quantity(name, sources, test, statistical=True, expected=1.0, observed=observed,
                    statistic=statistic, df=df, p_value=stat_tests.chi2_two_sided(statistic, df),
                    p_kind="asymptotic")


# -- decision shares -------------------------------------------------------------

def _share_reason(observation: WorkloadObservation, point, weights) -> str | None:
    if not point.always_enabled:
        return "candidates may be disabled when the point is reached; weights alone do not fix the shares"
    if weights is None:
        return "the decision weights are dynamic or all zero"
    return None


def _pooled_counts(observations, point) -> dict[str, int]:
    counts = dict.fromkeys(sorted(point.candidates), 0)
    for observation in observations:
        for event, count in observation.decisions.get(point.name, {}).items():
            counts[event] = counts.get(event, 0) + count
    return counts


def _forced(name, sources, weights, counts, observed) -> Quantity:
    """At least one zero weight: the events it disables must never be chosen.

    Whether the quantity is statistical depends on the weights alone (two or
    more live events), never on the counts, so ``m`` stays fixed by the profile.
    """
    live = {e: p for e, p in weights.items() if p > 0}
    chosen_disabled = any(counts[e] for e in weights if e not in live)
    if len(live) == 1 or chosen_disabled:
        return Quantity(name, sources, "exact: zero-weight events never chosen",
                        statistical=len(live) > 1, expected=weights, observed=observed,
                        verdict=REJECT if chosen_disabled else PASS)
    total = sum(live.values())
    return _chi_square(name, sources, {e: p / total for e, p in live.items()},
                       {e: counts[e] for e in live}, observed, expected=weights)


def _chi_square(name, sources, probabilities, counts, observed, *, expected=None) -> Quantity:
    n = sum(counts.values())
    test = "chi-square goodness of fit to the normalized weights, df = candidates - 1"
    expected = probabilities if expected is None else expected
    if n == 0 or min(n * p for p in probabilities.values()) < MIN_EXPECTED:
        return Quantity(name, sources, test, statistical=True, expected=expected, observed=observed,
                        verdict=INSUFFICIENT,
                        reason=f"an expected count is below {MIN_EXPECTED} (n = {n})")
    statistic = sum((counts[e] - n * p) ** 2 / (n * p) for e, p in probabilities.items())
    df = len(probabilities) - 1
    return Quantity(name, sources, test, statistical=True, expected=expected, observed=observed,
                    statistic=statistic, df=df, p_value=stat_tests.chi2_sf(statistic, df),
                    p_kind="asymptotic")


def decision_shares(observations: Sequence[WorkloadObservation]) -> list[Quantity]:
    """One chi-square test per decision point, over the pooled choice counts."""
    first, quantities = observations[0], []
    for point_name, point in sorted(first.support.decision_points.items()):
        name = f"decision.{point_name}.shares"
        sources = tuple(f"workload.mechanistic.decision.{point_name}.{e}" for e in sorted(point.candidates))
        weights = _normalized_weights(first, point)
        reason = _share_reason(first, point, weights)
        if reason is not None:
            quantities.append(not_derivable(name, sources, reason))
            continue
        counts = _pooled_counts(observations, point)
        n = sum(counts.values())
        observed = {"n": n, "counts": counts,
                    "shares": {e: (c / n if n else None) for e, c in counts.items()}}
        if any(p == 0 for p in weights.values()):
            quantities.append(_forced(name, sources, weights, counts, observed))
        else:
            quantities.append(_chi_square(name, sources, weights, counts, observed))
    return quantities


# -- service ---------------------------------------------------------------------

def _distribution_test(name, sources, values, distribution: ServiceDistribution, extra) -> Quantity:
    observed = {**summary(values), **extra}
    expected = distribution.as_data()
    if distribution.kind == "constant":
        tolerance = 1e-6 * max(1.0, abs(distribution.low))
        verdict = PASS if all(abs(v - distribution.low) <= tolerance for v in values) else REJECT
        return Quantity(name, sources, "exact: every value equals the constant", expected=expected,
                        observed=observed, verdict=verdict)
    test = "one-sample Kolmogorov-Smirnov against the declared uniform, DKW (Massart) bound"
    if len(values) < MIN_KS_SAMPLE:
        return Quantity(name, sources, test, statistical=True, expected=expected, observed=observed,
                        verdict=INSUFFICIENT, reason=f"fewer than {MIN_KS_SAMPLE} values")
    statistic = stat_tests.ks_statistic(values, distribution.cdf)
    return Quantity(name, sources, test, statistical=True, expected=expected, observed=observed,
                    statistic=statistic, p_value=stat_tests.dkw_bound(len(values), statistic),
                    p_kind="bound")


def _service_setup(observations):
    """The service model and its declared distribution, or the reason there are none."""
    first = observations[0]
    factory = first.support.service_model
    if factory is None:
        return None, None, "the domain declares no service model"
    model = factory(first.spec)
    distribution = None if model is None else service_distribution(first.spec, model)
    if distribution is None:
        return None, None, "the service attribute has no derivable distribution"
    return model, distribution, None


def service(observations: Sequence[WorkloadObservation], probe: ServiceProbe | None) -> list[Quantity]:
    """The service attribute values and, with a probe, the durations they schedule."""
    values_name, durations_name = "service.values", "service.durations"
    sources = (SERVICE_SOURCE,)
    model, distribution, reason = _service_setup(observations)
    if reason is not None:
        return [not_derivable(values_name, sources, reason), not_derivable(durations_name, sources, reason)]
    values = [v for o in observations for v in service_values(o, model)]
    quantities = [_distribution_test(values_name, sources, values, distribution, {})]
    if probe is None:
        quantities.append(not_derivable(durations_name, sources,
                                        "no transition is declared to last exactly the service"))
        return quantities
    durations, unfinished = [], 0
    for observation in observations:
        sample, missing = service_durations(observation, probe, model, distribution.high)
        durations.extend(sample)
        unfinished += missing
    extra = {"transition": f"{probe.start_event} -> {probe.end_event}", "unfinished": unfinished}
    quantity = _distribution_test(durations_name, sources, durations, distribution, extra)
    if unfinished:
        quantity = _with_unfinished(quantity, unfinished)
    return [*quantities, quantity]


def _with_unfinished(quantity: Quantity, unfinished: int) -> Quantity:
    # ``statistical`` is kept: it was fixed by the declared distribution, not by the data.
    return replace(quantity, verdict=REJECT,
                   reason=f"{unfinished} service rounds did not end within their declared service")


def min_detectable(quantity: Quantity, alpha: float, power: float) -> dict[str, object] | None:
    """The smallest effect the test detects with ``power`` at level ``alpha``.

    Normal approximation for counts and shares; a DKW bound for KS distances.
    """
    z = stat_tests.normal_quantile(1 - alpha / 2) + stat_tests.normal_quantile(power)
    if quantity.name == "arrivals.total" and quantity.expected:
        return {"power": power, "relative_rate_shift": z / math.sqrt(quantity.expected)}
    if quantity.name == "arrivals.dispersion":
        # The index is df * (variance / mean), with sd sqrt(2 df) under the null.
        return {"power": power, "variance_to_mean_ratio": 1 + z * math.sqrt(2 / quantity.df)}
    n = quantity.observed.get("n")
    binary = isinstance(quantity.expected, dict) and len(quantity.expected) == 2
    if quantity.name.startswith("decision.") and binary and n:
        p = min(quantity.expected.values())
        return {"power": power, "share_shift": z * math.sqrt(p * (1 - p) / n)}
    if quantity.p_kind == "bound" and n:
        # DKW on both sides: under H0 D_n reaches `critical` with probability <= alpha;
        # if the true sup distance is >= critical + margin, D_n >= critical with
        # probability >= power. Exact for every n, no approximation.
        critical = math.sqrt(math.log(2 / alpha) / (2 * n))
        margin = math.sqrt(math.log(2 / (1 - power)) / (2 * n))
        return {"power": power, "ks_distance": critical + margin}
    return None
