"""Canonical run of the Product usage domain (#731): one configured user's journey.

The user signs up at ``start_at``. At the first planning boundary its trial,
onboarding and activation open and its first session starts. On each configured
``visit_days`` day it holds one more session; on ``purchase_day`` it buys at the
end of that day's session. Nothing is sampled in this mode.
"""

from __future__ import annotations

from sose.backends.simpy import SimPyBackend
from sose.jobs.runner import SimulationJob
from sose.persistence.memory import MemoryPersistence

from .account import close_account, retire_feature
from .foundation import (
    DAY,
    ORIGIN,
    USER,
    ProductUsageEntities,
    build_runtime,
    day_index,
    require,
    seed_reference,
)
from .journey import (
    SessionPlan,
    can_purchase,
    enroll,
    ensure_first_session,
    first_day,
    plan_session,
)
from .progress import settle

__all__ = [
    "ORIGIN", "ProductUsageEntities", "build_runtime", "close_account", "reconcile_reference",
    "retire_feature", "run_happy_path", "seed_reference",
]


def _plan(persistence, engine, config, user_id: str, day: int, start_at) -> None:
    purchase = config.purchase_day == day and can_purchase(persistence, user_id)
    plan = SessionPlan(day, start_at, config.session_duration, config.session_features, purchase)
    plan_session(persistence, engine, config, user_id, plan)


def reconcile_reference(persistence, engine, backend, config, entities: ProductUsageEntities) -> None:
    """One planning boundary of the canonical user."""
    user = require(persistence, USER, entities.user_id)
    if user.state != "active" or not config.auto_progress:
        return
    now = engine.context.clock.now
    enroll(persistence, engine, config, user)
    ensure_first_session(persistence, engine, user.id,
                         lambda: _plan(persistence, engine, config, user.id, 0, now))
    settle(persistence, engine, config, user.id)
    if (now - config.start_at) % DAY:
        return
    day = day_index(config.start_at, now) - first_day(persistence, user.id)
    if day in config.visit_days:
        _plan(persistence, engine, config, user.id, day, now + config.session_start_offset)


def run_happy_path(*, owner_id: str = "product-usage-happy-path", days: int = 16, config=None):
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
