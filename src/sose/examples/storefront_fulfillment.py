"""Storefront orders fulfilled by Warehouse Fulfillment, one boundary message per release (#1025).

An opt-in pairing of two ordinary jobs on one persistence, with no
``order_to_cash`` in between (that composition is a later opt-in):

- the storefront job, usually in workload mode, places and releases orders;
- after each storefront trigger, :func:`publish_releases` turns every new
  ``release`` into a ``storefront.order_released`` boundary message (ADR-0006);
- the fulfillment job, configured with ``storefront_intake``, then runs the same
  logical tick and receives every release produced by then.

The producer always runs ahead of the consumer, and both jobs share one tick
grid (``start_at`` and ``tick_step``), so a release is received at the end of
the tick it happens in. Every step is idempotent: a trigger retried, or the
pair rebuilt on the same persistence after a restart, continues where the
durable state stands.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sose.backends.simpy import SimPyBackend
from sose.jobs.runner import SimulationJob

from .storefront.definition import definition as storefront_definition
from .storefront.release_handoff import publish_releases
from .warehouse_fulfillment.definition import definition as fulfillment_definition

__all__ = ["StorefrontFulfillment"]


def _simpy(at):
    return SimPyBackend(origin=at)


class StorefrontFulfillment:
    """The storefront job and the fulfillment job it hands its released orders to."""

    def __init__(self, persistence, *, storefront_job_id: str = "storefront",
                 fulfillment_job_id: str = "warehouse_fulfillment",
                 backend_factory: Callable[[Any], Any] = _simpy) -> None:
        self.persistence = persistence
        self.storefront = SimulationJob(job_id=storefront_job_id, definition=storefront_definition,
                                        persistence=persistence, backend_factory=backend_factory)
        self.fulfillment = SimulationJob(job_id=fulfillment_job_id, definition=fulfillment_definition,
                                         persistence=persistence, backend_factory=backend_factory)

    def initialize(self, *, storefront_config: dict | None = None, storefront_workload=None,
                   fulfillment_config: dict | None = None) -> None:
        """Initialize both jobs; the fulfillment job takes the storefront's tick grid."""
        store = storefront_definition.parse_config(storefront_config)
        fulfillment = dict(fulfillment_config or {})
        fulfillment["storefront_intake"] = fulfillment.get("storefront_intake") or {}
        fulfillment.update(start_at=store.start_at, tick_step=store.tick_step)
        self.storefront.initialize(store, workload=storefront_workload)
        self.fulfillment.initialize(fulfillment)

    def run_trigger(self, trigger_id: str) -> None:
        """One storefront tick, its releases published, then the same fulfillment tick."""
        result = self.storefront.run_trigger(trigger_id=f"{trigger_id}:storefront")
        publish_releases(self.persistence, owner_id=self.storefront.job_id, until=result.logical_time)
        self.fulfillment.run_trigger(trigger_id=f"{trigger_id}:fulfillment")
