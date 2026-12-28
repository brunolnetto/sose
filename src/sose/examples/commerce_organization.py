"""One commerce organization: storefront, fulfillment, logistics, warehouse network and P2P (#1029).

An opt-in composition of five ordinary jobs on one persistence and one tick grid,
extending :class:`~sose.examples.procured_network.ProcuredFulfillmentNetwork`
(#1028) with the Logistics job of
:class:`~sose.examples.storefront_delivery.StorefrontDelivery` (#1026). Each trigger:

1. the storefront, Warehouse Fulfillment, P2P and Warehouse Management jobs run
   the trigger of :class:`ProcuredFulfillmentNetwork`: orders are released and
   shipped, the shipped units are picked from the network, reorders are bought
   from the suppliers and received;
2. every shipment that left by then is published to ``logistics``
   (:func:`~sose.examples.warehouse_fulfillment.shipment_handoff.publish_shipments`):
   each destination gets its own message per shipment, so the network and the
   carrier read the same departure under their own identities;
3. the Logistics job, configured with ``fulfillment_intake``, ticks at the same
   logical instant: it receives the shipments and records the readings and
   freight bills due;
4. every delivery so far becomes a ``logistics.shipment_delivered`` notice to the
   storefront (:func:`~sose.examples.logistics.delivery_notice.publish_delivery_notices`).

The storefront does not consume the notices yet, and no fulfillment exception (a
short pick) is fed back to it (#1054): its order keeps the delivery it assumed.
Both facts stay in the export, joined by the storefront order id.

Every step is idempotent and reads only durable state: a trigger retried, or the
five jobs rebuilt on the same persistence after a restart, continue where the
durable state stands.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sose.jobs.runner import SimulationJob

from .fulfillment_network import _simpy
from .logistics.definition import definition as logistics_definition
from .logistics.delivery_notice import publish_delivery_notices
from .procured_network import ProcuredFulfillmentNetwork
from .warehouse_fulfillment.shipment_handoff import publish_shipments

__all__ = ["CommerceOrganization"]


class CommerceOrganization(ProcuredFulfillmentNetwork):
    """The procured warehouse network, and the logistics job that delivers its shipments."""

    def __init__(self, persistence, *, storefront_job_id: str = "storefront",
                 fulfillment_job_id: str = "warehouse_fulfillment",
                 management_job_id: str = "warehouse_management", p2p_job_id: str = "p2p",
                 logistics_job_id: str = "logistics",
                 backend_factory: Callable[[Any], Any] = _simpy) -> None:
        super().__init__(persistence, storefront_job_id=storefront_job_id, fulfillment_job_id=fulfillment_job_id,
                         management_job_id=management_job_id, p2p_job_id=p2p_job_id,
                         backend_factory=backend_factory)
        self.logistics = SimulationJob(job_id=logistics_job_id, definition=logistics_definition,
                                       persistence=persistence, backend_factory=backend_factory)

    @property
    def jobs(self) -> tuple[SimulationJob, ...]:
        """The five jobs, in the order a trigger runs them."""
        return (self.pair.storefront, self.pair.fulfillment, self.p2p, self.management, self.logistics)

    def initialize(self, *, storefront_config: dict | None = None, storefront_workload=None,
                   fulfillment_config: dict | None = None, management_config: dict | None = None,
                   p2p_config: dict | None = None, logistics_config: dict | None = None) -> None:
        """Initialize the five jobs; every job takes the storefront's tick grid."""
        super().initialize(storefront_config=storefront_config, storefront_workload=storefront_workload,
                           fulfillment_config=fulfillment_config, management_config=management_config,
                           p2p_config=p2p_config)
        store = self.pair.storefront.definition.parse_config(storefront_config)
        logistics = dict(logistics_config or {})
        logistics["fulfillment_intake"] = logistics.get("fulfillment_intake") or {}
        logistics.update(start_at=store.start_at, tick_step=store.tick_step)
        self.logistics.initialize(logistics)

    def run_trigger(self, trigger_id: str) -> None:
        """One trigger of the procured network, its shipments published, then the same logistics tick."""
        super().run_trigger(trigger_id)
        publish_shipments(self.persistence, owner_id=self.pair.fulfillment.job_id,
                          until=self.pair.fulfillment.state().logical_time)
        result = self.logistics.run_trigger(trigger_id=f"{trigger_id}:logistics")
        publish_delivery_notices(self.persistence, owner_id=self.logistics.job_id, until=result.logical_time)
