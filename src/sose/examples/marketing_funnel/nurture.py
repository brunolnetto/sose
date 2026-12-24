"""Lead nurture, scoring, qualification and sales review (#733).

A lead receives one nurture email on each configured nurture day while it is
nurturing and has not unsubscribed. An email's response falls within its send
day, so a finished day is folded into the lead's score once: folding and the
lead update share one transaction (``next_fold_day`` moves with the score), and
a retried tick never counts an email twice.

``threshold_at`` is the exact time of the engagement that brought the score to
the MQL threshold: an email's points are credited at its last engagement (the
click of a clicked email). The ``qualify`` transition is taken at the planning
boundary that folds that day, so its own time is quantized by day; the MQL
volume counts ``qualify`` transitions and the specification says so.
"""

from __future__ import annotations

from collections.abc import Callable

from sose.core.entity_reads import entity_reads_of
from sose.domain.entity import Entity

from .entities import MarketingEmail
from .foundation import (
    EMAIL,
    LEAD,
    NAMESPACE,
    day_index,
    day_start,
    dispatch,
    email_id,
    parse_time,
    require,
    schedule_once,
)
from .journey import attributed_campaign

POINTS = {"opened": "open_score", "clicked": "click_score"}
# Response -> (first event at the send time, follow-up events with their delay attribute).
_STEPS = {
    "ignore": ("deliver", ()),
    "open": ("deliver", (("open", "open_at"),)),
    "click": ("deliver", (("open", "open_at"), ("click", "click_at"))),
    "unsubscribe": ("deliver", (("unsubscribe", "open_at"),)),
    "bounce": ("bounce", ()),
}
# Event -> the states from which it is still owed.
_OWED = {"open": {"queued", "delivered"}, "click": {"queued", "delivered", "opened"},
         "unsubscribe": {"queued", "delivered"}}


def nurture_ordinal(config, lead: Entity, day: int) -> int | None:
    """The ordinal of the nurture email due on calendar day ``day``, if one is due."""
    offset = day - int(lead.attributes["capture_day"])
    days = config.nurture_email_days
    return days.index(offset) if offset in days else None


def plan_email(persistence, engine, config, lead: Entity, ordinal: int, response: str) -> Entity | None:
    """Create nurture email ``ordinal`` once, then schedule its response.

    No email is sent while the nurture campaign is not live at the send time.
    """
    persistence = entity_reads_of(persistence)
    eid = email_id(lead.id, ordinal)
    if persistence.entity(EMAIL, eid) is None:
        nurture_day = config.nurture_email_days[ordinal]
        send_at = day_start(config.start_at, int(lead.attributes["capture_day"]) + nurture_day) \
            + config.email_send_offset
        campaign = attributed_campaign(persistence, config.nurture_campaign, send_at)
        if campaign is None:
            return None
        email = engine.context.entities.create(
            MarketingEmail, key=(NAMESPACE, lead.id, ordinal), state="queued", attributes={
                "lead_id": lead.id, "visitor_id": lead.attributes["visitor_id"],
                "campaign_id": campaign, "ordinal": ordinal, "nurture_day": nurture_day,
                "response": response, "send_at": send_at.isoformat(),
                "open_at": (send_at + config.email_open_after).isoformat(),
                "click_at": (send_at + config.email_click_after).isoformat(),
                "responses_close_at": (send_at + config.email_click_after).isoformat()})
        with persistence.transaction(owner_id=engine.owner_id) as uow:
            uow.save_entity(email)
    schedule_email(persistence, engine, eid)
    return require(persistence, EMAIL, eid)


def schedule_email(persistence, engine, eid: str) -> None:
    email = require(persistence, EMAIL, eid)
    flow = email.attributes["visitor_id"]
    first, follow_ups = _STEPS[email.attributes["response"]]
    if email.state == "queued":
        schedule_once(engine, email, first, parse_time(email.attributes["send_at"]), flow=flow)
        email = require(persistence, EMAIL, eid)
    for event, at in follow_ups:
        if email.state in _OWED[event]:
            schedule_once(engine, email, event, parse_time(email.attributes[at]), flow=flow)


def _fold_email(config, attributes: dict, email: Entity) -> None:
    if email.state == "unsubscribed" and attributes["unsubscribed_at"] is None:
        attributes["unsubscribed_at"] = email.updated_at.isoformat()
    points = getattr(config, POINTS[email.state]) if email.state in POINTS else 0
    attributes["score"] += points
    if points and attributes["threshold_at"] is None and attributes["score"] >= attributes["threshold"]:
        attributes["threshold_at"] = email.updated_at.isoformat()


def fold_finished_days(persistence, engine, config, lead: Entity) -> Entity:
    """Fold every finished, not yet folded nurture day into the lead's score."""
    persistence = entity_reads_of(persistence)
    now = engine.context.clock.now
    attributes = lead.attributes
    capture_day, day = int(attributes["capture_day"]), int(attributes["next_fold_day"])
    start = day
    while day_start(config.start_at, capture_day + day + 1) <= now:
        if day in config.nurture_email_days:
            email = persistence.entity(EMAIL, email_id(lead.id, config.nurture_email_days.index(day)))
            if email is not None:
                _fold_email(config, attributes, email)
        day += 1
    if day != start:
        attributes["next_fold_day"] = day
        with persistence.transaction(owner_id=engine.owner_id) as uow:
            uow.save_entity(lead)
    return require(persistence, LEAD, lead.id)


def review_due_at(config, lead: Entity):
    """Sales reviews an MQL ``sales_review_days`` after the day it was qualified."""
    threshold_day = day_index(config.start_at, parse_time(lead.attributes["threshold_at"]))
    return day_start(config.start_at, threshold_day + 1 + config.sales_review_days)


def settle_lead(persistence, engine, config, lead: Entity, sales_decision: Callable[[Entity], str]) -> Entity:
    """Fold finished days, qualify or recycle the lead, then let sales review an MQL."""
    flow = lead.attributes["visitor_id"]
    now = engine.context.clock.now
    if lead.state == "nurturing":
        lead = fold_finished_days(persistence, engine, config, lead)
        if lead.attributes["threshold_at"] is not None:
            dispatch(engine, lead, "qualify", flow=flow)
        elif now >= parse_time(lead.attributes["deadline_at"]):
            dispatch(engine, lead, "recycle", flow=flow)
        lead = require(persistence, LEAD, lead.id)
    if lead.state == "mql" and now >= review_due_at(config, lead):
        dispatch(engine, lead, sales_decision(lead), flow=flow)
        lead = require(persistence, LEAD, lead.id)
    return lead


def may_email(lead: Entity) -> bool:
    return lead.state == "nurturing" and lead.attributes["unsubscribed_at"] is None
