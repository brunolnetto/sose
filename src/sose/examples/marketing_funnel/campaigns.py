"""Business exception of the funnel (#733): a campaign stopped before its planned end.

Stopping a live campaign ends it now; stopping a planned one cancels it. Its
traffic stops: a session it would still bring is cancelled with its planned
conversion, and a nurture email of a stopped nurture campaign that is still
queued is discarded. Recorded sessions, conversions and emails stay as they are.
"""

from __future__ import annotations

from sose.core.entity_reads import entity_reads_of

from .foundation import (
    CAMPAIGN,
    CONVERSION,
    EMAIL,
    SESSION,
    campaign_id,
    cancel_scheduled,
    dispatch,
    require,
)


def _cancel_session(persistence, engine, session) -> None:
    flow = session.attributes["visitor_id"]
    cid = session.attributes["conversion_id"]
    conversion = None if cid is None else require(persistence, CONVERSION, cid)
    if conversion is not None and conversion.state == "planned":
        cancel_scheduled(engine, conversion, "record")
        dispatch(engine, conversion, "discard", flow=flow)
    for event in ("start", "end"):
        cancel_scheduled(engine, session, event)
    dispatch(engine, session, "cancel", flow=flow)


def _discard_email(engine, email) -> None:
    for event in ("deliver", "bounce", "open", "click", "unsubscribe"):
        cancel_scheduled(engine, email, event)
    dispatch(engine, email, "discard", flow=email.attributes["visitor_id"])


def stop_campaign(persistence, engine, key: str):
    """Stop campaign ``key`` now: end it if live, cancel it if planned."""
    persistence = entity_reads_of(persistence)
    campaign = require(persistence, CAMPAIGN, campaign_id(key))
    if campaign.state not in {"planned", "live"}:
        return campaign
    for entity in list(persistence.entities()):
        if entity.attributes.get("campaign_id") != campaign.id:
            continue
        if entity.entity_type == SESSION and entity.state == "scheduled":
            _cancel_session(persistence, engine, entity)
        elif entity.entity_type == EMAIL and entity.state == "queued":
            _discard_email(engine, entity)
    dispatch(engine, campaign, "end" if campaign.state == "live" else "cancel", flow=campaign.id)
    return require(persistence, CAMPAIGN, campaign.id)
