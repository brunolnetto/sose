"""Durable forecast registry (ADR-0016 §4).

Records are stored as entities in the owner's unit of work, in the same
transaction as whatever the caller commits with them, so a forecast is durable
no later than the tick that issued it, and before its period starts.

- A record is immutable. Issuing the same forecast again with the same content
  is a no-op (retry and restart safe); different content is a conflict, never an
  overwrite.
- The first record of a policy pins the policy's hash for that owner. A later
  issue under the same policy name with other parameters is refused, so a
  method, window or horizon cannot be retuned after errors were observed.

``sose.``-prefixed entity types are runtime bookkeeping and are not exported by
the canonical export v1 (ADR-0013 §7); a forecast dataset is a later, additive
export minor.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime

from statemachine import State, StateChart

from sose.domain.entity import Entity
from sose.domain.registry import EntityType
from sose.probability import probabilistic_transitions

from .contract import (
    ForecastContractError,
    ForecastPolicy,
    ForecastRecord,
    ForecastStatus,
    forecast_id,
    policy_id,
)
from .methods import forecast

FORECAST_TYPE = "sose.forecast"
POLICY_TYPE = "sose.forecast_policy"


class ForecastConflictError(ForecastContractError):
    """A durable forecast or policy pin already exists with other content."""


@probabilistic_transitions({}, excluded_events={"close"})
class ForecastRecordChart(StateChart):
    """Bookkeeping only: records never transition after they are written.

    The record's status (issued or insufficient_data) is an attribute.
    """

    recorded = State(initial=True)
    closed = State(final=True)
    close = recorded.to(closed)


@probabilistic_transitions({}, excluded_events={"close"})
class ForecastPolicyChart(StateChart):
    pinned = State(initial=True)
    closed = State(final=True)
    close = pinned.to(closed)


def register_forecast_types(registry) -> None:
    for entity_type in (EntityType(FORECAST_TYPE, ForecastRecordChart),
                        EntityType(POLICY_TYPE, ForecastPolicyChart)):
        if not registry.supports(entity_type.name):
            registry.register(entity_type)


def build_record(policy: ForecastPolicy, *, owner_id: str, target_index: int,
                 history: Mapping[int, float], issued_at: datetime,
                 provenance: Mapping[str, object]) -> ForecastRecord:
    """Compute one forecast and its record without storing it."""
    outcome = forecast(policy, history, target_index)
    return ForecastRecord(
        forecast_id=forecast_id(owner_id, policy.name, target_index), owner_id=owner_id,
        policy=policy, policy_sha256=policy.sha256, target_index=target_index,
        cutoff_at=policy.period_start(policy.cutoff_index(target_index)).isoformat(),
        period_start=policy.period_start(target_index).isoformat(),
        period_end=policy.period_start(target_index + 1).isoformat(),
        issued_at=issued_at.isoformat(), inputs=outcome.inputs,
        status=ForecastStatus.ISSUED if outcome.reason is None else ForecastStatus.INSUFFICIENT_DATA,
        value=outcome.value, reason=outcome.reason, provenance=provenance,
    )


def issue(uow, policy: ForecastPolicy, *, owner_id: str, target_index: int,
          history: Mapping[int, float], issued_at: datetime,
          provenance: Mapping[str, object]) -> ForecastRecord:
    """Compute and store one forecast inside the caller's owner transaction."""
    record = build_record(policy, owner_id=owner_id, target_index=target_index,
                          history=history, issued_at=issued_at, provenance=provenance)
    _pin_policy(uow, policy, owner_id=owner_id, at=issued_at)
    existing = uow.get_entity(FORECAST_TYPE, record.forecast_id)
    if existing is not None:
        if existing.attributes != record.to_dict():
            raise ForecastConflictError(f"forecast {record.forecast_id} exists with other content")
        return record
    uow.save_entity(Entity(id=record.forecast_id, entity_type=FORECAST_TYPE,
                           state="recorded", attributes=record.to_dict(),
                           created_at=issued_at, updated_at=issued_at))
    return record


def _pin_policy(uow, policy: ForecastPolicy, *, owner_id: str, at: datetime) -> None:
    pin_id = policy_id(owner_id, policy.name)
    pinned = uow.get_entity(POLICY_TYPE, pin_id)
    if pinned is None:
        uow.save_entity(Entity(id=pin_id, entity_type=POLICY_TYPE, state="pinned",
                               attributes={"owner_id": owner_id, "policy": policy.to_dict(),
                                           "policy_sha256": policy.sha256},
                               created_at=at, updated_at=at))
    elif pinned.attributes["policy_sha256"] != policy.sha256:
        raise ForecastConflictError(
            f"policy {policy.name!r} is pinned with other parameters; declare a new policy "
            "instead of retuning one")


def _read(reader, entity_type: str, entity_id: str) -> Entity | None:
    getter = getattr(reader, "get_entity", None) or reader.entity
    return getter(entity_type, entity_id)


def get(reader, *, owner_id: str, policy_name: str, target_index: int) -> ForecastRecord | None:
    """Read one record from a unit of work or a persistence; validates it on read."""
    entity = _read(reader, FORECAST_TYPE, forecast_id(owner_id, policy_name, target_index))
    return None if entity is None else ForecastRecord.from_dict(entity.attributes)


def records(reader, *, owner_id: str) -> tuple[ForecastRecord, ...]:
    """Every record of one owner, ordered by policy name then target bucket."""
    found = [ForecastRecord.from_dict(entity.attributes) for entity in reader.entities()
             if entity.entity_type == FORECAST_TYPE and entity.attributes["owner_id"] == owner_id]
    return tuple(sorted(found, key=lambda record: (record.policy.name, record.target_index)))
