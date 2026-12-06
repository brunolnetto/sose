"""StateCharts of the Product usage domain (#731).

Canonical charts take no sampled transition: every event is excluded from
probabilistic sampling. Workload mode samples only on its own user chart
(``workload.py``), so these charts and the canonical bytes stay fixed.
"""

from __future__ import annotations

from statemachine import State, StateChart

from sose.probability import probabilistic_transitions


@probabilistic_transitions({}, excluded_events={"close"})
class ProductUserChart(StateChart):
    """The account of the canonical user: open until the user deletes it."""

    active = State(initial=True)
    closed = State(final=True)

    close = active.to(closed)


@probabilistic_transitions({}, excluded_events={"retire"})
class ProductFeatureChart(StateChart):
    available = State(initial=True)
    retired = State(final=True)

    retire = available.to(retired)


@probabilistic_transitions({}, excluded_events={"purchase", "expire", "cancel"})
class ProductTrialChart(StateChart):
    """The free trial and what became of it.

    ``expired`` means the trial ended unpaid and the user is on the free tier;
    a later ``purchase`` from there is a free-to-paid upgrade.
    """

    active = State(initial=True)
    expired = State()
    converted = State(final=True)
    upgraded = State(final=True)
    cancelled = State(final=True)

    purchase = active.to(converted) | expired.to(upgraded)
    expire = active.to(expired)
    cancel = active.to(cancelled) | expired.to(cancelled)


@probabilistic_transitions({}, excluded_events={"complete", "lapse", "cancel"})
class ProductOnboardingChart(StateChart):
    in_progress = State(initial=True)
    completed = State(final=True)
    lapsed = State(final=True)
    cancelled = State(final=True)

    complete = in_progress.to(completed)
    lapse = in_progress.to(lapsed)
    cancel = in_progress.to(cancelled)


@probabilistic_transitions({}, excluded_events={"activate", "miss", "cancel"})
class ProductActivationChart(StateChart):
    tracking = State(initial=True)
    activated = State(final=True)
    missed = State(final=True)
    cancelled = State(final=True)

    activate = tracking.to(activated)
    miss = tracking.to(missed)
    cancel = tracking.to(cancelled)


@probabilistic_transitions({}, excluded_events={"start", "end", "cancel"})
class ProductSessionChart(StateChart):
    scheduled = State(initial=True)
    open = State()
    ended = State(final=True)
    cancelled = State(final=True)

    start = scheduled.to(open)
    end = open.to(ended)
    cancel = scheduled.to(cancelled)


@probabilistic_transitions({}, excluded_events={"use", "discard"})
class ProductFeatureUseChart(StateChart):
    planned = State(initial=True)
    used = State(final=True)
    void = State(final=True)

    use = planned.to(used)
    discard = planned.to(void)
