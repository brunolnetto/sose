"""Canonical run of the Storefront domain (#737): the configured scripted sessions.

Seeding lists the SKUs. A scripted session starts at the first planning boundary
at or after ``start_at + start_offset`` and then follows its script, one action a
step; sessions that act at the same boundary act in (start offset, key) order.
What follows a placed order is the script's ``after_purchase``. Nothing is
sampled in this mode.
"""

from __future__ import annotations

from dataclasses import dataclass

from sose.backends.simpy import SimPyBackend
from sose.core.entity_reads import entity_reads_of
from sose.jobs.runner import SimulationJob
from sose.persistence.memory import MemoryPersistence

from .assortment import seed_assortment
from .foundation import SESSION, act, require, seed_listings, session_id, sku_id
from .script import Action, parse_action, parse_after_purchase
from .shopping import start, step


@dataclass(frozen=True, slots=True)
class StorefrontEntities:
    """The listings seeded for the canonical run."""

    sku_ids: tuple[str, ...]


def seed_reference(persistence, config, owner_id: str) -> StorefrontEntities:
    listings = seed_listings(persistence, owner_id=owner_id, now=config.start_at, skus=config.skus)
    seed_assortment(persistence, owner_id=owner_id, config=config)
    return StorefrontEntities(listings)


def _scripted(scripted):
    def choose(persistence, session, index: int) -> tuple[Action, Action | None]:
        if index >= len(scripted.actions):
            return Action("leave"), None
        action = parse_action(scripted.actions[index])
        return action, parse_after_purchase(scripted.after_purchase) if action.kind == "authorize" else None
    return choose


def _advance(persistence, engine, config, scripted) -> None:
    persistence = entity_reads_of(persistence)
    session = persistence.entity(SESSION, session_id(scripted.key))
    if session is None or session.state == "scheduled":
        if engine.context.clock.now < config.start_at + scripted.start_offset:
            return
        start(persistence, engine, scripted.key)
    step(persistence, engine, config, scripted.key, _scripted(scripted))


def reconcile_reference(persistence, engine, backend, config, entities: StorefrontEntities) -> None:
    """One planning boundary of the scripted sessions."""
    for scripted in sorted(config.sessions, key=lambda s: (s.start_offset, s.key)):
        _advance(persistence, engine, config, scripted)


def delist(persistence, engine, key: str):
    """The storefront stops selling ``key``: later checkouts of it are refused (``delisted``)."""
    listing = require(persistence, "storefront_sku", sku_id(key))
    return act(engine, listing, "delist", session=listing.id, step=0)


def run_happy_path(*, owner_id: str = "storefront-happy-path", ticks: int = 48, config=None):
    """Run the canonical sessions through the job runner for ``ticks`` ticks."""
    from .definition import definition

    persistence = MemoryPersistence()
    job = SimulationJob(job_id=owner_id, definition=definition, persistence=persistence,
                        backend_factory=lambda at: SimPyBackend(origin=at))
    job.initialize({} if config is None else config)
    for index in range(ticks):
        job.run_trigger(trigger_id=f"{owner_id}-{index}")
    return persistence


__all__ = ["StorefrontEntities", "delist", "reconcile_reference", "run_happy_path",
           "seed_reference"]
