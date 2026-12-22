"""Multi-seed statistical characterization of a workload configuration (#906).

This module is pure: it takes stored observations and returns report data. The
runner that builds a job per seed lives in the examples layer
(``sose.examples.workload_characterization_runner``): the workload package sits
below the job runner, its backends and its stores, and imports none of them.

The mechanistic ground truth of #699 states, per run, what the configuration
implies. This harness runs one configuration under a fixed list of seeds, pools
what the runs stored, and tests each quantity against that expectation with a
declared test. A mechanistic expectation is not empirical truth, and a sample is
not the policy: the report keeps both, side by side.

False alarms. Each characterization has a family-wise budget ``alpha``
(default 0.01), split by Bonferroni over the ``m`` quantities whose test is
statistical. Whether a quantity is statistical is fixed by the configuration and
the domain, never by a run's output, so ``m`` is too. A p-value, or a bound on
it, at or below ``alpha / m`` rejects. The level is exact for the Poisson count
test and conservative for the KS test (DKW bound), so the budget holds there for
any sample size; the chi-square goodness-of-fit and dispersion tests are
asymptotic, so their level holds approximately, with every expected count (per
cell, per interval) at least 5 or the quantity is ``insufficient``. Exact checks
(fixed arrivals, a single live event, constant service) cannot reject a correct
generator and spend none of the budget. With a
fixed seed list the generator is deterministic, so the verdict is too: ``alpha``
bounds the probability that a seed list chosen before the run rejects a correct
configuration, and the same list gives the same verdict, byte for byte, every run.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from typing import Any

from sose.workload import characterization_tests as tests
from sose.workload.characterization_samples import ServiceProbe
from sose.workload.observation import WorkloadObservation

SCHEMA = "sose.workload.characterization.v1"
POWER = 0.9
_DIGITS = 12


@dataclass(frozen=True, slots=True)
class Characterization:
    """One domain configuration to characterize, declared before any run.

    ``config`` and ``workload`` are the job's configuration and workload tables
    without a seed; ``triggers`` is the number of ticks each seed runs.
    ``arrival_bins`` splits the arrival span for the dispersion test.
    ``not_derivable`` lists quantities that have no mechanistic expectation, as
    ``(name, reason)``, so the report names them instead of leaving them out.
    """

    name: str
    definition: Any
    config: Mapping[str, object]
    workload: Mapping[str, object]
    triggers: int
    arrival_bins: int = 8
    service_probe: ServiceProbe | None = None
    not_derivable: tuple[tuple[str, str], ...] = ()
    notes: tuple[str, ...] = ()
    alpha: float = 0.01

    def __post_init__(self) -> None:
        if not 0 < self.alpha < 1:
            raise ValueError("alpha must be in (0, 1)")
        if self.triggers < 1 or self.arrival_bins < 1:
            raise ValueError("triggers and arrival_bins must be >= 1")
        if "seed" in self.workload:
            raise ValueError("the workload must not fix a seed; seeds come from the seed list")


def quantities(profile: Characterization,
               observations: Sequence[WorkloadObservation]) -> list[tests.Quantity]:
    return [
        tests.arrival_total(observations),
        tests.arrival_dispersion(observations, profile.arrival_bins),
        *tests.decision_shares(observations),
        *tests.service(observations, profile.service_probe),
        *(tests.not_derivable(name, (), reason) for name, reason in profile.not_derivable),
    ]


def _finalize(quantity: tests.Quantity, alpha: float) -> tests.Quantity:
    if quantity.verdict is not None:
        return quantity
    verdict = tests.REJECT if quantity.p_value <= alpha else tests.PASS
    return replace(quantity, verdict=verdict, power=tests.min_detectable(quantity, alpha, POWER))


def report(profile: Characterization, observations: Sequence[WorkloadObservation], *,
           generated: Mapping[str, object] | None = None) -> dict[str, object]:
    """The characterization report, as plain data.

    The aggregate ``verdict`` is ``reject`` if any quantity rejects; otherwise
    ``insufficient`` if any statistical quantity lacked the evidence for its test;
    otherwise ``pass``. ``not_derivable`` quantities are listed with their reason
    but do not affect the aggregate: they are out of scope by declaration.
    """
    if not observations:
        raise ValueError("a report needs at least one observation")
    measured = quantities(profile, observations)
    tested = sum(1 for q in measured if q.statistical)
    per_test = profile.alpha / max(tested, 1)
    final = [_finalize(q, per_test) for q in measured]
    data = {
        "schema": SCHEMA,
        "characterization": profile.name,
        "domain": observations[0].domain,
        "config": dict(profile.config),
        "workload": dict(profile.workload),
        "generated_workload": _plain(generated),
        "triggers": profile.triggers,
        "seeds": [o.spec.seed for o in observations],
        "alpha_family": profile.alpha,
        "correction": "bonferroni",
        "statistical_tests": tested,
        "alpha_per_test": per_test,
        "notes": list(profile.notes),
        "quantities": [asdict(q) for q in final],
        "verdict": aggregate(final),
    }
    return _clean(data)


def aggregate(final: Sequence[tests.Quantity]) -> str:
    """``reject`` > ``insufficient`` (statistical quantities only) > ``pass``."""
    verdicts = {q.verdict for q in final}
    if tests.REJECT in verdicts:
        return tests.REJECT
    if any(q.statistical and q.verdict == tests.INSUFFICIENT for q in final):
        return tests.INSUFFICIENT
    return tests.PASS


def _plain(mapping: Mapping[str, object] | None) -> dict[str, object] | None:
    return None if mapping is None else dict(mapping)


def _clean(value):
    """Plain JSON data with floats at a fixed precision, so equal runs render equal bytes."""
    if isinstance(value, float):
        return float(f"{value:.{_DIGITS}g}") if math.isfinite(value) else str(value)
    if isinstance(value, Mapping):
        return {str(k): _clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    return value


def render_json(data: Mapping[str, object]) -> str:
    return json.dumps(data, sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def _cell(value) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:.4g}"
    if isinstance(value, Mapping):
        return ", ".join(f"{k}={_cell(v)}" for k, v in value.items())
    return str(value)


def _observed_cell(observed: Mapping[str, object]) -> str:
    keys = ("total", "n", "shares", "intervals", "mean", "variance", "min", "median", "max", "unfinished")
    return _cell({k: observed[k] for k in keys if k in observed})


def render_markdown(data: Mapping[str, object]) -> str:
    """A short human rendering of ``data``; the JSON stays the artifact of record."""
    lines = [
        f"# Workload characterization: {data['characterization']} ({data['domain']})",
        "",
        (f"Seeds: {len(data['seeds'])} ({_cell(data['seeds'][0])}..{_cell(data['seeds'][-1])}); "
         f"family-wise alpha {data['alpha_family']} (Bonferroni over {data['statistical_tests']} "
         f"tests, {_cell(data['alpha_per_test'])} each). Verdict: **{data['verdict']}**."),
        *(f"\n> {note}" for note in data["notes"]),
        "",
        "| Quantity | Source | Test | Expected | Observed | Statistic | p | Verdict |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for q in data["quantities"]:
        p = "-" if q["p_value"] is None else f"{_cell(q['p_value'])} ({q['p_kind']})"
        verdict = q["verdict"] if q["reason"] is None else f"{q['verdict']}: {q['reason']}"
        lines.append(" | ".join([
            f"| {q['name']}", ", ".join(q["sources"]) or "-", q["test"], _cell(q["expected"]),
            _observed_cell(q["observed"]), _cell(q["statistic"]), p, f"{verdict} |",
        ]))
    return "\n".join(lines) + "\n"
