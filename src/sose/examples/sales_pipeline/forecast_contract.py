"""Pipeline forecast contract of the Sales Pipeline domain, v1 (#757).

Forecast contract v1 (ADR-0016) defines demand forecasts and refuses
``kind: pipeline``. A pipeline forecast is a different quantity: the expected
won amount of the opportunities open at a cutoff, ``F = sum(p(stage) * amount)``
over the open deals whose expected close falls in the target bucket. This
module is its domain-local contract. It reuses ADR-0016 where the semantics are
the same and nothing else:

- the grid, cutoff and horizon (``c = t - h + 1``; ``cutoff_at = start(c)``; issued
  in ``[cutoff_at, period_start]``), the provenance rules, ``data_origin:
  simulated`` and the ``issued`` / ``insufficient_data`` status;
- the durable registry (``store_immutable``, ``pin_policy``): immutable records,
  pinned policies, under their own ``sose.``-prefixed entity types, so a demand
  metric never reads a pipeline record and vice versa;
- the error rules (``sose.forecast.summarize``): records here carry the fields
  those rules read.

Two methods, each with fixed parameters declared before the run:

- ``historical_win_rate`` (``{"min_closed": n}``): ``p(stage)`` is the share won
  among the deals that were in that stage and closed before the cutoff. Fewer
  than ``n`` closed deals for a stage is ``insufficient_data``: no prior is
  imputed. The rates come from deals that closed before the cutoff; the deals
  the forecast is judged on close after it, so calibration and evaluation
  samples are disjoint.
- ``stage_weighted`` (``{"qualification": p, "proposal": p, "negotiation": p}``):
  declared probabilities. They are an assumption, so the result is an
  **assumption-based proxy**, never evidence; it never feeds
  ``sales.forecast_accuracy``. SOSE never derives them from the workload's
  decision weights (that would be circular).

Period assignment: a deal's bucket is the bucket of its ``expected_close_at``;
an overdue deal (expected close before the cutoff bucket) is assigned to the
cutoff bucket. Probabilities are not outcomes: a record never says which deal
will win.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from fractions import Fraction
from types import MappingProxyType

from sose.core.identity import deterministic_id
from sose.forecast.contract import (
    DATA_ORIGIN,
    FORBIDDEN_FIELDS,
    ForecastContractError,
    ForecastStatus,
    check_provenance,
    is_number,
    sha256_hex,
)

from .vocabulary import OPEN_STAGES

CONTRACT = "sales_pipeline.forecast"
CONTRACT_VERSION = "1.0"
CONTRACT_MAJOR = 1
KIND = "pipeline"
TARGET = "sales.won_amount"
STAGE_WEIGHTED = "stage_weighted"
HISTORICAL_WIN_RATE = "historical_win_rate"
# What the probabilities rest on, recorded with every forecast.
PROBABILITY_SOURCE = {STAGE_WEIGHTED: "declared_assumption",
                      HISTORICAL_WIN_RATE: "closed_deals_before_cutoff"}


def _aware(value: str, what: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise ForecastContractError(f"{what} must be an ISO-8601 timestamp") from exc
    if parsed.tzinfo is None:
        raise ForecastContractError(f"{what} must be timezone-aware")
    return parsed


def _probability(value: object) -> bool:
    return is_number(value) and 0 <= value <= 1


def _check_params(method: str, params: Mapping[str, object]) -> None:
    if method == STAGE_WEIGHTED:
        if set(params) != set(OPEN_STAGES) or not all(map(_probability, params.values())):
            raise ForecastContractError(
                f"stage_weighted: params give each of {list(OPEN_STAGES)} a value in [0, 1]")
    elif method == HISTORICAL_WIN_RATE:
        minimum = params.get("min_closed")
        if set(params) != {"min_closed"} or type(minimum) is not int or minimum < 1:
            raise ForecastContractError("historical_win_rate: params are exactly "
                                        "{'min_closed': n} with an integer n >= 1")
    else:
        raise ForecastContractError(f"unknown pipeline forecast method {method!r}")


@dataclass(frozen=True)
class PipelinePolicy:
    """A pre-declared pipeline forecasting rule; its hash pins it."""

    name: str
    target: str
    method: str
    params: Mapping[str, object]
    horizon: int
    origin: str
    period_us: int
    history_source: str
    kind: str = KIND
    contract_version: str = CONTRACT_VERSION

    def __post_init__(self) -> None:
        object.__setattr__(self, "params", MappingProxyType(dict(self.params)))
        if (self.kind, self.contract_version) != (KIND, CONTRACT_VERSION):
            raise ForecastContractError("a pipeline policy is kind pipeline, contract 1.0")
        if self.target != TARGET:
            raise ForecastContractError(f"the pipeline forecast target is {TARGET}")
        _check_params(self.method, self.params)
        for what in ("horizon", "period_us"):
            value = getattr(self, what)
            if not isinstance(value, int) or isinstance(value, bool) or value < 1:
                raise ForecastContractError(f"{what} must be an integer >= 1")
        _aware(self.origin, "origin")
        if not self.name.strip() or not self.history_source.strip():
            raise ForecastContractError("name and history_source are required")

    def to_dict(self) -> dict[str, object]:
        return {"name": self.name, "target": self.target, "kind": self.kind,
                "method": self.method, "params": dict(self.params), "horizon": self.horizon,
                "origin": self.origin, "period_us": self.period_us,
                "history_source": self.history_source, "contract_version": self.contract_version}

    @property
    def sha256(self) -> str:
        return sha256_hex(self.to_dict())

    def period_start(self, index: int) -> datetime:
        return _aware(self.origin, "origin") + timedelta(microseconds=index * self.period_us)

    def cutoff_index(self, target_index: int) -> int:
        return target_index - self.horizon + 1

    def assigned_bucket(self, expected_close_at: datetime, cutoff: int) -> int:
        """The bucket a deal is forecast to close in: its expected close, or the cutoff bucket."""
        offset = (expected_close_at - _aware(self.origin, "origin")) // timedelta(microseconds=1)
        return max(offset // self.period_us, cutoff)


def policy_id(owner_id: str, name: str) -> str:
    return deterministic_id("sales_pipeline.forecast.policy", owner_id, name, CONTRACT_MAJOR)


def forecast_id(owner_id: str, name: str, target_index: int) -> str:
    return deterministic_id(CONTRACT, owner_id, name, CONTRACT_MAJOR, target_index)


@dataclass(frozen=True)
class SnapshotItem:
    """One open deal as known strictly before the cutoff."""

    deal_id: str
    stage: str
    amount_minor: int
    expected_close_at: str

    def to_list(self) -> list[object]:
        return [self.deal_id, self.stage, self.amount_minor, self.expected_close_at]


@dataclass(frozen=True)
class StageRate:
    """Deals that were in ``stage`` and closed before the cutoff, and how many were won."""

    stage: str
    won: int
    closed: int

    def to_list(self) -> list[object]:
        return [self.stage, self.won, self.closed]


@dataclass(frozen=True)
class MethodOutcome:
    probabilities: Mapping[str, float]
    value: float | None
    reason: str | None


def probabilities(policy: PipelinePolicy, rates: tuple[StageRate, ...]) -> MethodOutcome:
    """``p(stage)`` for every open stage, or the reason there is none."""
    if policy.method == STAGE_WEIGHTED:
        return MethodOutcome({s: float(policy.params[s]) for s in OPEN_STAGES}, None, None)
    by_stage = {rate.stage: rate for rate in rates}
    minimum = policy.params["min_closed"]
    short = [s for s in OPEN_STAGES if by_stage[s].closed < minimum]
    if short:
        return MethodOutcome({}, None, f"stages with fewer than {minimum} deals closed before "
                                       f"the cutoff: {short}")
    return MethodOutcome({s: float(Fraction(by_stage[s].won, by_stage[s].closed))
                          for s in OPEN_STAGES}, None, None)


def evaluate_method(policy: PipelinePolicy, snapshot: tuple[SnapshotItem, ...],
                    rates: tuple[StageRate, ...]) -> MethodOutcome:
    """The forecast value: ``fsum(p(stage) * amount)`` over the snapshot, in deal-id order."""
    outcome = probabilities(policy, rates)
    if outcome.reason is not None:
        return outcome
    value = math.fsum(outcome.probabilities[item.stage] * item.amount_minor for item in snapshot)
    return MethodOutcome(outcome.probabilities, value, None)


@dataclass(frozen=True)
class PipelineRecord:
    """One durable pipeline forecast; ``snapshot`` and ``stage_rates`` are its inputs."""

    forecast_id: str
    owner_id: str
    policy: PipelinePolicy
    policy_sha256: str
    target_index: int
    cutoff_at: str
    period_start: str
    period_end: str
    issued_at: str
    snapshot: tuple[SnapshotItem, ...]
    stage_rates: tuple[StageRate, ...]
    status: ForecastStatus
    value: float | None
    reason: str | None
    probability_source: str
    provenance: Mapping[str, object] = field(default_factory=dict)
    contract: str = CONTRACT
    contract_version: str = CONTRACT_VERSION
    data_origin: str = DATA_ORIGIN

    def __post_init__(self) -> None:
        object.__setattr__(self, "status", ForecastStatus(self.status))
        object.__setattr__(self, "provenance", MappingProxyType(dict(self.provenance)))
        self._check_envelope()
        self._check_time()
        self._check_snapshot()
        self._check_outcome()
        check_provenance(self.provenance)

    def _check_envelope(self) -> None:
        if (self.contract, self.contract_version, self.data_origin) != (
                CONTRACT, CONTRACT_VERSION, DATA_ORIGIN):
            raise ForecastContractError("unsupported contract, version or data origin")
        if not self.owner_id.strip():
            raise ForecastContractError("owner_id is required")
        if self.policy_sha256 != self.policy.sha256:
            raise ForecastContractError("policy_sha256 does not recompute")
        if self.forecast_id != forecast_id(self.owner_id, self.policy.name, self.target_index):
            raise ForecastContractError("forecast_id does not recompute")
        if self.probability_source != PROBABILITY_SOURCE[self.policy.method]:
            raise ForecastContractError("probability_source does not match the method")

    def _check_time(self) -> None:
        policy, target = self.policy, self.target_index
        cutoff = policy.cutoff_index(target)
        if cutoff < 0:
            raise ForecastContractError("target_index is before the first forecastable bucket")
        expected = (policy.period_start(cutoff), policy.period_start(target),
                    policy.period_start(target + 1))
        actual = (_aware(self.cutoff_at, "cutoff_at"), _aware(self.period_start, "period_start"),
                  _aware(self.period_end, "period_end"))
        if actual != expected:
            raise ForecastContractError("cutoff_at/period_start/period_end do not recompute")
        if not expected[0] <= _aware(self.issued_at, "issued_at") <= expected[1]:
            raise ForecastContractError(
                "issued_at must be at or after the cutoff and no later than the period start")

    def _check_snapshot(self) -> None:
        ids = [item.deal_id for item in self.snapshot]
        if ids != sorted(set(ids)):
            raise ForecastContractError("snapshot deals are unique and ordered by id")
        cutoff = self.policy.cutoff_index(self.target_index)
        for item in self.snapshot:
            self._check_item(item, cutoff)
        stages = [rate.stage for rate in self.stage_rates]
        expected = list(OPEN_STAGES) if self.policy.method == HISTORICAL_WIN_RATE else []
        if stages != expected or any(not 0 <= r.won <= r.closed for r in self.stage_rates):
            raise ForecastContractError("stage_rates are one (won <= closed) per open stage, "
                                        "for historical_win_rate only")

    def _check_item(self, item: SnapshotItem, cutoff: int) -> None:
        if item.stage not in OPEN_STAGES:
            raise ForecastContractError(f"deal {item.deal_id} is not in an open stage")
        if type(item.amount_minor) is not int or item.amount_minor < 1:
            raise ForecastContractError(f"deal {item.deal_id} has no positive amount")
        close = _aware(item.expected_close_at, "expected_close_at")
        if self.policy.assigned_bucket(close, cutoff) != self.target_index:
            raise ForecastContractError(
                f"deal {item.deal_id} is expected to close outside the target bucket")

    def _check_outcome(self) -> None:
        outcome = evaluate_method(self.policy, self.snapshot, self.stage_rates)
        status = (ForecastStatus.ISSUED if outcome.reason is None
                  else ForecastStatus.INSUFFICIENT_DATA)
        if (self.status, self.value, self.reason) != (status, outcome.value, outcome.reason):
            raise ForecastContractError("status, value and reason do not recompute from the "
                                        "snapshot and the policy")

    def to_dict(self) -> dict[str, object]:
        return {
            "contract": self.contract, "contract_version": self.contract_version,
            "forecast_id": self.forecast_id, "owner_id": self.owner_id,
            "policy": self.policy.to_dict(), "policy_sha256": self.policy_sha256,
            "target_index": self.target_index, "cutoff_at": self.cutoff_at,
            "period_start": self.period_start, "period_end": self.period_end,
            "issued_at": self.issued_at, "snapshot": [i.to_list() for i in self.snapshot],
            "stage_rates": [r.to_list() for r in self.stage_rates], "status": str(self.status),
            "value": self.value, "reason": self.reason,
            "probability_source": self.probability_source,
            "provenance": dict(self.provenance), "data_origin": self.data_origin,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> PipelineRecord:
        """Validate a serialized record (for example a persisted one) and return it."""
        if not FORBIDDEN_FIELDS.isdisjoint(data):
            raise ForecastContractError("a forecast record carries no wall-clock field")
        try:
            values = dict(data)
            values["policy"] = PipelinePolicy(**dict(values["policy"]))
            values["snapshot"] = tuple(SnapshotItem(*item) for item in values["snapshot"])
            values["stage_rates"] = tuple(StageRate(*rate) for rate in values["stage_rates"])
            return cls(**values)
        except (KeyError, TypeError) as exc:
            raise ForecastContractError(f"malformed pipeline forecast record: {exc}") from exc


def build_record(policy: PipelinePolicy, *, owner_id: str, target_index: int,
                 snapshot: tuple[SnapshotItem, ...], rates: tuple[StageRate, ...],
                 issued_at: datetime, provenance: Mapping[str, object]) -> PipelineRecord:
    """Compute one pipeline forecast from a snapshot taken strictly before its cutoff."""
    cutoff_at = policy.period_start(policy.cutoff_index(target_index))
    used = rates if policy.method == HISTORICAL_WIN_RATE else ()
    outcome = evaluate_method(policy, snapshot, used)
    return PipelineRecord(
        forecast_id=forecast_id(owner_id, policy.name, target_index), owner_id=owner_id,
        policy=policy, policy_sha256=policy.sha256, target_index=target_index,
        cutoff_at=cutoff_at.isoformat(),
        period_start=policy.period_start(target_index).isoformat(),
        period_end=policy.period_start(target_index + 1).isoformat(),
        issued_at=issued_at.isoformat(), snapshot=snapshot, stage_rates=used,
        status=ForecastStatus.ISSUED if outcome.reason is None
        else ForecastStatus.INSUFFICIENT_DATA,
        value=outcome.value, reason=outcome.reason,
        probability_source=PROBABILITY_SOURCE[policy.method], provenance=provenance,
    )
