"""Onboarding and activation progress from observed feature uses (#731).

A product day is folded into the user's onboarding and activation records once
it is over: sessions end within their day, so every use of a finished day is
final. Folding and the record update share one transaction (``next_fold_day``
moves with the counters), so a retried tick never counts a use twice.

The milestone of each record is the exact time of the use that reached it.
The ``complete`` and ``activate`` transitions are taken at the planning
boundary that folds that day, so their own timestamps are quantized by day;
metrics read the milestone, not the transition time.
"""

from __future__ import annotations

from datetime import datetime

from sose.core.entity_reads import entity_reads_of
from sose.domain.entity import Entity

from .foundation import (
    ACTIVATION,
    FEATURE_USE,
    ONBOARDING,
    SESSION,
    companion_id,
    day_start,
    dispatch,
    require,
    session_id,
)


def _used(persistence, user_id: str, day: int) -> list[Entity]:
    persistence = entity_reads_of(persistence)
    session = persistence.entity(SESSION, session_id(user_id, day))
    if session is None:
        return []
    uses = (require(persistence, FEATURE_USE, use_id) for use_id in session.attributes["use_ids"])
    return [use for use in uses if use.state == "used"]


def _fold_onboarding(onboarding: Entity, uses: list[Entity]) -> None:
    attributes = onboarding.attributes
    completed = list(attributes["completed_steps"])
    deadline = datetime.fromisoformat(attributes["deadline_at"])
    for use in uses:
        key = use.attributes["feature_key"]
        if not use.attributes["onboarding_step"] or key in completed or use.updated_at >= deadline:
            continue
        completed.append(key)
        if set(attributes["required_steps"]) <= set(completed) and attributes["completed_at"] is None:
            attributes["completed_at"] = use.updated_at.isoformat()
    attributes["completed_steps"] = completed


def _fold_activation(activation: Entity, uses: list[Entity]) -> None:
    attributes = activation.attributes
    window_end = datetime.fromisoformat(attributes["window_end_at"])
    for use in uses:
        if not use.attributes["key_feature"] or use.updated_at >= window_end:
            continue
        attributes["key_uses"] += 1
        if attributes["key_uses"] == attributes["threshold"]:
            attributes["milestone_use_id"] = use.id
            attributes["milestone_at"] = use.updated_at.isoformat()


def _trackers(persistence, user_id: str) -> list[Entity]:
    onboarding = require(persistence, ONBOARDING, companion_id(ONBOARDING, user_id))
    activation = require(persistence, ACTIVATION, companion_id(ACTIVATION, user_id))
    return [record for record, state in ((onboarding, "in_progress"), (activation, "tracking"))
            if record.state == state]


def fold_finished_days(persistence, engine, config, user_id: str) -> None:
    """Fold every finished, not yet folded product day into the open records."""
    now = engine.context.clock.now
    for record in _trackers(persistence, user_id):
        first = int(record.attributes["first_day"])
        day = int(record.attributes["next_fold_day"])
        while day_start(config.start_at, first + day + 1) <= now:
            uses = _used(persistence, user_id, day)
            if record.entity_type == ONBOARDING:
                _fold_onboarding(record, uses)
            else:
                _fold_activation(record, uses)
            day += 1
        if day != record.attributes["next_fold_day"]:
            record.attributes["next_fold_day"] = day
            with persistence.transaction(owner_id=engine.owner_id) as uow:
                uow.save_entity(record)


def _resolve(engine, record: Entity, *, reached: bool, deadline_key: str, events, user_id: str) -> None:
    now = engine.context.clock.now
    if reached:
        dispatch(engine, record, events[0], user=user_id)
    elif now >= datetime.fromisoformat(record.attributes[deadline_key]):
        dispatch(engine, record, events[1], user=user_id)


def settle(persistence, engine, config, user_id: str) -> None:
    """Fold finished days, then complete or lapse onboarding and activate or miss activation."""
    fold_finished_days(persistence, engine, config, user_id)
    for record in _trackers(persistence, user_id):
        if record.entity_type == ONBOARDING:
            _resolve(engine, record, reached=record.attributes["completed_at"] is not None,
                     deadline_key="deadline_at", events=("complete", "lapse"), user_id=user_id)
        else:
            _resolve(engine, record, reached=record.attributes["milestone_at"] is not None,
                     deadline_key="window_end_at", events=("activate", "miss"), user_id=user_id)
