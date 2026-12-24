"""Pipeline forecast of the won amount in Sales Pipeline workload mode (#757).

Issue (online, inside the job). At each reconcile the clock is at the end of the
tick just committed, ``T``. When ``T`` is the start of bucket ``k``, every
declared policy issues the forecast of bucket ``t = k + h - 1`` (cutoff
``c = k``, ``issued_at = T``) and the declared baseline issues its contract v1
forecast of the same bucket, in one owner transaction. Both read the deals as
known **strictly before** ``cutoff_at``: ``known_before`` drops every
transition at or after it, so a deal won at ``T`` is still open in the
snapshot and its win counts in bucket ``k``'s actual, not in the forecast.

The pipeline forecast uses ``history.open_pipeline`` over the deals' opportunity
facts, so the stage, amount and expected close of each deal are those of the
snapshot instant. The baseline forecasts the won-amount series from buckets that
ended before the cutoff (``sose.forecast.issue``, unchanged).

Evaluation (after the fact). The actual of bucket ``t`` is the won amount of the
deals whose ``win`` transition falls in it, read once the bucket has ended. Deals
are drawn by the seeded workload, so the actuals are generated independently of
any forecast. Errors use the contract's rules unchanged; each policy is compared
with the baseline by mean absolute error over the buckets where both are
eligible, and a policy that loses is reported as ``worse``, never hidden.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from sose.core.entity_reads import entity_reads_of
from sose.forecast import (
    Actual,
    ErrorSummary,
    ForecastPolicy,
    ForecastRecord,
    issue,
    pairs,
    records,
    register_forecast_types,
    summarize,
)
from sose.forecast.registry import pin_policy, store_immutable
from sose.workload.driver import CURSOR_TYPE, case_id, cursor_id
from sose.workload.forecast import grid_index, provenance
from sose.workload.support import WorkloadRun

from . import vocabulary as v
from .config import SalesPipelineConfig
from .forecast_contract import (
    HISTORICAL_WIN_RATE,
    PipelinePolicy,
    PipelineRecord,
    SnapshotItem,
    StageRate,
    build_record,
    policy_id,
)
from .history import (
    OpportunityFacts,
    PipelineFacts,
    Transition,
    open_pipeline,
    read_transitions,
)
from .workload_chart import CASE_TYPE

RECORD_TYPE = "sose.sales_pipeline_forecast"
POLICY_TYPE = "sose.sales_pipeline_forecast_policy"


@dataclass(frozen=True, slots=True)
class DealLog:
    """One workload deal as stored: its fixed amount and its full transition log."""

    id: str
    amount_minor: int
    rep: str
    expected_close_at: str | None
    transitions: tuple[Transition, ...]


def read_deals(persistence, *, owner_id: str, run: WorkloadRun) -> tuple[DealLog, ...]:
    """Every created deal of one job, in arrival order, with its transitions in log order."""
    persistence = entity_reads_of(persistence)
    cursor = persistence.entity(CURSOR_TYPE, cursor_id(owner_id))
    created = 0 if cursor is None else cursor.attributes["next_index"]
    cases = [persistence.entity(CASE_TYPE, case_id(owner_id, run.domain, run.spec, run.support,
                                                   index)) for index in range(created)]
    cases = [case for case in cases if case is not None]
    log = read_transitions(persistence, {case.id for case in cases})
    return tuple(DealLog(case.id, case.attributes["amount_minor"], case.attributes.get("rep", ""),
                         case.attributes.get("expected_close_at"), tuple(log[case.id]))
                 for case in cases)


def known_before(deals: Sequence[DealLog], cutoff_at: datetime, currency: str
                 ) -> tuple[OpportunityFacts, ...]:
    """The deals' opportunities as known strictly before ``cutoff_at``.

    This is the forecast's only view of the store: a transition at or after the
    cutoff is dropped, and a deal converted at or after it has no opportunity yet.
    """
    known = []
    for deal in deals:
        seen = [t for t in deal.transitions if t.at < cutoff_at]
        converted = [i for i, t in enumerate(seen) if t.trigger == "convert"]
        if not converted:
            continue
        opened = seen[converted[0]].at
        close = datetime.fromisoformat(deal.expected_close_at)
        known.append(OpportunityFacts(
            id=deal.id, kind=v.NEW_BUSINESS, rep_id=deal.rep, lead_id=None, currency=currency,
            created_at=opened, transitions=tuple(seen[converted[0] + 1:]),
            revisions=((opened, deal.amount_minor, close),)))
    return tuple(known)


def snapshot(policy: PipelinePolicy, opportunities: tuple[OpportunityFacts, ...],
             target_index: int) -> tuple[SnapshotItem, ...]:
    """Open deals at the cutoff whose assigned close bucket is ``target_index``."""
    cutoff = policy.cutoff_index(target_index)
    facts = PipelineFacts("", (), (), opportunities, (), ())
    items = [SnapshotItem(item.id, item.stage, item.amount_minor,
                          item.expected_close_at.isoformat())
             for item in open_pipeline(facts, policy.period_start(cutoff))
             if policy.assigned_bucket(item.expected_close_at, cutoff) == target_index]
    return tuple(sorted(items, key=lambda item: item.deal_id))


def stage_rates(opportunities: tuple[OpportunityFacts, ...]) -> tuple[StageRate, ...]:
    """Per open stage: closed deals that were in it, and how many of them were won."""
    won = dict.fromkeys(v.OPEN_STAGES, 0)
    closed = dict.fromkeys(v.OPEN_STAGES, 0)
    for opportunity in opportunities:
        if opportunity.close is None:
            continue
        visited = {v.OPEN_STAGES[0]} | {t.to_state for t in opportunity.transitions}
        for stage in v.OPEN_STAGES:
            if stage in visited:
                closed[stage] += 1
                won[stage] += opportunity.close.to_state == v.WON
    return tuple(StageRate(stage, won[stage], closed[stage]) for stage in v.OPEN_STAGES)


def won_series(opportunities: tuple[OpportunityFacts, ...], *, origin: datetime,
               period: timedelta, end_index: int) -> dict[int, float]:
    """Won amount per bucket ``0 .. end_index - 1``, from wins before the end of the last one."""
    series = dict.fromkeys(range(end_index), 0.0)
    limit = origin + end_index * period
    for opportunity in opportunities:
        close = opportunity.close
        if close is not None and close.to_state == v.WON and close.at < limit:
            series[(close.at - origin) // period] += float(opportunity.revisions[0][1])
    return series


def declared(config: SalesPipelineConfig) -> tuple[tuple[PipelinePolicy, ...], ForecastPolicy]:
    block, origin = config.forecast, config.start_at.isoformat()
    return (tuple(block.pipeline_policy(spec, origin) for spec in block.policies),
            block.baseline_policy(origin))


def register_types(registry) -> None:
    register_forecast_types(registry)
    register_forecast_types(registry, RECORD_TYPE, POLICY_TYPE)


def issue_pipeline(uow, record: PipelineRecord, *, at: datetime) -> None:
    policy = record.policy
    pin_policy(uow, POLICY_TYPE, policy_id(record.owner_id, policy.name),
               owner_id=record.owner_id, name=policy.name, policy=policy.to_dict(),
               sha256=policy.sha256, at=at)
    store_immutable(uow, RECORD_TYPE, record.forecast_id, record.to_dict(), at=at)


def issue_due(persistence, engine, *, run: WorkloadRun, config: SalesPipelineConfig
              ) -> tuple[PipelineRecord | ForecastRecord, ...]:
    """Issue every forecast whose cutoff is the current logical time."""
    block = config.forecast
    if block is None:
        return ()
    clock = engine.context.clock
    k = grid_index(clock.now, step=clock.step, origin=config.start_at, period=block.period)
    target = None if k is None else k + block.horizon - 1
    if target is None or target >= block.buckets:
        return ()
    register_types(engine.registry)
    cutoff_at = config.start_at + k * block.period
    deals = read_deals(persistence, owner_id=engine.owner_id, run=run)
    known = known_before(deals, cutoff_at, config.currency)
    policies, baseline = declared(config)
    stamp = provenance(run, config)
    issued: list[PipelineRecord | ForecastRecord] = [
        build_record(policy, owner_id=engine.owner_id, target_index=target,
                     snapshot=snapshot(policy, known, target), rates=stage_rates(known),
                     issued_at=clock.now, provenance=stamp) for policy in policies]
    history = won_series(known, origin=config.start_at, period=block.period, end_index=k)
    with persistence.transaction(owner_id=engine.owner_id) as uow:
        for record in issued:
            issue_pipeline(uow, record, at=clock.now)
        issued.append(issue(uow, baseline, owner_id=engine.owner_id, target_index=target,
                            history=history, issued_at=clock.now, provenance=stamp))
    return tuple(issued)


def pipeline_records(reader, *, owner_id: str) -> tuple[PipelineRecord, ...]:
    """Every pipeline record of one owner, validated on read, by policy then bucket."""
    found = [PipelineRecord.from_dict(entity.attributes) for entity in reader.entities()
             if entity.entity_type == RECORD_TYPE and entity.attributes["owner_id"] == owner_id]
    return tuple(sorted(found, key=lambda record: (record.policy.name, record.target_index)))


@dataclass(frozen=True, slots=True)
class PolicyResult:
    """Errors of one pinned policy over the buckets observed by ``as_of``."""

    name: str
    method: str
    # ``inferable`` (rates from closed deals) or ``assumption_proxy`` (declared probabilities).
    evidence: str
    summary: ErrorSummary
    records: tuple[PipelineRecord | ForecastRecord, ...]
    # Observed buckets that should have a forecast but have no durable record.
    missing: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class BaselineComparison:
    """A policy against the baseline, by MAE over the buckets where both are eligible."""

    policy: str
    baseline: str
    buckets: tuple[int, ...]
    policy_mae: float | None
    baseline_mae: float | None
    verdict: str


@dataclass(frozen=True, slots=True)
class SalesForecastEvaluation:
    policies: tuple[PolicyResult, ...]
    baseline: PolicyResult
    comparisons: tuple[BaselineComparison, ...]
    actuals: Mapping[int, Actual]
    metric_policy: str

    def result(self, name: str) -> PolicyResult:
        return next(item for item in (*self.policies, self.baseline) if item.name == name)

    def accuracy_in(self, start: datetime, end: datetime) -> ErrorSummary:
        """Errors of ``metric_policy`` over the buckets inside ``[start, end)``."""
        inside = [r for r in self.result(self.metric_policy).records
                  if start <= datetime.fromisoformat(r.period_start)
                  and datetime.fromisoformat(r.period_end) <= end]
        return summarize(inside, self.actuals)


def _result(name: str, method: str, evidence: str, own, actuals, *, horizon: int,
            observed: int) -> PolicyResult:
    issued = {record.target_index for record in own}
    missing = tuple(t for t in range(horizon, observed) if t not in issued)
    return PolicyResult(name, method, evidence, summarize(own, actuals), tuple(own), missing)


def compare(policy: PolicyResult, baseline: PolicyResult, actuals: Mapping[int, Actual]
            ) -> BaselineComparison:
    """Pre-declared rule: lower MAE on the common eligible buckets is better."""
    ours = {r.target_index for r, _ in pairs(policy.records, actuals)[0]}
    theirs = {r.target_index for r, _ in pairs(baseline.records, actuals)[0]}
    common = tuple(sorted(ours & theirs))
    if not common:
        return BaselineComparison(policy.name, baseline.name, (), None, None, "not_comparable")
    maes = [summarize([r for r in item.records if r.target_index in common],
                      actuals).metrics["mae"] for item in (policy, baseline)]
    verdict = "better" if maes[0] < maes[1] else "worse" if maes[0] > maes[1] else "tie"
    return BaselineComparison(policy.name, baseline.name, common, maes[0], maes[1], verdict)


def evaluate(persistence, *, owner_id: str, run: WorkloadRun, config: SalesPipelineConfig,
             as_of: datetime) -> SalesForecastEvaluation:
    """Contract errors of every declared policy and of the baseline, and their comparison."""
    block = config.forecast
    observed = min(block.buckets, max(0, (as_of - config.start_at) // block.period))
    end = config.start_at + observed * block.period
    known = known_before(read_deals(persistence, owner_id=owner_id, run=run), end,
                         config.currency)
    series = won_series(known, origin=config.start_at, period=block.period, end_index=observed)
    actuals = {t: Actual(t, value, (config.start_at + (t + 1) * block.period).isoformat())
               for t, value in series.items()}
    stored = pipeline_records(persistence, owner_id=owner_id)
    policies, baseline = declared(config)
    results = tuple(
        _result(policy.name, policy.method,
                "inferable" if policy.method == HISTORICAL_WIN_RATE else "assumption_proxy",
                [r for r in stored if r.policy.name == policy.name], actuals,
                horizon=block.horizon, observed=observed)
        for policy in policies)
    base = _result(baseline.name, str(baseline.method), "baseline",
                   [r for r in records(persistence, owner_id=owner_id)
                    if r.policy.name == baseline.name], actuals,
                   horizon=block.horizon, observed=observed)
    return SalesForecastEvaluation(results, base, tuple(compare(r, base, actuals) for r in results),
                                   actuals, block.metric_policy)
