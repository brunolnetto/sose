"""An aircraft rotation whose grounded aircraft are maintained by MRO (#1077).

An opt-in composition of two ordinary jobs on one persistence and one tick grid:
an Aviation job with ``maintenance_provider`` (and ``inspection_fail``) and an MRO
job with ``maintenance_intake`` (sources ``aviation``). Each trigger:

1. the Aviation job ticks: it first returns to service every aircraft whose
   completion it received, then flies the rotation; a failed inspection grounds
   the aircraft (AOG);
2. every inspection that failed by then is published to ``mro`` as an
   ``mro.maintenance_requested`` v1 request
   (:func:`~sose.examples.aviation.maintenance_handoff.publish_maintenance_requests`);
3. the MRO job ticks at the same logical instant: it completes the work orders due
   by now and opens one for each new request;
4. every completion so far is published back to ``aviation``
   (:func:`~sose.examples.mro.maintenance_handoff.publish_completions`), which
   consumes it at its next tick.

Every step is idempotent and reads only durable state: a trigger retried, or the
jobs rebuilt on the same persistence after a restart, continue where the durable
state stands.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sose.jobs.runner import SimulationJob

from .aviation.definition import definition as aviation_definition
from .aviation.maintenance_handoff import DOMAIN as AVIATION
from .aviation.maintenance_handoff import publish_maintenance_requests
from .fulfillment_network import _simpy
from .mro.definition import definition as mro_definition
from .mro.maintenance_handoff import publish_completions

__all__ = ["MaintainedFleet"]


class MaintainedFleet:
    """An Aviation job and the MRO job that maintains its grounded aircraft."""

    def __init__(self, persistence, *, aviation_job_id: str = "aviation", mro_job_id: str = "mro",
                 backend_factory: Callable[[Any], Any] = _simpy) -> None:
        self.persistence = persistence
        self.aviation = SimulationJob(job_id=aviation_job_id, definition=aviation_definition,
                                      persistence=persistence, backend_factory=backend_factory)
        self.mro = SimulationJob(job_id=mro_job_id, definition=mro_definition, persistence=persistence,
                                 backend_factory=backend_factory)

    @property
    def jobs(self) -> tuple[SimulationJob, ...]:
        """The two jobs, in the order a trigger runs them."""
        return (self.aviation, self.mro)

    def initialize(self, *, aviation_config: dict | None = None, mro_config: dict | None = None) -> None:
        """Initialize both jobs on the rotation's tick grid; MRO maintains the aircraft the rotation grounds."""
        fleet = dict(aviation_config or {})
        fleet.setdefault("inspection_fail", True)
        fleet["maintenance_provider"] = mro_definition.name
        parsed = aviation_definition.parse_config(fleet)
        maintenance = dict(mro_config or {})
        intake = dict(maintenance.get("maintenance_intake") or {})
        intake["sources"] = [AVIATION]
        maintenance["maintenance_intake"] = intake
        maintenance.update(start_at=parsed.start_at, tick_step=parsed.tick_step)
        self.aviation.initialize(fleet)
        self.mro.initialize(maintenance)

    def run_trigger(self, trigger_id: str) -> None:
        """One rotation tick, its requests published, the same MRO tick, and its completions published back."""
        self.aviation.run_trigger(trigger_id=trigger_id)
        publish_maintenance_requests(self.persistence, owner_id=self.aviation.job_id,
                                     until=self.aviation.state().logical_time, destination=mro_definition.name)
        self.mro.run_trigger(trigger_id=f"{trigger_id}:mro")
        publish_completions(self.persistence, owner_id=self.mro.job_id, until=self.mro.state().logical_time,
                            destination=AVIATION)
