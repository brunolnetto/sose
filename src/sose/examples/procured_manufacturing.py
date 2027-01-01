"""A manufacturing plant whose raw material is bought by a supplier population (#1077).

An opt-in composition of two ordinary jobs on one persistence and one tick grid:
a Manufacturing job without ``auto_seed_material`` and with ``purchasing``, and a
Procure-to-Pay job with ``population`` and ``material_intake`` (sources
``manufacturing``). Each trigger:

1. the Manufacturing job ticks: it first consumes the receipts and declines P2P
   reported (a receipt stocks the lot and releases the waiting order, a decline
   cancels it), then a released production order without raw material waits for
   it (``wait_for_material``);
2. every production order that waited by then is published to ``p2p`` as a
   ``p2p.material_requested`` v1 demand
   (:func:`~sose.examples.manufacturing.material_request_handoff.publish_material_requests`);
3. the P2P job ticks at the same logical instant: it receives the requisitions due
   by now and buys each new demand from a supplier under contract;
4. every receipt and every declined requisition so far is published back to
   ``manufacturing`` (:mod:`sose.examples.p2p.requisition_handoff`), which consumes
   them at its next tick (:mod:`sose.examples.manufacturing.material_intake`).

Every step is
idempotent and reads only durable state: a trigger retried, or the jobs rebuilt
on the same persistence after a restart, continue where the durable state stands.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sose.jobs.runner import SimulationJob

from .fulfillment_network import _simpy
from .manufacturing.definition import definition as manufacturing_definition
from .manufacturing.material_request_handoff import SOURCE_DOMAIN, publish_material_requests
from .p2p.definition import definition as p2p_definition
from .p2p.requisition_handoff import publish_material_declines, publish_material_receipts

__all__ = ["ProcuredManufacturing"]


class ProcuredManufacturing:
    """A Manufacturing job and the P2P job that buys the raw material it waits for."""

    def __init__(self, persistence, *, manufacturing_job_id: str = "manufacturing", p2p_job_id: str = "p2p",
                 backend_factory: Callable[[Any], Any] = _simpy) -> None:
        self.persistence = persistence
        self.manufacturing = SimulationJob(job_id=manufacturing_job_id, definition=manufacturing_definition,
                                           persistence=persistence, backend_factory=backend_factory)
        self.p2p = SimulationJob(job_id=p2p_job_id, definition=p2p_definition, persistence=persistence,
                                 backend_factory=backend_factory)

    @property
    def jobs(self) -> tuple[SimulationJob, ...]:
        """The two jobs, in the order a trigger runs them."""
        return (self.manufacturing, self.p2p)

    def initialize(self, *, manufacturing_config: dict | None = None, p2p_config: dict | None = None) -> None:
        """Initialize both jobs on the plant's tick grid; P2P buys the plant's material requests."""
        plant = dict(manufacturing_config or {})
        if plant.get("auto_seed_material", False):
            raise ValueError("manufacturing_config.auto_seed_material stocks the raw material itself: "
                             "the plant would never request it")
        plant["auto_seed_material"] = False
        plant["purchasing"] = p2p_definition.name
        parsed = manufacturing_definition.parse_config(plant)
        procurement = dict(p2p_config or {})
        procurement["population"] = procurement.get("population") or {}
        intake = dict(procurement.get("material_intake") or {})
        intake["sources"] = [SOURCE_DOMAIN]
        procurement["material_intake"] = intake
        procurement.update(start_at=parsed.start_at, tick_step=parsed.tick_step)
        self.manufacturing.initialize(plant)
        self.p2p.initialize(procurement)

    def run_trigger(self, trigger_id: str) -> None:
        """One plant tick, its requests published, the same P2P tick, and its outcomes published back."""
        self.manufacturing.run_trigger(trigger_id=trigger_id)
        publish_material_requests(self.persistence, owner_id=self.manufacturing.job_id,
                                  until=self.manufacturing.state().logical_time, destination=p2p_definition.name)
        self.p2p.run_trigger(trigger_id=f"{trigger_id}:p2p")
        for publish in (publish_material_receipts, publish_material_declines):
            publish(self.persistence, owner_id=self.p2p.job_id, until=self.p2p.state().logical_time,
                    destination=SOURCE_DOMAIN)
