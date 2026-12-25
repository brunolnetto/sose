"""Storefront orders shipped from a warehouse network that keeps daily stock by SKU (#1027).

An opt-in composition of three ordinary jobs on one persistence and one tick
grid, extending :class:`~sose.examples.storefront_fulfillment.StorefrontFulfillment`:

- the storefront job places and releases orders, and Warehouse Fulfillment ships
  them (#1025), each order from one warehouse of the network, drawn per order;
- after each fulfillment trigger, :func:`publish_shipments` (#1026) turns every
  new ``ship`` into a ``warehouse_fulfillment.shipment_shipped`` v1 boundary
  message to ``warehouse_management``;
- the Warehouse Management job, configured with ``network``, then runs the same
  logical tick: it picks the shipped units, books receipts, transfers and cycle
  counts, and replenishes.

Every step is idempotent: a trigger retried, or the trio rebuilt on the same
persistence after a restart, continues where the durable state stands.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sose.backends.simpy import SimPyBackend
from sose.jobs.runner import SimulationJob

from .storefront_fulfillment import StorefrontFulfillment
from .warehouse_fulfillment.shipment_handoff import publish_shipments
from .warehouse_management.definition import definition as management_definition

__all__ = ["StorefrontFulfillmentNetwork"]


def _simpy(at):
    return SimPyBackend(origin=at)


class StorefrontFulfillmentNetwork:
    """The storefront and fulfillment pair, and the warehouse network that holds the stock."""

    # Only ProcuredFulfillmentNetwork (#1028) runs the P2P job a purchasing network needs.
    _purchases_through_p2p = False

    def __init__(self, persistence, *, storefront_job_id: str = "storefront",
                 fulfillment_job_id: str = "warehouse_fulfillment",
                 management_job_id: str = "warehouse_management",
                 backend_factory: Callable[[Any], Any] = _simpy) -> None:
        self.persistence = persistence
        self.pair = StorefrontFulfillment(persistence, storefront_job_id=storefront_job_id,
                                          fulfillment_job_id=fulfillment_job_id,
                                          backend_factory=backend_factory)
        self.management = SimulationJob(job_id=management_job_id, definition=management_definition,
                                        persistence=persistence, backend_factory=backend_factory)

    def initialize(self, *, storefront_config: dict | None = None, storefront_workload=None,
                   fulfillment_config: dict | None = None, management_config: dict | None = None) -> None:
        """Initialize the three jobs; shipments leave from the network's warehouses."""
        management = dict(management_config or {})
        management["network"] = management.get("network") or {}
        if management["network"].get("purchasing") is not None and not self._purchases_through_p2p:
            raise ValueError("network.purchasing needs a P2P job that buys the reorders: use "
                             "sose.examples.procured_network.ProcuredFulfillmentNetwork")
        parsed = management_definition.parse_config(management)
        fulfillment = dict(fulfillment_config or {})
        intake = dict(fulfillment.get("storefront_intake") or {})
        intake.setdefault("origin_warehouses", [w.name for w in parsed.network.warehouses])
        fulfillment["storefront_intake"] = intake
        self.pair.initialize(storefront_config=storefront_config, storefront_workload=storefront_workload,
                             fulfillment_config=fulfillment)
        store = self.pair.storefront.definition.parse_config(storefront_config)
        management.update(start_at=store.start_at, tick_step=store.tick_step)
        self.management.initialize(management)

    def run_trigger(self, trigger_id: str) -> None:
        """One storefront and fulfillment tick, its shipments published, then the same network tick."""
        self.pair.run_trigger(trigger_id)
        until = self.pair.fulfillment.state().logical_time
        publish_shipments(self.persistence, owner_id=self.pair.fulfillment.job_id, until=until,
                          destination=management_definition.name)
        self.management.run_trigger(trigger_id=f"{trigger_id}:network")
