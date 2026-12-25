"""Storefront orders fulfilled by Warehouse Fulfillment and delivered by Logistics (#1026).

An opt-in chain of three ordinary jobs on one persistence, extending
:class:`~sose.examples.storefront_fulfillment.StorefrontFulfillment`:

- the storefront job places and releases orders, and every release becomes a
  ``storefront.order_released`` boundary message (#1025);
- the fulfillment job ships them; after its tick, :func:`publish_shipments`
  turns every shipment that left into a ``warehouse_fulfillment.shipment_shipped``
  boundary message (ADR-0006);
- the logistics job, configured with ``fulfillment_intake``, then runs the same
  logical tick: it receives every shipment that left by then and records the
  readings and freight bills due; after its tick, :func:`publish_delivery_notices`
  turns every delivery into a ``logistics.shipment_delivered`` message for the
  storefront.

The three jobs share one tick grid (``start_at`` and ``tick_step``), and every
producer runs ahead of its consumer. Every step is idempotent: a trigger
retried, or the chain rebuilt on the same persistence after a restart,
continues where the durable state stands.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sose.jobs.runner import SimulationJob

from .logistics.definition import definition as logistics_definition
from .logistics.delivery_notice import publish_delivery_notices
from .storefront.definition import definition as storefront_definition
from .storefront_fulfillment import StorefrontFulfillment, _simpy
from .warehouse_fulfillment.shipment_handoff import publish_shipments

__all__ = ["StorefrontDelivery"]


class StorefrontDelivery(StorefrontFulfillment):
    """The storefront and fulfillment pair, and the logistics job that delivers its shipments."""

    def __init__(self, persistence, *, storefront_job_id: str = "storefront",
                 fulfillment_job_id: str = "warehouse_fulfillment", logistics_job_id: str = "logistics",
                 backend_factory: Callable[[Any], Any] = _simpy) -> None:
        super().__init__(persistence, storefront_job_id=storefront_job_id,
                         fulfillment_job_id=fulfillment_job_id, backend_factory=backend_factory)
        self.logistics = SimulationJob(job_id=logistics_job_id, definition=logistics_definition,
                                       persistence=persistence, backend_factory=backend_factory)

    def initialize(self, *, storefront_config: dict | None = None, storefront_workload=None,
                   fulfillment_config: dict | None = None, logistics_config: dict | None = None) -> None:
        """Initialize the three jobs; fulfillment and logistics take the storefront's tick grid."""
        super().initialize(storefront_config=storefront_config, storefront_workload=storefront_workload,
                           fulfillment_config=fulfillment_config)
        store = storefront_definition.parse_config(storefront_config)
        logistics = dict(logistics_config or {})
        logistics["fulfillment_intake"] = logistics.get("fulfillment_intake") or {}
        logistics.update(start_at=store.start_at, tick_step=store.tick_step)
        self.logistics.initialize(logistics)

    def run_trigger(self, trigger_id: str) -> None:
        """One storefront and fulfillment tick, its shipments published, then the same logistics tick."""
        super().run_trigger(trigger_id)
        publish_shipments(self.persistence, owner_id=self.fulfillment.job_id,
                          until=self.fulfillment.state().logical_time)
        result = self.logistics.run_trigger(trigger_id=f"{trigger_id}:logistics")
        publish_delivery_notices(self.persistence, owner_id=self.logistics.job_id, until=result.logical_time)
