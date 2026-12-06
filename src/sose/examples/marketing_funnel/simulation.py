"""Canonical run of the Marketing funnel domain (#733): one configured visitor's journey.

The visitor arrives at ``start_at``. At the first planning boundary the
campaigns launch and its first session starts ``session_start_offset`` later,
brought by the first configured source. On each later ``visit_days`` day it
holds one more session; in the session of ``conversion_day`` it converts. Its
nurture emails get the configured responses, and sales takes the configured
decision. Nothing is sampled in this mode.
"""

from __future__ import annotations

from sose.backends.simpy import SimPyBackend
from sose.jobs.runner import SimulationJob
from sose.persistence.memory import MemoryPersistence

from .campaigns import stop_campaign
from .foundation import (
    DAY,
    ORIGIN,
    VISITOR,
    MarketingFunnelEntities,
    build_runtime,
    require,
    seed_reference,
)
from .journey import SessionPlan, sync_campaigns
from .progress import advance

__all__ = [
    "ORIGIN", "MarketingFunnelEntities", "build_runtime", "reconcile_reference", "run_happy_path",
    "seed_reference", "stop_campaign",
]


class ScriptedJourney:
    """The canonical visitor's journey, read from the configuration."""

    def __init__(self, config) -> None:
        self.config = config

    def _plan(self, day: int, now) -> SessionPlan:
        config = self.config
        source = config.visit_sources[config.visit_days.index(day)]
        conversion = config.conversion_kind if day == config.conversion_day else None
        return SessionPlan(day, now + config.session_start_offset, config.session_duration, source,
                           conversion)

    def first_session(self, now) -> SessionPlan:
        return self._plan(0, now)

    def later_session(self, day: int, now) -> SessionPlan | None:
        return self._plan(day, now) if day in self.config.visit_days else None

    def email_response(self, lead, ordinal: int) -> str:
        return self.config.email_responses[ordinal]

    def sales_decision(self, lead) -> str:
        return self.config.sales_decision


def reconcile_reference(persistence, engine, backend, config, entities: MarketingFunnelEntities) -> None:
    """One planning boundary: campaigns, then the canonical visitor."""
    sync_campaigns(persistence, engine, config)
    if config.auto_progress:
        visitor = require(persistence, VISITOR, entities.visitor_id)
        advance(persistence, engine, config, visitor, ScriptedJourney(config))


def run_happy_path(*, owner_id: str = "marketing-funnel-happy-path", days: int = 10, config=None):
    """Run the canonical journey through the job runner for ``days`` days."""
    from .definition import definition

    persistence = MemoryPersistence()
    job = SimulationJob(job_id=owner_id, definition=definition, persistence=persistence,
                        backend_factory=lambda at: SimPyBackend(origin=at))
    state = job.initialize({} if config is None else config)
    ticks = days * (DAY // definition.parse_config(config).tick_step)
    for index in range(ticks):
        job.run_trigger(trigger_id=f"{owner_id}-{index}")
    return persistence, state.bootstrap_state
