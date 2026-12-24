"""Demand forecasts over a workload's own arrivals (#755, ADR-0016).

A workload's ``forecast`` block declares forecast policies before the run. The
demand series of a target is built only from workload cases: a bucket's value
is the sum of the target's per-case demand over the cases whose authoritative
``arrived_at`` falls in the bucket.

Issue (online, inside the job). At each reconcile the clock is at the end of
the tick just committed, ``T``. When ``T`` is the start of bucket ``k``, every
policy issues the forecast of bucket ``t = k + h - 1`` (cutoff ``c = k``) with
``issued_at = T``, from buckets ``0 .. k - 1`` only, and stores it with
``sose.forecast.issue`` in one owner transaction. A bucket boundary that falls
strictly inside a tick is refused: the forecast could not be issued at its
cutoff. Re-running the reconcile of the same tick re-issues identical records,
which the registry treats as a no-op.

Observation and evaluation (after the fact). A bucket's actual is the same
series value, observed at the bucket's end; ``evaluate`` reads the durable
records and the cases and applies the contract's error rules unchanged.
"""

from __future__ import annotations

import hashlib
from bisect import bisect_left
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from sose.core.entity_reads import entity_reads_of
from sose.forecast import (
    Actual,
    ErrorSummary,
    ForecastLeakageError,
    ForecastPolicy,
    ForecastRecord,
    PoissonDemand,
    accuracy_claim,
    bias_claim,
    issue,
    records,
    summarize,
)
from sose.forecast.contract import sha256_hex
from sose.forecast.methods import window
from sose.organizational.domain_reference_ground_truth import GroundTruthClaim
from sose.workload.driver import CURSOR_TYPE, case_id, cursor_id
from sose.workload.forecast_baseline import BaselineComparison, compare
from sose.workload.forecast_target import ForecastTarget
from sose.workload.spec import PoissonArrivals, WorkloadSpec
from sose.workload.support import WorkloadRun

_US = timedelta(microseconds=1)


@dataclass(frozen=True, slots=True)
class DeclaredPolicy:
    policy: ForecastPolicy
    target: ForecastTarget


def declared_policies(run: WorkloadRun, config) -> tuple[DeclaredPolicy, ...]:
    """The pinned contract policies of the run's forecast block, in declaration order."""
    block = run.spec.forecast
    if block is None:
        return ()
    origin = config.start_at.isoformat()
    declared = []
    for spec in block.policies:
        target = run.support.forecast_targets[spec.target]
        declared.append(DeclaredPolicy(
            spec.policy(origin=origin, period=block.period, history_source=target.history_source),
            target))
    return tuple(declared)


def bucket_count(spec: WorkloadSpec) -> int:
    """Full buckets inside ``horizon.until``: the series' length."""
    return spec.horizon.until // spec.forecast.period


def demand_series(persistence, *, owner_id: str, run: WorkloadRun, config, target: ForecastTarget,
                  end_index: int, start_index: int = 0) -> dict[int, float]:
    """Values of buckets ``start_index .. end_index - 1``; nothing at or after their end is read.

    Cases are stored in arrival order: the first one in the range is found by
    bisection, and the scan stops at the first one that arrives at or after the
    end of bucket ``end_index - 1``.
    """
    period = run.spec.forecast.period
    origin = config.start_at
    limit = origin + end_index * period
    series = dict.fromkeys(range(start_index, end_index), 0.0)
    persistence = entity_reads_of(persistence)  # entity_reads or a core fallback (#978)
    cursor = persistence.entity(CURSOR_TYPE, cursor_id(owner_id))
    created = 0 if cursor is None else cursor.attributes["next_index"]

    def case(index: int):
        return persistence.entity(run.support.case_entity_type.name,
                                  case_id(owner_id, run.domain, run.spec, run.support, index))

    def arrival(index: int) -> datetime:
        return datetime.fromisoformat(case(index).attributes["arrived_at"])

    first = bisect_left(range(created), origin + start_index * period, key=arrival)
    for index in range(first, created):
        case_entity = case(index)
        arrived_at = datetime.fromisoformat(case_entity.attributes["arrived_at"])
        if arrived_at >= limit:
            break
        if case_entity.state == "pending":
            raise ForecastLeakageError(
                f"workload case {index} is counted before its arrival was dispatched")
        series[(arrived_at - origin) // period] += float(target.demand(case_entity, config))
    return series


def grid_index(now: datetime, *, step: timedelta, origin: datetime, period: timedelta) -> int | None:
    """Bucket ``k`` when ``now`` is its start; ``None`` when ``now`` is off the grid.

    Raises when a bucket starts strictly inside the tick ``(now - step, now)``.
    """
    offset, period_us = (now - origin) // _US, period // _US
    first = (offset - step // _US) // period_us + 1
    if first * period_us < offset:
        raise ValueError(
            f"forecast bucket {first} starts inside a tick; the forecast period must be a "
            "multiple of tick_step")
    return offset // period_us if offset % period_us == 0 else None


def provenance(run: WorkloadRun, config) -> dict[str, object]:
    return {"config_sha256": sha256_hex(config.model_dump(mode="json")),
            "workload_sha256": hashlib.sha256(run.spec.canonical_json().encode("utf-8")).hexdigest(),
            "seed": run.spec.seed}


def issue_due(persistence, engine, *, run: WorkloadRun, config) -> tuple[ForecastRecord, ...]:
    """Issue every forecast whose cutoff is the current logical time."""
    if run.spec.forecast is None:
        return ()
    clock = engine.context.clock
    k = grid_index(clock.now, step=clock.step, origin=config.start_at,
                   period=run.spec.forecast.period)
    if k is None:
        return ()
    due = [(d, k + d.policy.horizon - 1) for d in declared_policies(run, config)]
    due = [(d, target) for d, target in due if target < bucket_count(run.spec)]
    # Only the window before the cutoff can inform a forecast; the whole series is not reread.
    earliest = {}
    for d, _ in due:
        earliest[d.target.name] = min(earliest.get(d.target.name, k), max(0, k - window(d.policy)))
    histories = {d.target.name: demand_series(persistence, owner_id=engine.owner_id, run=run,
                                              config=config, target=d.target, end_index=k,
                                              start_index=earliest[d.target.name])
                 for d, _ in due}
    stamp = provenance(run, config)
    with persistence.transaction(owner_id=engine.owner_id) as uow:
        return tuple(issue(uow, d.policy, owner_id=engine.owner_id, target_index=target,
                           history=histories[d.target.name], issued_at=clock.now,
                           provenance=stamp)
                     for d, target in due)


@dataclass(frozen=True, slots=True)
class PolicyEvaluation:
    """Errors of one pinned policy over the buckets observed by ``as_of``."""

    policy: ForecastPolicy
    unit: str
    summary: ErrorSummary
    bias: GroundTruthClaim
    accuracy: GroundTruthClaim
    # Observed buckets that should have a forecast but have no durable record.
    missing: tuple[int, ...]
    min_pairs: int
    # Opt-in (#756): paired comparison with the policy's declared baseline.
    versus_baseline: BaselineComparison | None = None

    @property
    def volume_sufficient(self) -> bool:
        return self.summary.n >= self.min_pairs


def demand_model(run: WorkloadRun, declared: DeclaredPolicy) -> PoissonDemand | None:
    """The Poisson count model, declared only for unit counts of Poisson arrivals."""
    arrival = run.spec.arrival
    if not declared.target.poisson_counts or not isinstance(arrival, PoissonArrivals):
        return None
    return PoissonDemand(rate_per_period=arrival.rate * (run.spec.forecast.period / arrival.per),
                         source=f"workload arrival rate {arrival.rate} per {arrival.per}")


def observed_buckets(run: WorkloadRun, config, as_of: datetime) -> int:
    """Buckets that ended by ``as_of``, inside the series."""
    ended = max(0, (as_of - config.start_at) // run.spec.forecast.period)
    return min(ended, bucket_count(run.spec))


def evaluate(persistence, *, owner_id: str, run: WorkloadRun, config,
             as_of: datetime) -> tuple[PolicyEvaluation, ...]:
    """Contract error summaries and claims for every declared policy."""
    observed = observed_buckets(run, config, as_of)
    stored = records(persistence, owner_id=owner_id)
    evaluations, populations = [], {}
    for declared in declared_policies(run, config):
        series = demand_series(persistence, owner_id=owner_id, run=run, config=config,
                               target=declared.target, end_index=observed)
        actuals = {t: Actual(t, value, declared.policy.period_start(t + 1).isoformat())
                   for t, value in series.items()}
        own = [r for r in stored if r.policy.name == declared.policy.name]
        populations[declared.policy.name] = (declared.policy, own, actuals)
        issued = {r.target_index for r in own}
        missing = tuple(t for t in range(declared.policy.horizon, observed) if t not in issued)
        min_pairs = run.spec.forecast.min_pairs
        evaluations.append(PolicyEvaluation(
            policy=declared.policy, unit=declared.target.unit, summary=summarize(own, actuals),
            bias=bias_claim(own, actuals, demand_model(run, declared), min_pairs=min_pairs),
            accuracy=accuracy_claim(own), missing=missing, min_pairs=min_pairs))
    baselines = {spec.name: spec.baseline for spec in run.spec.forecast.policies}
    return tuple(_with_baseline(e, baselines[e.policy.name], populations) for e in evaluations)


def _with_baseline(evaluation: PolicyEvaluation, baseline: str | None,
                   populations) -> PolicyEvaluation:
    if baseline is None:
        return evaluation
    _, own, actuals = populations[evaluation.policy.name]
    base_policy, base_records, _ = populations[baseline]
    comparison = compare(own, base_records, actuals, baseline=baseline,
                         baseline_sha256=base_policy.sha256)
    return replace(evaluation, versus_baseline=comparison)
