"""#754: forecast contract v1 models, identities and the versioned fixtures (ADR-0016)."""
from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import pytest

from sose.core.identity import deterministic_id
from sose.forecast import (
    CONTRACT_VERSION,
    ForecastContractError,
    ForecastLeakageError,
    ForecastPolicy,
    ForecastRecord,
    ForecastStatus,
    build_record,
    forecast_id,
    policy_id,
)

FIXTURES = Path(__file__).parents[4] / "docs/architecture/examples/forecast/v1"
SHA = "a" * 64
POLICY = {"name": "ma3", "target": "demo.demand", "kind": "demand", "method": "moving_average",
          "params": {"window": 3}, "horizon": 1, "origin": "2026-01-01T00:00:00+00:00",
          "period_us": 3_600_000_000,
          "history_source": "entity.case: count by arrived_at per hour"}


def _policy(**changes) -> ForecastPolicy:
    return ForecastPolicy(**{**POLICY, **changes})


def _record(policy=None, *, target=3, history=None, issued=None, provenance=None):
    policy = policy or _policy()
    return build_record(policy, owner_id="owner", target_index=target,
                        history={0: 3, 1: 4, 2: 5} if history is None else history,
                        issued_at=issued or policy.period_start(policy.cutoff_index(target)),
                        provenance=provenance or {"config_sha256": SHA})


def _load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


# --- fixtures: the published v1 bytes recompute independently ---------------------------

def test_fixture_identities_recompute_from_deterministic_id():
    record = _load("record-issued.json")
    policy = record["policy"]
    assert record["forecast_id"] == deterministic_id(
        "sose.forecast", record["owner_id"], policy["name"], 1, record["target_index"])
    canonical = json.dumps(policy, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    assert record["policy_sha256"] == hashlib.sha256(canonical.encode()).hexdigest()
    assert policy == _load("policy.json")


def test_fixture_exponential_smoothing_value_matches_the_recursion():
    record = _load("record-issued.json")
    alpha = record["policy"]["params"]["alpha"]
    values = [value for _, value in record["inputs"]]
    level = values[0]
    for value in values[1:]:
        level = alpha * value + (1 - alpha) * level
    assert record["value"] == pytest.approx(level, abs=1e-12)


@pytest.mark.parametrize("name", ["record-issued.json", "record-insufficient-data.json"])
def test_fixtures_parse_and_reserialize_byte_identically(name):
    raw = (FIXTURES / name).read_text()
    record = ForecastRecord.from_dict(json.loads(raw))
    assert json.dumps(record.to_dict(), indent=2, sort_keys=True) + "\n" == raw
    policy = ForecastPolicy.from_dict(_load("policy.json"))
    rebuilt = build_record(policy, owner_id=record.owner_id, target_index=record.target_index,
                           history=dict(record.inputs) if record.inputs else {0: 12, 1: 9},
                           issued_at=datetime.fromisoformat(record.issued_at),
                           provenance=record.provenance)
    assert rebuilt == record


# --- policy -------------------------------------------------------------------------------

def test_policy_hash_and_ids_are_stable_and_scoped():
    assert _policy().sha256 == _policy().sha256 != _policy(horizon=2).sha256
    assert policy_id("owner", "ma3") == policy_id("owner", "ma3") != policy_id("other", "ma3")
    assert forecast_id("owner", "ma3", 3) != forecast_id("owner", "ma3", 4)
    assert _policy().contract_version == CONTRACT_VERSION


@pytest.mark.parametrize("changes, message", [
    ({"kind": "pipeline"}, "pipeline forecasts"),
    ({"contract_version": "2.0"}, "contract_version"),
    ({"name": "Bad Name"}, "name must match"),
    ({"target": ""}, "target must match"),
    ({"params": {}}, "params must be exactly"),
    ({"params": {"window": 0}}, "window must be"),
    ({"params": {"window": True}}, "window must be"),
    ({"method": "naive", "params": {"window": 1}}, "params must be exactly"),
    ({"method": "exponential_smoothing", "params": {"window": 2, "alpha": 0}}, "alpha"),
    ({"method": "exponential_smoothing", "params": {"window": 2, "alpha": 1.5}}, "alpha"),
    ({"horizon": 0}, "horizon"),
    ({"horizon": True}, "horizon"),
    ({"period_us": 0}, "period_us"),
    ({"period_us": 1.5}, "period_us"),
    ({"origin": "2026-01-01T00:00:00"}, "timezone-aware"),
    ({"origin": "yesterday"}, "ISO-8601"),
    ({"history_source": " "}, "history_source"),
])
def test_policy_refuses_contract_violations(changes, message):
    with pytest.raises(ForecastContractError, match=message):
        _policy(**changes)


def test_policy_refuses_unknown_method_kind_and_fields():
    with pytest.raises(ValueError):
        _policy(method="arima")
    with pytest.raises(ForecastContractError, match="malformed policy"):
        ForecastPolicy.from_dict({**POLICY, "extra": 1})


def test_policy_accepts_alpha_one_and_naive():
    assert _policy(method="exponential_smoothing", params={"alpha": 1, "window": 2}).params
    assert _policy(method="naive", params={}).cutoff_index(5) == 5


# --- record -------------------------------------------------------------------------------

def test_record_carries_every_required_field():
    data = _record().to_dict()
    for key in ("forecast_id", "contract_version", "cutoff_at", "period_start", "period_end",
                "issued_at", "inputs", "status", "value", "provenance", "policy",
                "policy_sha256", "data_origin"):
        assert key in data
    assert data["policy"]["method"] == "moving_average" and data["policy"]["horizon"] == 1
    assert data["data_origin"] == "simulated"


def _mutate(record: ForecastRecord, **changes) -> dict:
    return {**record.to_dict(), **changes}


@pytest.mark.parametrize("changes, message", [
    ({"contract": "other"}, "unsupported contract"),
    ({"contract_version": "1.1"}, "unsupported contract"),
    ({"data_origin": "empirical"}, "never EMPIRICAL"),
    ({"owner_id": " "}, "owner_id"),
    ({"policy_sha256": SHA}, "policy_sha256"),
    ({"forecast_id": "x"}, "forecast_id"),
    ({"cutoff_at": "2026-01-01T02:00:00+00:00"}, "do not recompute"),
    ({"period_end": "2026-01-01T03:00:00+00:00"}, "do not recompute"),
    ({"issued_at": "2026-01-01T02:59:59+00:00"}, "issued_at"),
    ({"issued_at": "2026-01-01T03:00:01+00:00"}, "issued_at"),
    ({"value": None}, "issued forecast"),
    ({"value": float("nan")}, "issued forecast"),
    ({"reason": "x"}, "issued forecast"),
    ({"inputs": []}, "issued forecast"),
    ({"inputs": [[0, "3"]]}, "finite numbers"),
    ({"status": "insufficient_data"}, "insufficient_data forecast"),
    ({"provenance": {}}, "config_sha256"),
    ({"provenance": {"config_sha256": SHA, "workload_sha256": "x"}}, "workload_sha256"),
    ({"provenance": {"config_sha256": SHA, "seed": "1"}}, "seed"),
    ({"provenance": {"config_sha256": SHA, "user": "x"}}, "provenance keys"),
    ({"exported_at": "2026-01-01T00:00:00+00:00"}, "wall-clock"),
    ({"extra": 1}, "malformed"),
])
def test_record_refuses_contract_violations(changes, message):
    with pytest.raises(ForecastContractError, match=message):
        ForecastRecord.from_dict(_mutate(_record(), **changes))


def test_record_refuses_missing_field_and_target_before_first_bucket():
    data = _record().to_dict()
    del data["inputs"]
    with pytest.raises(ForecastContractError, match="malformed"):
        ForecastRecord.from_dict(data)
    data = _mutate(_record(), target_index=-1, forecast_id=forecast_id("owner", "ma3", -1))
    with pytest.raises(ForecastContractError, match="before the first"):
        ForecastRecord.from_dict(data)


@pytest.mark.parametrize("inputs", [[[3, 1.0]], [[2, 1.0], [5, 1.0]], [[-1, 1.0]]])
def test_record_refuses_inputs_at_or_after_cutoff(inputs):
    with pytest.raises(ForecastLeakageError):
        ForecastRecord.from_dict(_mutate(_record(), inputs=inputs))


def test_insufficient_data_record_is_valid_and_keeps_partial_inputs_out():
    record = _record(history={1: 4, 2: 5})
    assert record.status is ForecastStatus.INSUFFICIENT_DATA
    assert record.value is None and record.inputs == () and "[0]" in record.reason
    assert ForecastRecord.from_dict(record.to_dict()) == record


def test_horizon_moves_cutoff_back_and_issue_window_spans_it():
    policy = _policy(horizon=3)
    record = _record(policy, target=5, issued=policy.period_start(4))
    assert record.cutoff_at == "2026-01-01T03:00:00+00:00"
    assert record.inputs == ((0, 3), (1, 4), (2, 5))
    assert replace(record, issued_at=policy.period_start(3).isoformat()).issued_at
