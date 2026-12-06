"""Forecast contract v1: policy, record and identities (ADR-0016).

A *policy* is declared before the run: target, kind, method, parameters,
horizon, period grid and history source. A *record* is one forecast that the
policy issued at a logical time, from the history observed up to its cutoff.
Both validate on construction, so a record that breaks the contract cannot be
built. Nothing here reads persistence; ``registry`` stores records durably.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from types import MappingProxyType

from sose.core.identity import deterministic_id

CONTRACT = "sose.forecast"
CONTRACT_VERSION = "1.0"
CONTRACT_MAJOR = 1
DATA_ORIGIN = "simulated"
# Wall-clock fields would make equal runs differ (same rule as the export manifest).
FORBIDDEN_FIELDS = frozenset({"exported_at", "generated_at", "created_on", "wall_time", "now"})
_NAME = re.compile(r"[a-z0-9][a-z0-9_.:-]*")


class ForecastContractError(ValueError):
    """A policy or record breaks the forecast contract."""


class ForecastLeakageError(ForecastContractError):
    """Information from at or after the cutoff reached a forecast."""


class ForecastKind(StrEnum):
    """What is forecast. Only DEMAND is a time-series forecast in v1.

    PIPELINE (expected value of open opportunities, #757) is a different
    quantity: it is reserved so that it can never be stored as a demand forecast.
    """

    DEMAND = "demand"
    PIPELINE = "pipeline"


class ForecastMethod(StrEnum):
    NAIVE = "naive"
    MOVING_AVERAGE = "moving_average"
    EXPONENTIAL_SMOOTHING = "exponential_smoothing"


class ForecastStatus(StrEnum):
    ISSUED = "issued"
    INSUFFICIENT_DATA = "insufficient_data"


def canonical_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False)


def sha256_hex(value: object) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def is_sha256(value: object) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def is_number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


def _aware(value: str, what: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise ForecastContractError(f"{what} must be an ISO-8601 timestamp") from exc
    if parsed.tzinfo is None:
        raise ForecastContractError(f"{what} must be timezone-aware")
    return parsed


def _positive_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def _check_params(method: ForecastMethod, params: Mapping[str, object]) -> None:
    expected = {
        ForecastMethod.NAIVE: set(),
        ForecastMethod.MOVING_AVERAGE: {"window"},
        ForecastMethod.EXPONENTIAL_SMOOTHING: {"alpha", "window"},
    }[method]
    if set(params) != expected:
        raise ForecastContractError(f"{method}: params must be exactly {sorted(expected)}")
    if not _positive_int(params.get("window", 1)):
        raise ForecastContractError(f"{method}: window must be an integer >= 1")
    if method is ForecastMethod.EXPONENTIAL_SMOOTHING:
        alpha = params["alpha"]
        if not is_number(alpha) or not 0 < alpha <= 1:
            raise ForecastContractError("exponential_smoothing: alpha must be in (0, 1]")


@dataclass(frozen=True)
class ForecastPolicy:
    """A pre-declared forecasting rule. Its hash pins it: it is never retuned."""

    name: str
    target: str
    kind: ForecastKind
    method: ForecastMethod
    params: Mapping[str, object]
    horizon: int
    origin: str
    period_us: int
    history_source: str
    contract_version: str = CONTRACT_VERSION

    def __post_init__(self) -> None:
        object.__setattr__(self, "kind", ForecastKind(self.kind))
        object.__setattr__(self, "method", ForecastMethod(self.method))
        object.__setattr__(self, "params", MappingProxyType(dict(self.params)))
        if self.contract_version != CONTRACT_VERSION:
            raise ForecastContractError(f"unsupported contract_version {self.contract_version!r}")
        for what in ("name", "target"):
            if not _NAME.fullmatch(getattr(self, what)):
                raise ForecastContractError(f"{what} must match {_NAME.pattern}")
        if self.kind is not ForecastKind.DEMAND:
            raise ForecastContractError(
                "pipeline forecasts are expected values of open opportunities, not a time "
                "series; contract v1 defines demand forecasts only (#757)")
        _check_params(self.method, self.params)
        if not _positive_int(self.horizon):
            raise ForecastContractError("horizon must be an integer >= 1 (periods ahead)")
        if not _positive_int(self.period_us):
            raise ForecastContractError("period_us must be an integer >= 1")
        _aware(self.origin, "origin")
        if not self.history_source.strip():
            raise ForecastContractError("history_source is required")

    def to_dict(self) -> dict[str, object]:
        return {"name": self.name, "target": self.target, "kind": str(self.kind),
                "method": str(self.method), "params": dict(self.params),
                "horizon": self.horizon, "origin": self.origin, "period_us": self.period_us,
                "history_source": self.history_source, "contract_version": self.contract_version}

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> ForecastPolicy:
        try:
            return cls(**dict(data))
        except TypeError as exc:
            raise ForecastContractError(f"malformed policy: {exc}") from exc

    @property
    def sha256(self) -> str:
        return sha256_hex(self.to_dict())

    def period_start(self, index: int) -> datetime:
        """Start of bucket ``index``; bucket k is ``[origin + k*period, origin + (k+1)*period)``."""
        return _aware(self.origin, "origin") + timedelta(microseconds=index * self.period_us)

    def cutoff_index(self, target_index: int) -> int:
        """Buckets ``0 .. cutoff_index - 1`` may inform the forecast of ``target_index``."""
        return target_index - self.horizon + 1


def policy_id(owner_id: str, name: str) -> str:
    return deterministic_id("sose.forecast.policy", owner_id, name, CONTRACT_MAJOR)


def forecast_id(owner_id: str, name: str, target_index: int) -> str:
    return deterministic_id("sose.forecast", owner_id, name, CONTRACT_MAJOR, target_index)


def _check_provenance(provenance: Mapping[str, object]) -> None:
    if not is_sha256(provenance.get("config_sha256")):
        raise ForecastContractError("provenance needs a config_sha256")
    workload = provenance.get("workload_sha256")
    if workload is not None and not is_sha256(workload):
        raise ForecastContractError("provenance workload_sha256 must be a SHA-256 or null")
    seed = provenance.get("seed")
    if seed is not None and (not isinstance(seed, int) or isinstance(seed, bool)):
        raise ForecastContractError("provenance seed must be an integer or null")
    if set(provenance) - {"config_sha256", "workload_sha256", "seed"}:
        raise ForecastContractError("provenance keys are config_sha256, workload_sha256, seed")


@dataclass(frozen=True)
class ForecastRecord:
    """One durable forecast. ``inputs`` are the exact observations it used."""

    forecast_id: str
    owner_id: str
    policy: ForecastPolicy
    policy_sha256: str
    target_index: int
    cutoff_at: str
    period_start: str
    period_end: str
    issued_at: str
    inputs: tuple[tuple[int, float], ...]
    status: ForecastStatus
    value: float | None
    reason: str | None
    provenance: Mapping[str, object] = field(default_factory=dict)
    contract: str = CONTRACT
    contract_version: str = CONTRACT_VERSION
    data_origin: str = DATA_ORIGIN

    def __post_init__(self) -> None:
        object.__setattr__(self, "status", ForecastStatus(self.status))
        object.__setattr__(self, "inputs", tuple((int(i), v) for i, v in self.inputs))
        object.__setattr__(self, "provenance", MappingProxyType(dict(self.provenance)))
        self._check_envelope()
        self._check_time()
        self._check_outcome()
        _check_provenance(self.provenance)

    def _check_envelope(self) -> None:
        if (self.contract, self.contract_version) != (CONTRACT, CONTRACT_VERSION):
            raise ForecastContractError("unsupported contract or contract_version")
        if self.data_origin != DATA_ORIGIN:
            raise ForecastContractError("a SOSE forecast is simulated output, never EMPIRICAL")
        if not self.owner_id.strip():
            raise ForecastContractError("owner_id is required")
        if self.policy_sha256 != self.policy.sha256:
            raise ForecastContractError("policy_sha256 does not recompute")
        if self.forecast_id != forecast_id(self.owner_id, self.policy.name, self.target_index):
            raise ForecastContractError("forecast_id does not recompute")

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
        issued = _aware(self.issued_at, "issued_at")
        if not expected[0] <= issued <= expected[1]:
            raise ForecastContractError(
                "issued_at must be at or after the cutoff and no later than the period start")
        if any(index >= cutoff or index < 0 for index, _ in self.inputs):
            raise ForecastLeakageError("an input is at or after the cutoff")

    def _check_outcome(self) -> None:
        if self.status is ForecastStatus.ISSUED:
            if not is_number(self.value) or self.reason is not None or not self.inputs:
                raise ForecastContractError("an issued forecast has inputs, a value and no reason")
        elif self.value is not None or not self.reason:
            raise ForecastContractError("an insufficient_data forecast has a reason and no value")
        if not all(is_number(value) for _, value in self.inputs):
            raise ForecastContractError("inputs must be finite numbers")

    def to_dict(self) -> dict[str, object]:
        return {
            "contract": self.contract, "contract_version": self.contract_version,
            "forecast_id": self.forecast_id, "owner_id": self.owner_id,
            "policy": self.policy.to_dict(), "policy_sha256": self.policy_sha256,
            "target_index": self.target_index, "cutoff_at": self.cutoff_at,
            "period_start": self.period_start, "period_end": self.period_end,
            "issued_at": self.issued_at, "inputs": [[i, v] for i, v in self.inputs],
            "status": str(self.status), "value": self.value, "reason": self.reason,
            "provenance": dict(self.provenance), "data_origin": self.data_origin,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> ForecastRecord:
        """Validate a serialized record (for example a persisted one) and return it."""
        if not FORBIDDEN_FIELDS.isdisjoint(data):
            raise ForecastContractError("a forecast record carries no wall-clock field")
        try:
            values = dict(data)
            values["policy"] = ForecastPolicy.from_dict(values["policy"])
            values["inputs"] = tuple(tuple(pair) for pair in values["inputs"])
            return cls(**values)
        except (KeyError, TypeError) as exc:
            raise ForecastContractError(f"malformed forecast record: {exc}") from exc
