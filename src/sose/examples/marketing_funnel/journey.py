"""Shared steps of a visitor's journey to conversion (#733), used by both run modes.

Canonical mode drives one configured visitor with a scripted plan; workload mode
drives a population with sampled decisions. Both plan sessions, record
conversions and open leads through these functions, so the two modes share one
process semantics. Every step is idempotent: identities are deterministic and a
command is only issued while its target has not yet taken that event.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sose.core.entity_reads import entity_reads_of
from sose.domain.entity import Entity

from .entities import MarketingConversion, MarketingLead, MarketingSession
from .foundation import (
    CAMPAIGN,
    CONVERSION,
    DIRECT,
    LEAD,
    NAMESPACE,
    SESSION,
    campaign_id,
    day_index,
    day_start,
    dispatch,
    lead_id,
    parse_time,
    require,
    schedule_once,
    session_id,
)


@dataclass(frozen=True, slots=True)
class SessionPlan:
    """One session a visitor will hold: its relative day, time, source and conversion."""

    day: int
    start_at: datetime
    duration: timedelta
    source: str = DIRECT
    conversion: str | None = None


def sync_campaigns(persistence, engine, config) -> None:
    """Launch and end campaigns at the first planning boundary at or after their times."""
    now = engine.context.clock.now
    for spec in config.campaigns:
        campaign = require(persistence, CAMPAIGN, campaign_id(spec.key))
        if campaign.state == "planned" and parse_time(campaign.attributes["launch_at"]) <= now:
            dispatch(engine, campaign, "launch", flow=campaign.id)
            campaign = require(persistence, CAMPAIGN, campaign.id)
        end_at = campaign.attributes["end_at"]
        if campaign.state == "live" and end_at is not None and parse_time(end_at) <= now:
            dispatch(engine, campaign, "end", flow=campaign.id)


def attributed_campaign(persistence, source: str, start_at: datetime) -> str | None:
    """The campaign a session is attributed to, or ``None`` for direct traffic.

    A campaign can only bring a visitor while it is live: traffic from a source
    whose campaign is not live, or ends before the session starts, is direct.
    """
    persistence = entity_reads_of(persistence)
    if source == DIRECT:
        return None
    campaign = persistence.entity(CAMPAIGN, campaign_id(source))
    if campaign is None:
        raise ValueError(f"unknown campaign source {source!r}")
    end_at = campaign.attributes["end_at"]
    if campaign.state != "live" or (end_at is not None and parse_time(end_at) <= start_at):
        return None
    return campaign.id


def first_day(persistence, visitor_id: str) -> int | None:
    """The calendar day of the visitor's first session; ``None`` before it is planned."""
    persistence = entity_reads_of(persistence)
    first = persistence.entity(SESSION, session_id(visitor_id, 0))
    return None if first is None else int(first.attributes["calendar_day"])


def _session_entities(persistence, engine, config, visitor_id: str, plan: SessionPlan):
    campaign = attributed_campaign(persistence, plan.source, plan.start_at)
    end_at = plan.start_at + plan.duration
    session = engine.context.entities.create(
        MarketingSession, key=(NAMESPACE, visitor_id, plan.day), state="scheduled", attributes={
            "visitor_id": visitor_id, "day": plan.day,
            "calendar_day": day_index(config.start_at, plan.start_at),
            "campaign_id": campaign, "source": plan.source if campaign else DIRECT,
            "planned_start_at": plan.start_at.isoformat(), "planned_end_at": end_at.isoformat(),
            "conversion_id": None})
    if plan.conversion is None:
        return session, []
    conversion = engine.context.entities.create(
        MarketingConversion, key=(NAMESPACE, session.id), state="planned", attributes={
            "visitor_id": visitor_id, "session_id": session.id, "kind": plan.conversion,
            "campaign_id": campaign,
            "planned_at": (plan.start_at + plan.duration / 2).isoformat()})
    session.attributes["conversion_id"] = conversion.id
    return session, [conversion]


def plan_session(persistence, engine, config, visitor_id: str, plan: SessionPlan) -> Entity:
    """Create the session (and its conversion) once, then schedule what is still due."""
    persistence = entity_reads_of(persistence)
    if plan.start_at < engine.context.clock.now:
        raise ValueError("a session cannot be planned in the past")
    sid = session_id(visitor_id, plan.day)
    if persistence.entity(SESSION, sid) is None:
        created = _session_entities(persistence, engine, config, visitor_id, plan)
        with persistence.transaction(owner_id=engine.owner_id) as uow:
            uow.save_entity(created[0])
            for conversion in created[1]:
                uow.save_entity(conversion)
    schedule_session(persistence, engine, visitor_id, sid)
    return require(persistence, SESSION, sid)


def schedule_session(persistence, engine, visitor_id: str, sid: str) -> None:
    """Schedule the session's start, its conversion (and identification) and its end."""
    session = require(persistence, SESSION, sid)
    if session.state == "scheduled":
        schedule_once(engine, session, "start", parse_time(session.attributes["planned_start_at"]),
                      flow=visitor_id)
        session = require(persistence, SESSION, sid)
    if session.state not in {"scheduled", "open"}:
        return
    cid = session.attributes["conversion_id"]
    if cid is not None:
        conversion = require(persistence, CONVERSION, cid)
        if conversion.state == "planned":
            at = parse_time(conversion.attributes["planned_at"])
            schedule_once(engine, conversion, "record", at, flow=visitor_id)
    schedule_once(engine, session, "end", parse_time(session.attributes["planned_end_at"]),
                  flow=visitor_id)


def ensure_first_session(persistence, engine, visitor_id: str, plan) -> None:
    """Plan the day-0 session once; after a crash, finish scheduling what it still owes."""
    persistence = entity_reads_of(persistence)
    if persistence.entity(SESSION, session_id(visitor_id, 0)) is None:
        plan()
    else:
        schedule_session(persistence, engine, visitor_id, session_id(visitor_id, 0))


def recorded_conversion(persistence, visitor_id: str, last_day: int) -> Entity | None:
    """The visitor's recorded conversion in its sessions of days ``0..last_day``, if any."""
    persistence = entity_reads_of(persistence)
    for day in range(last_day + 1):
        session = persistence.entity(SESSION, session_id(visitor_id, day))
        cid = None if session is None else session.attributes["conversion_id"]
        conversion = None if cid is None else persistence.entity(CONVERSION, cid)
        if conversion is not None and conversion.state == "recorded":
            return conversion
    return None


def open_lead(persistence, engine, config, conversion: Entity) -> Entity:
    """Open the visitor's lead from a recorded lead-form conversion (once)."""
    persistence = entity_reads_of(persistence)
    visitor_id = conversion.attributes["visitor_id"]
    existing = persistence.entity(LEAD, lead_id(visitor_id))
    if existing is not None:
        return existing
    captured_at = conversion.updated_at
    capture_day = day_index(config.start_at, captured_at)
    first = require(persistence, SESSION, session_id(visitor_id, 0))
    lead = engine.context.entities.create(
        MarketingLead, key=(NAMESPACE, visitor_id), state="nurturing", attributes={
            "visitor_id": visitor_id, "conversion_id": conversion.id,
            "captured_at": captured_at.isoformat(), "capture_day": capture_day,
            "first_touch_campaign_id": first.attributes["campaign_id"],
            "converting_campaign_id": conversion.attributes["campaign_id"],
            "deadline_at": day_start(config.start_at, capture_day + config.nurture_days).isoformat(),
            "score": config.form_score, "threshold": config.mql_threshold,
            "threshold_at": captured_at.isoformat() if config.form_score >= config.mql_threshold else None,
            "unsubscribed_at": None, "next_fold_day": 0})
    with persistence.transaction(owner_id=engine.owner_id) as uow:
        uow.save_entity(lead)
    return require(persistence, LEAD, lead.id)
