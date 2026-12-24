"""Shared process steps of a user's journey (#731), used by both run modes.

Canonical mode drives one configured user with a scripted plan; workload mode
drives a population with sampled decisions. Both enrol users, plan sessions and
schedule their effects through these functions, so the two modes share one
process semantics. Every step is idempotent: identities are deterministic and a
command is only issued while its target is still in the state it leaves.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sose.core.entity_reads import entity_reads_of
from sose.domain.entity import Entity

from .entities import (
    ProductActivation,
    ProductFeatureUse,
    ProductOnboarding,
    ProductSession,
    ProductTrial,
)
from .foundation import (
    ACTIVATION,
    FEATURE,
    NAMESPACE,
    SESSION,
    TRIAL,
    companion_id,
    day_index,
    day_start,
    feature_id,
    require,
    schedule_once,
    session_id,
)

OPEN_TRIAL_STATES = frozenset({"active", "expired"})


@dataclass(frozen=True, slots=True)
class SessionPlan:
    """One session a user will hold: its relative day, time, features and purchase."""

    day: int
    start_at: datetime
    duration: timedelta
    features: tuple[str, ...]
    purchase: bool = False


def signed_up_at(user: Entity) -> datetime:
    return datetime.fromisoformat(str(user.attributes["signed_up_at"]))


def first_day(persistence, user_id: str) -> int | None:
    """The product day of the user's first session; ``None`` before enrolment."""
    persistence = entity_reads_of(persistence)
    activation = persistence.entity(ACTIVATION, companion_id(ACTIVATION, user_id))
    return None if activation is None else int(activation.attributes["first_day"])


def _companions(engine, config, user: Entity, now: datetime) -> list[Entity]:
    day0 = day_index(config.start_at, now)
    started = signed_up_at(user)
    base = {"user_id": user.id, "first_day": day0}
    required = sorted(f.key for f in config.features if f.onboarding_step)
    create = engine.context.entities.create
    return [
        create(ProductTrial, key=(NAMESPACE, user.id), state="active", attributes={
            "user_id": user.id, "started_at": started.isoformat(),
            "ends_at": (started + config.trial_duration).isoformat()}),
        create(ProductOnboarding, key=(NAMESPACE, user.id), state="in_progress", attributes={
            **base, "deadline_at": day_start(config.start_at, day0 + config.onboarding_days).isoformat(),
            "required_steps": required, "completed_steps": [], "completed_at": None,
            "next_fold_day": 0}),
        create(ProductActivation, key=(NAMESPACE, user.id), state="tracking", attributes={
            **base, "window_end_at": day_start(config.start_at, day0 + config.activation_days).isoformat(),
            "threshold": config.activation_threshold, "key_uses": 0,
            "milestone_use_id": None, "milestone_at": None, "next_fold_day": 0}),
    ]


def enroll(persistence, engine, config, user: Entity) -> bool:
    """Open the trial, onboarding and activation of a newly signed-up user.

    Returns ``True`` when this call created them. The user's first-session day
    is the product day of this planning boundary (at most one tick after signup).
    """
    persistence = entity_reads_of(persistence)
    created = False
    if persistence.entity(ACTIVATION, companion_id(ACTIVATION, user.id)) is None:
        with persistence.transaction(owner_id=engine.owner_id) as uow:
            for entity in _companions(engine, config, user, engine.context.clock.now):
                uow.save_entity(entity)
        created = True
    trial = require(persistence, TRIAL, companion_id(TRIAL, user.id))
    if trial.state == "active":
        schedule_once(engine, trial, "expire", datetime.fromisoformat(trial.attributes["ends_at"]),
                      user=user.id)
    return created


def _session_entities(engine, config, user_id: str, plan: SessionPlan, product_day: int):
    session = engine.context.entities.create(
        ProductSession, key=(NAMESPACE, user_id, plan.day), state="scheduled", attributes={
            "user_id": user_id, "day": plan.day, "product_day": product_day,
            "planned_start_at": plan.start_at.isoformat(),
            "planned_end_at": (plan.start_at + plan.duration).isoformat(),
            "purchase_planned": plan.purchase, "use_ids": []})
    step = plan.duration / (len(plan.features) + 1)
    uses = []
    for ordinal, key in enumerate(plan.features):
        feature = config.feature(key)
        uses.append(engine.context.entities.create(
            ProductFeatureUse, key=(NAMESPACE, session.id, ordinal), state="planned", attributes={
                "user_id": user_id, "session_id": session.id, "ordinal": ordinal,
                "feature_key": key, "feature_id": feature_id(key),
                "onboarding_step": feature.onboarding_step, "key_feature": feature.key_feature,
                "planned_at": (plan.start_at + (ordinal + 1) * step).isoformat()}))
    session.attributes["use_ids"] = [use.id for use in uses]
    return session, uses


def _refuse_retired(persistence, features: tuple[str, ...]) -> None:
    persistence = entity_reads_of(persistence)
    for key in features:
        feature = persistence.entity(FEATURE, feature_id(key))
        if feature is None or feature.state != "available":
            raise ValueError(f"feature {key!r} is not available for use")


def plan_session(persistence, engine, config, user_id: str, plan: SessionPlan) -> Entity:
    """Create the session and its feature uses once, then schedule what is still due."""
    persistence = entity_reads_of(persistence)
    if plan.start_at < engine.context.clock.now:
        raise ValueError("a session cannot be planned in the past")
    existing = persistence.entity(SESSION, session_id(user_id, plan.day))
    if existing is None:
        _refuse_retired(persistence, plan.features)
        product_day = day_index(config.start_at, plan.start_at)
        session, uses = _session_entities(engine, config, user_id, plan, product_day)
        with persistence.transaction(owner_id=engine.owner_id) as uow:
            uow.save_entity(session)
            for use in uses:
                uow.save_entity(use)
    _schedule_session(persistence, engine, user_id, session_id(user_id, plan.day))
    return require(persistence, SESSION, session_id(user_id, plan.day))


def _schedule_session(persistence, engine, user_id: str, sid: str) -> None:
    session = require(persistence, SESSION, sid)
    if session.state == "scheduled":
        schedule_once(engine, session, "start", datetime.fromisoformat(session.attributes["planned_start_at"]),
                      user=user_id)
        session = require(persistence, SESSION, sid)
    if session.state not in {"scheduled", "open"}:
        return
    end_at = datetime.fromisoformat(session.attributes["planned_end_at"])
    for use_id in session.attributes["use_ids"]:
        use = require(persistence, "product_feature_use", use_id)
        if use.state == "planned":
            schedule_once(engine, use, "use", datetime.fromisoformat(use.attributes["planned_at"]),
                          user=user_id)
    schedule_once(engine, session, "end", end_at, user=user_id)
    if session.attributes["purchase_planned"]:
        _schedule_purchase(persistence, engine, user_id, end_at)


def ensure_first_session(persistence, engine, user_id: str, plan) -> None:
    """Plan the day-0 session once; after a crash, finish scheduling what it still owes.

    ``plan`` builds the day-0 ``SessionPlan`` and is only called when the
    session does not exist yet.
    """
    persistence = entity_reads_of(persistence)
    if persistence.entity(SESSION, session_id(user_id, 0)) is None:
        plan()
    else:
        _schedule_session(persistence, engine, user_id, session_id(user_id, 0))


def _schedule_purchase(persistence, engine, user_id: str, at: datetime) -> None:
    """A user buys at the end of the session in which it decided to buy."""
    trial = require(persistence, TRIAL, companion_id(TRIAL, user_id))
    if trial.state in OPEN_TRIAL_STATES:
        schedule_once(engine, trial, "purchase", at, user=user_id)


def can_purchase(persistence, user_id: str) -> bool:
    """Only a user still on the trial or on the free tier can decide to buy."""
    persistence = entity_reads_of(persistence)
    trial = persistence.entity(TRIAL, companion_id(TRIAL, user_id))
    return trial is not None and trial.state in OPEN_TRIAL_STATES
