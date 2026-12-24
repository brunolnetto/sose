"""One planning boundary of a visitor, shared by both run modes (#733).

``advance`` plans the visitor's first session, identifies it after a recorded
conversion, opens and settles its lead, sends the nurture email due today and,
while the visitor is still anonymous, plans the session of a later day. What
the visitor does is supplied by a ``Journey``: canonical mode reads it from the
configuration, workload mode samples it (``workload.py``).
"""

from __future__ import annotations

from typing import Protocol

from sose.core.entity_reads import entity_reads_of
from sose.domain.entity import Entity

from .foundation import CONVERSION, DAY, LEAD, day_index, dispatch, lead_id
from .journey import (
    SessionPlan,
    ensure_first_session,
    first_day,
    open_lead,
    plan_session,
    recorded_conversion,
)
from .nurture import may_email, nurture_ordinal, plan_email, settle_lead


class Journey(Protocol):
    def first_session(self, now) -> SessionPlan: ...

    def later_session(self, day: int, now) -> SessionPlan | None: ...

    def email_response(self, lead: Entity, ordinal: int) -> str: ...

    def sales_decision(self, lead: Entity) -> str: ...


def _converted(persistence, engine, config, visitor: Entity, conversion: Entity, journey: Journey) -> None:
    if visitor.state == "anonymous":
        dispatch(engine, visitor, "identify", flow=visitor.id)
    if conversion.attributes["kind"] != "lead":
        return
    lead = open_lead(persistence, engine, config, conversion)
    lead = settle_lead(persistence, engine, config, lead, journey.sales_decision)
    now = engine.context.clock.now
    ordinal = nurture_ordinal(config, lead, day_index(config.start_at, now))
    if not (now - config.start_at) % DAY and ordinal is not None and may_email(lead):
        plan_email(persistence, engine, config, lead, ordinal, journey.email_response(lead, ordinal))


def _conversion(persistence, visitor: Entity, today: int):
    persistence = entity_reads_of(persistence)
    lead = persistence.entity(LEAD, lead_id(visitor.id))
    if lead is not None:
        return persistence.entity(CONVERSION, lead.attributes["conversion_id"])
    return recorded_conversion(persistence, visitor.id, today)


def advance(persistence, engine, config, visitor: Entity, journey: Journey) -> None:
    """One planning boundary of one visitor."""
    now = engine.context.clock.now
    ensure_first_session(persistence, engine, visitor.id,
                         lambda: plan_session(persistence, engine, config, visitor.id,
                                              journey.first_session(now)))
    today = day_index(config.start_at, now) - first_day(persistence, visitor.id)
    conversion = _conversion(persistence, visitor, today)
    if conversion is not None:
        _converted(persistence, engine, config, visitor, conversion, journey)
        return
    if today >= 1 and not (now - config.start_at) % DAY and visitor.state == "anonymous":
        plan = journey.later_session(today, now)
        if plan is not None:
            plan_session(persistence, engine, config, visitor.id, plan)
