"""A warehouse network whose supplier reorders are bought by a supplier population (#1028).

An opt-in composition of four ordinary jobs on one persistence and one tick grid,
extending :class:`~sose.examples.fulfillment_network.StorefrontFulfillmentNetwork`
(#1027) with a Procure-to-Pay job configured with ``population``. Each trigger:

1. the storefront and Warehouse Fulfillment tick, and the new shipments are
   published to ``warehouse_management``;
2. every reorder the network placed so far is published to ``p2p``
   (:func:`~sose.examples.warehouse_management.replenishment_handoff.publish_replenishments`);
3. the P2P job ticks at the same logical instant: it receives the purchase
   orders due by now and buys each new reorder from a supplier under contract;
4. every receipt and every declined purchase so far is published to
   ``warehouse_management`` (:func:`~sose.examples.p2p.receipt_handoff.publish_receipts`,
   :func:`~sose.examples.p2p.receipt_handoff.publish_declines`);
5. the Warehouse Management job, whose network's ``purchasing`` names the P2P job,
   ticks: it books those receipts at their receipt time, cancels the declined
   reorders, picks, counts and reorders.

A reorder placed at one tick is therefore bought at the next one; a declined one is
cancelled and placed again at that next tick, until a contract is in force. The P2P
job is initialized first: the network refuses a ``purchasing`` job that does not
exist yet, or that has no contract for a SKU its supplier replenishes. Every step is
idempotent, and the publications of steps 2 and 4 read only durable events: a
trigger retried, or the jobs rebuilt on the same persistence after a restart,
continue where the durable state stands.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sose.jobs.runner import SimulationJob

from .fulfillment_network import StorefrontFulfillmentNetwork, _simpy
from .p2p.definition import definition as p2p_definition
from .p2p.receipt_handoff import publish_declines, publish_receipts
from .warehouse_fulfillment.shipment_handoff import publish_shipments
from .warehouse_management.definition import definition as management_definition
from .warehouse_management.replenishment_handoff import publish_replenishments

__all__ = ["ProcuredFulfillmentNetwork"]


class ProcuredFulfillmentNetwork(StorefrontFulfillmentNetwork):
    """Storefront, fulfillment and warehouse network, with supplier reorders bought by P2P."""

    _purchases_through_p2p = True

    def __init__(self, persistence, *, storefront_job_id: str = "storefront",
                 fulfillment_job_id: str = "warehouse_fulfillment",
                 management_job_id: str = "warehouse_management", p2p_job_id: str = "p2p",
                 backend_factory: Callable[[Any], Any] = _simpy) -> None:
        super().__init__(persistence, storefront_job_id=storefront_job_id, fulfillment_job_id=fulfillment_job_id,
                         management_job_id=management_job_id, backend_factory=backend_factory)
        self.p2p = SimulationJob(job_id=p2p_job_id, definition=p2p_definition, persistence=persistence,
                                 backend_factory=backend_factory)

    def initialize(self, *, storefront_config: dict | None = None, storefront_workload=None,
                   fulfillment_config: dict | None = None, management_config: dict | None = None,
                   p2p_config: dict | None = None) -> None:
        """Initialize the four jobs, P2P first; the network's supplier reorders are purchased through it."""
        store = self.pair.storefront.definition.parse_config(storefront_config)
        procurement = dict(p2p_config or {})
        procurement["population"] = procurement.get("population") or {}
        procurement.update(start_at=store.start_at, tick_step=store.tick_step)
        self.p2p.initialize(procurement)
        management = dict(management_config or {})
        management["network"] = {**(management.get("network") or {}), "purchasing": self.p2p.job_id}
        super().initialize(storefront_config=storefront_config, storefront_workload=storefront_workload,
                           fulfillment_config=fulfillment_config, management_config=management)

    def run_trigger(self, trigger_id: str) -> None:
        """One storefront and fulfillment tick, then the same P2P tick and network tick."""
        self.pair.run_trigger(trigger_id)
        publish_shipments(self.persistence, owner_id=self.pair.fulfillment.job_id,
                          until=self.pair.fulfillment.state().logical_time, destination=management_definition.name)
        publish_replenishments(self.persistence, owner_id=self.management.job_id,
                               until=self.management.state().logical_time, destination=p2p_definition.name)
        self.p2p.run_trigger(trigger_id=f"{trigger_id}:p2p")
        for publish in (publish_receipts, publish_declines):
            publish(self.persistence, owner_id=self.p2p.job_id, until=self.p2p.state().logical_time,
                    destination=management_definition.name)
        self.management.run_trigger(trigger_id=f"{trigger_id}:network")
