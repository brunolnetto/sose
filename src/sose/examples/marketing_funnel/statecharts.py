"""StateCharts of the Marketing funnel domain (#733).

Canonical charts take no sampled transition: every event is excluded from
probabilistic sampling. Workload mode samples only on its own visitor chart
(``workload.py``), so these charts stay fixed.
"""

from __future__ import annotations

from statemachine import State, StateChart

from sose.probability import probabilistic_transitions


@probabilistic_transitions({}, excluded_events={"launch", "end", "cancel"})
class MarketingCampaignChart(StateChart):
    """A campaign spends its daily budget while it is ``live``."""

    planned = State(initial=True)
    live = State()
    ended = State(final=True)
    cancelled = State(final=True)

    launch = planned.to(live)
    end = live.to(ended)
    cancel = planned.to(cancelled)


@probabilistic_transitions({}, excluded_events={"identify"})
class MarketingVisitorChart(StateChart):
    """An anonymous visitor is ``identified`` by its conversion (it converts at most once)."""

    anonymous = State(initial=True)
    identified = State(final=True)

    identify = anonymous.to(identified)


@probabilistic_transitions({}, excluded_events={"start", "end", "cancel"})
class MarketingSessionChart(StateChart):
    scheduled = State(initial=True)
    open = State()
    ended = State(final=True)
    cancelled = State(final=True)

    start = scheduled.to(open)
    end = open.to(ended)
    cancel = scheduled.to(cancelled)


@probabilistic_transitions({}, excluded_events={"record", "discard"})
class MarketingConversionChart(StateChart):
    """A lead-form submission or a product signup made during one session."""

    planned = State(initial=True)
    recorded = State(final=True)
    void = State(final=True)

    record = planned.to(recorded)
    discard = planned.to(void)


@probabilistic_transitions({}, excluded_events={"qualify", "recycle", "accept", "reject"})
class MarketingLeadChart(StateChart):
    """Nurturing until MQL or recycled; an MQL is accepted (SQL) or rejected by sales."""

    nurturing = State(initial=True)
    mql = State()
    sql = State(final=True)
    rejected = State(final=True)
    recycled = State(final=True)

    qualify = nurturing.to(mql)
    recycle = nurturing.to(recycled)
    accept = mql.to(sql)
    reject = mql.to(rejected)


@probabilistic_transitions(
    {}, excluded_events={"deliver", "bounce", "open", "click", "unsubscribe", "discard"},
)
class MarketingEmailChart(StateChart):
    """One nurture email: delivered or bounced, then opened, clicked or unsubscribed."""

    queued = State(initial=True)
    delivered = State()
    opened = State()
    clicked = State(final=True)
    unsubscribed = State(final=True)
    bounced = State(final=True)
    void = State(final=True)

    deliver = queued.to(delivered)
    bounce = queued.to(bounced)
    open = delivered.to(opened)
    click = opened.to(clicked)
    unsubscribe = delivered.to(unsubscribed)
    discard = queued.to(void)
