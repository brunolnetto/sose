"""#754: durable forecast registry — persistence, idempotency, pinning and restart (ADR-0016 §4)."""
from __future__ import annotations

from datetime import timedelta

import pytest

from sose.domain.registry import DomainRegistry
from sose.forecast import (
    FORECAST_TYPE,
    POLICY_TYPE,
    ForecastConflictError,
    ForecastContractError,
    ForecastLeakageError,
    ForecastPolicy,
    ForecastStatus,
    get,
    issue,
    records,
    register_forecast_types,
)
from sose.persistence.memory import MemoryPersistence
from sose.persistence.sqlite import SQLitePersistence

SHA = "b" * 64
POLICY = ForecastPolicy(name="ma2", target="demo.demand", kind="demand", method="moving_average",
                        params={"window": 2}, horizon=1, origin="2026-01-01T00:00:00+00:00",
                        period_us=3_600_000_000, history_source="demo series")
HISTORY = {0: 4.0, 1: 6.0, 2: 5.0}


def _issue(store, *, policy=POLICY, target=3, history=None, owner="owner", issued=None):
    with store.transaction(owner_id=owner) as uow:
        return issue(uow, policy, owner_id=owner, target_index=target,
                     history=HISTORY if history is None else history,
                     issued_at=issued or policy.period_start(target),
                     provenance={"config_sha256": SHA, "seed": 7})


@pytest.fixture(params=["memory", "sqlite"])
def store(request, tmp_path):
    return MemoryPersistence() if request.param == "memory" else SQLitePersistence(tmp_path / "s.db")


def test_issue_persists_record_and_policy_pin(store):
    record = _issue(store)
    assert record.value == 5.5 and record.status is ForecastStatus.ISSUED
    assert get(store, owner_id="owner", policy_name="ma2", target_index=3) == record
    entity = store.entity(FORECAST_TYPE, record.forecast_id)
    assert entity.created_at.isoformat() == record.issued_at
    assert any(e.entity_type == POLICY_TYPE for e in store.entities())


def test_record_survives_restart_and_reissue_is_idempotent(tmp_path):
    path = tmp_path / "s.db"
    first = _issue(SQLitePersistence(path))
    reopened = SQLitePersistence(path)
    assert get(reopened, owner_id="owner", policy_name="ma2", target_index=3) == first
    assert _issue(reopened) == first
    assert len([e for e in reopened.entities() if e.entity_type == FORECAST_TYPE]) == 1


def test_same_inputs_on_independent_stores_produce_identical_records(tmp_path):
    a = _issue(SQLitePersistence(tmp_path / "a.db"))
    b = _issue(MemoryPersistence())
    assert a == b and a.to_dict() == b.to_dict()


def test_reissue_with_other_history_is_a_conflict_not_an_overwrite(store):
    first = _issue(store)
    with pytest.raises(ForecastConflictError, match="other content"):
        _issue(store, history={**HISTORY, 2: 9.0})
    assert get(store, owner_id="owner", policy_name="ma2", target_index=3) == first


def test_reissue_at_another_logical_time_is_a_conflict(store):
    policy = ForecastPolicy(**{**POLICY.to_dict(), "name": "ma2h2", "horizon": 2})
    history = {0: 4.0, 1: 6.0}
    _issue(store, policy=policy, target=3, history=history, issued=policy.period_start(2))
    with pytest.raises(ForecastConflictError):
        _issue(store, policy=policy, target=3, history=history, issued=policy.period_start(3))


def test_retuning_a_pinned_policy_is_refused(store):
    _issue(store)
    retuned = ForecastPolicy(**{**POLICY.to_dict(), "params": {"window": 3}})
    with pytest.raises(ForecastConflictError, match="pinned"):
        _issue(store, policy=retuned, target=4, history={**HISTORY, 3: 1.0})
    renamed = ForecastPolicy(**{**retuned.to_dict(), "name": "ma3"})
    assert _issue(store, policy=renamed, target=4, history={**HISTORY, 3: 1.0}).value == 4.0


def test_pin_is_per_owner(store):
    _issue(store)
    retuned = ForecastPolicy(**{**POLICY.to_dict(), "params": {"window": 3}})
    assert _issue(store, policy=retuned, owner="other").owner_id == "other"


def test_leaking_history_writes_nothing(store):
    with pytest.raises(ForecastLeakageError):
        _issue(store, history={**HISTORY, 3: 100.0})
    assert store.entities() == ()


def test_issue_after_the_period_started_writes_nothing(store):
    with pytest.raises(ForecastContractError, match="issued_at"):
        _issue(store, issued=POLICY.period_start(3) + timedelta(microseconds=1))
    assert store.entities() == ()


def test_insufficient_data_is_recorded_not_hidden(store):
    record = _issue(store, target=1, history={0: 4.0})
    assert record.status is ForecastStatus.INSUFFICIENT_DATA
    assert get(store, owner_id="owner", policy_name="ma2", target_index=1) == record


def test_records_lists_one_owner_in_order_and_get_reads_a_uow(store):
    for target in (3, 2):
        _issue(store, target=target, history={k: v for k, v in HISTORY.items() if k < target})
    _issue(store, owner="other")
    listed = records(store, owner_id="owner")
    assert [r.target_index for r in listed] == [2, 3]
    with store.transaction(owner_id="owner") as uow:
        assert get(uow, owner_id="owner", policy_name="ma2", target_index=2) == listed[0]
    assert get(store, owner_id="owner", policy_name="ma2", target_index=9) is None


def test_register_forecast_types_is_idempotent():
    registry = DomainRegistry()
    register_forecast_types(registry)
    register_forecast_types(registry)
    assert registry.supports(FORECAST_TYPE) and registry.supports(POLICY_TYPE)
