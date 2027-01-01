"""Aircraft grounded by a failed inspection, maintained by MRO through boundary messages (#1077).

Opt-in with ``maintenance_provider``: the aircraft is then maintained by the named
MRO domain, which replaces the in-house AOG work order (ADR-0006: the composition
replaces the local owner, it does not mirror it).

- Egress, :func:`publish_maintenance_requests`: an inspection's
  ``fail_inspection`` transition becomes one ``mro.maintenance_requested`` v1
  request (:mod:`sose.examples.mro.maintenance_request`) from ``aviation``: the
  request id is the inspection, the asset the flight's aircraft, the kind
  ``failure`` and the reason ``failed_inspection``. Nothing runs unless a
  composition calls it.
- Intake, :func:`reconcile_completions`, in the job's tick: every
  ``mro.maintenance_completed`` v1 message from the provider produced by now is
  consumed once, in production order, through the durable boundary protocol (a
  completion of another job's request, by ``requester_owner``, is left to it). The
  consumption checks that it answers a failed inspection of a grounded aircraft
  and schedules, in the same transaction and at the tick's instant, the
  aircraft's ``start_maintenance`` and ``finish_maintenance`` and the flight's
  release; they run at once after the commit, and a recovered tick runs them at
  the same instant after a crash. The rotation then continues.
"""

from __future__ import annotations

from datetime import datetime

from sose.composition.model import BoundaryMessage
from sose.core.durable import DurableScheduledItem

from ..boundary_handoff import consume_delivery, due_deliveries
from ..mro import maintenance_request
from ..mro.maintenance_handoff import CONTRACT_NAME as COMPLETED
from ..mro.maintenance_handoff import CONTRACT_VERSION as COMPLETED_VERSION
from ..mro.maintenance_request import DESTINATION, MaintenanceRequest, MaintenanceRequestSource
from .simulation_runtime import flow_correlation_id

DOMAIN = "aviation"
INSPECTION_TYPE = "aviation_inspection"
AIRCRAFT_TYPE = "aviation_aircraft"
FLIGHT_TYPE = "aviation_flight"
CONTRACT = (COMPLETED, COMPLETED_VERSION)

__all__ = ["CONTRACT", "SOURCE", "publish_maintenance_requests", "reconcile_completions"]


def failed_inspection_request(uow, inspection, event) -> MaintenanceRequest:
    """The aircraft of the inspected flight, to repair after a failed inspection."""
    flight = uow.get_entity(FLIGHT_TYPE, inspection.attributes["flight_id"])
    return MaintenanceRequest(asset_id=flight.attributes["aircraft_id"], asset_type=AIRCRAFT_TYPE, kind="failure",
                              reason="failed_inspection")


SOURCE = MaintenanceRequestSource(domain=DOMAIN, entity_type=INSPECTION_TYPE, trigger="fail_inspection",
                                  request=failed_inspection_request)


def publish_maintenance_requests(persistence, *, owner_id: str, until: datetime,
                                 destination: str = DESTINATION) -> tuple[BoundaryMessage, ...]:
    """Publish the maintenance request of every inspection of job ``owner_id`` that failed by ``until``."""
    return maintenance_request.publish_maintenance_requests(persistence, SOURCE, owner_id=owner_id, until=until,
                                                            destination=destination)


class _Return:
    """The boundary handler: return the maintained aircraft to service inside the consumption transaction."""

    def __init__(self, engine) -> None:
        self.engine = engine
        self.announcements: list[DurableScheduledItem] = []

    def _grounded(self, payload, uow):
        request_id, asset_id = str(payload["request_id"]), str(payload["asset_id"])
        inspection = uow.get_entity(INSPECTION_TYPE, request_id)
        if inspection is None or inspection.state != "failed":
            raise ValueError(f"maintenance completion answers {request_id}, which is not a failed inspection")
        flight = uow.get_entity(FLIGHT_TYPE, inspection.attributes["flight_id"])
        aircraft = uow.get_entity(AIRCRAFT_TYPE, asset_id)
        if aircraft is None or aircraft.state != "aog" or flight.attributes["aircraft_id"] != asset_id:
            raise ValueError(f"maintenance completion of {request_id} names {asset_id}, which is not the "
                             "grounded aircraft of the inspected flight")
        return inspection, flight, aircraft

    def __call__(self, message, uow) -> str:
        inspection, flight, aircraft = self._grounded(message.payload(), uow)
        now = self.engine.context.clock.now
        correlation_id = flow_correlation_id(aircraft.id)
        create = self.engine.context.commands.create
        commands = tuple(
            create(trigger, target=target, due_at=now, correlation_id=correlation_id,
                   key=("aviation-mro", inspection.id, target.id, trigger))
            for target, trigger in ((aircraft, "start_maintenance"), (aircraft, "finish_maintenance"),
                                    (flight, "release")))
        works = self.engine.scheduler.schedule_in(uow, commands)
        self.announcements.extend(DurableScheduledItem(work=work, command=command)
                                  for work, command in zip(works, commands, strict=True))
        return inspection.id


def _addressed_to(persistence, delivery, owner_id: str) -> bool:
    """Whether the outcome answers a request of job ``owner_id`` (ADR-0017): another job's is left to it."""
    with persistence.transaction() as uow:
        return uow.get_boundary_message(delivery.message_id).payload()["requester_owner"] == owner_id


def reconcile_completions(persistence, engine, config) -> None:
    """Return to service every aircraft whose maintenance the provider completed by now."""
    provider = config.maintenance_provider
    for _produced_at, delivery in due_deliveries(persistence, engine.context.clock.now, domain=DOMAIN,
                                                 contract=CONTRACT, source_domain=provider):
        if not _addressed_to(persistence, delivery, engine.owner_id):
            continue
        consume_delivery(persistence, engine, delivery, domain=DOMAIN, contract=CONTRACT, source_domain=provider,
                         handler=_Return(engine), duration=config.tick_step)
