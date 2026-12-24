"""Business exceptions of the canonical journey (#731): account closure, feature retirement."""

from __future__ import annotations

from sose.core.entity_reads import entity_reads_of
from sose.domain.entity import Entity

from .foundation import (
    ACTIVATION,
    FEATURE,
    FEATURE_USE,
    ONBOARDING,
    SESSION,
    TRIAL,
    USER,
    cancel_scheduled,
    companion_id,
    day_index,
    dispatch,
    feature_id,
    require,
    session_id,
)
from .journey import OPEN_TRIAL_STATES, first_day


def _discard_planned_uses(persistence, engine, session: Entity, user_id: str) -> None:
    for use_id in session.attributes["use_ids"]:
        use = require(persistence, FEATURE_USE, use_id)
        if use.state == "planned":
            cancel_scheduled(engine, use, "use")
            dispatch(engine, use, "discard", user=user_id)


def _close_session(persistence, engine, session: Entity, user_id: str) -> None:
    if session.state not in {"scheduled", "open"}:
        return
    _discard_planned_uses(persistence, engine, session, user_id)
    cancel_scheduled(engine, session, "end")
    if session.state == "scheduled":
        cancel_scheduled(engine, session, "start")
        dispatch(engine, session, "cancel", user=user_id)
    else:
        dispatch(engine, session, "end", user=user_id)


def _close_records(persistence, engine, user_id: str) -> None:
    trial = require(persistence, TRIAL, companion_id(TRIAL, user_id))
    # A converted trial still holds its pending expiry; a closed account owes no work.
    cancel_scheduled(engine, trial, "expire")
    cancel_scheduled(engine, trial, "purchase")
    if trial.state in OPEN_TRIAL_STATES:
        dispatch(engine, trial, "cancel", user=user_id)
    for entity_type, open_state in ((ONBOARDING, "in_progress"), (ACTIVATION, "tracking")):
        record = require(persistence, entity_type, companion_id(entity_type, user_id))
        if record.state == open_state:
            dispatch(engine, record, "cancel", user=user_id)


def close_account(persistence, engine, config, user_id: str) -> Entity:
    """The user deletes the account: open work ends now, planned work is cancelled.

    An open session ends at the closure time; planned sessions and uses never
    happen; the trial, onboarding and activation are cancelled, not expired,
    lapsed or missed, so no lifecycle metric counts a closure as an outcome.
    """
    persistence = entity_reads_of(persistence)
    user = require(persistence, USER, user_id)
    if user.state == "closed":
        return user
    day0 = first_day(persistence, user_id)
    if day0 is not None:
        today = day_index(config.start_at, engine.context.clock.now) - day0
        for day in range(today + 2):
            session = persistence.entity(SESSION, session_id(user_id, day))
            if session is not None:
                _close_session(persistence, engine, session, user_id)
        _close_records(persistence, engine, user_id)
    dispatch(engine, user, "close", user=user_id)
    return require(persistence, USER, user_id)


def retire_feature(persistence, engine, key: str) -> Entity:
    """Retire a feature: it can no longer be planned, and planned uses are discarded."""
    persistence = entity_reads_of(persistence)
    feature = require(persistence, FEATURE, feature_id(key))
    if feature.state == "available":
        for use in persistence.entities():
            if (use.entity_type == FEATURE_USE and use.state == "planned"
                    and use.attributes["feature_key"] == key):
                cancel_scheduled(engine, use, "use")
                dispatch(engine, use, "discard", user=str(use.attributes["user_id"]))
        dispatch(engine, feature, "retire", user=feature.id)
    return require(persistence, FEATURE, feature.id)
