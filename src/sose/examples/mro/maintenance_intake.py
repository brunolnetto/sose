"""Maintenance requests of asset owners, opened as MRO work orders (#1077, ADR-0006).

Opt-in with ``maintenance_intake``, which replaces the canonical reference work
order: the job seeds nothing, and each tick consumes every
``mro.maintenance_requested`` v1 message (``maintenance_request``) from a domain
of ``maintenance_intake.sources`` produced by now, once, in production order
across the sources, through the durable boundary protocol (claim, consume,
acknowledge). The consumption creates the request's ``mro_maintenance_order`` in
the same transaction, at the tick's instant:

- it is ``opened`` at once, and ``completed`` the repair time of its kind later
  (``failure_repair_time`` or ``scheduled_repair_time``), at ``due_at``;
- no draw: the repair time is a fixed, assumed parameter.

The opening and the completion are durable work scheduled in the consumption
transaction; the opening runs at once after the commit, and a recovered tick runs
it at the same instant after a crash. The completion is reported back to the
asset owner by ``maintenance_handoff``.

Every value here is an assumed model parameter (EvidenceClass ``assumed``).
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from pydantic import BaseModel, ConfigDict, Field, field_validator
from statemachine import State, StateChart

from sose.core.durable import DurableScheduledItem
from sose.core.identity import deterministic_id
from sose.domain.entity import Entity
from sose.domain.registry import EntityType
from sose.probability import probabilistic_transitions

from ..boundary_handoff import consume_delivery, due_deliveries_from
from . import maintenance_request
from .maintenance_request import KINDS

ORDER_TYPE = "mro_maintenance_order"
CONTRACT = (maintenance_request.CONTRACT_NAME, maintenance_request.CONTRACT_VERSION)
DOMAIN = "mro"
KEY_PREFIX = "mro-intake"
PENDING = "pending"
_DOMAIN_NAME = r"^[a-z][a-z0-9_]*$"

__all__ = ["CONTRACT", "ORDER_TYPE", "MaintenanceIntake", "maintenance_order_id", "reconcile_maintenance",
           "register_maintenance_type"]


class MaintenanceIntake(BaseModel):
    """The asset owners MRO maintains for, and the repair time of each kind of request."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    sources: tuple[str, ...] = Field(min_length=1)
    failure_repair_time: timedelta = Field(default=timedelta(hours=8), gt=timedelta(0))
    scheduled_repair_time: timedelta = Field(default=timedelta(hours=4), gt=timedelta(0))

    @field_validator("sources")
    @classmethod
    def _unique_domains(cls, sources: tuple[str, ...]) -> tuple[str, ...]:
        for source in sources:
            if not re.fullmatch(_DOMAIN_NAME, source):
                raise ValueError(f"sources names a domain, not {source!r}")
        if len(set(sources)) != len(sources):
            raise ValueError("sources must not repeat a domain")
        return sources

    def repair_time(self, kind: str) -> timedelta:
        return self.failure_repair_time if kind == "failure" else self.scheduled_repair_time


@probabilistic_transitions({}, excluded_events={"open", "complete"})
class MaintenanceOrderChart(StateChart):
    allow_event_without_transition = False

    pending = State(initial=True)
    opened = State()
    completed = State(final=True)

    open = pending.to(opened)
    complete = opened.to(completed)


def register_maintenance_type(registry) -> None:
    registry.register(EntityType(ORDER_TYPE, MaintenanceOrderChart))


def _key(owner_id: str, source_domain: str, requester_owner: str, request_id: str) -> tuple[str, ...]:
    # Owner-qualified (ADR-0017): the MRO job, and the asset owner's domain and job.
    return (KEY_PREFIX, "order", owner_id, source_domain, requester_owner, request_id)


def maintenance_order_id(owner_id: str, source_domain: str, requester_owner: str, request_id: str) -> str:
    """The id of MRO job ``owner_id``'s work order for ``request_id`` of job ``requester_owner``."""
    return deterministic_id("entity", ORDER_TYPE, *_key(owner_id, source_domain, requester_owner, request_id))


class _Open:
    """The boundary handler: open one work order inside the consumption transaction."""

    def __init__(self, engine, intake: MaintenanceIntake) -> None:
        self.engine, self.intake = engine, intake
        self.announcements: list[DurableScheduledItem] = []

    def _command(self, order: Entity, event: str, due_at: datetime, correlation_id: str):
        return self.engine.context.commands.create(event, target=order, due_at=due_at, correlation_id=correlation_id,
                                                   key=(KEY_PREFIX, order.id, event))

    def __call__(self, message, uow) -> str:
        payload = message.payload()
        request_id, kind = str(payload["request_id"]), payload["kind"]
        if kind not in KINDS:
            raise ValueError(f"maintenance request {request_id} of {message.source_domain} is {kind!r}, "
                             f"not one of {KINDS}")
        now = self.engine.context.clock.now
        due_at = now + self.intake.repair_time(kind)
        requester_owner = str(payload["requester_owner"])
        order = self.engine.context.entities.create(
            Entity, key=_key(self.engine.owner_id, message.source_domain, requester_owner, request_id),
            entity_type=ORDER_TYPE,
            state=PENDING, attributes={
                "requester_domain": message.source_domain, "requester_owner": requester_owner,
                "request_id": request_id,
                "request_type": str(payload["request_type"]),
                "message_id": message.message_id, "asset_id": str(payload["asset_id"]),
                "asset_type": str(payload["asset_type"]), "kind": kind, "reason": str(payload["reason"]),
                "requested_at": str(payload["requested_at"]), "opened_at": now.isoformat(),
                "due_at": due_at.isoformat()})
        uow.save_entity(order)
        opening = self._command(order, "open", now, message.correlation_id)
        works = self.engine.scheduler.schedule_in(
            uow, (opening, self._command(order, "complete", due_at, message.correlation_id)))
        self.announcements.append(DurableScheduledItem(work=works[0], command=opening))
        return order.id


def reconcile_maintenance(persistence, engine, config) -> None:
    """Open a work order for every request of ``maintenance_intake.sources`` delivered by now."""
    intake = config.maintenance_intake
    for _produced_at, delivery in due_deliveries_from(persistence, engine.context.clock.now, domain=DOMAIN,
                                                      contract=CONTRACT, sources=intake.sources):
        with persistence.transaction() as uow:
            source = uow.get_boundary_message(delivery.message_id).source_domain
        consume_delivery(persistence, engine, delivery, domain=DOMAIN, contract=CONTRACT, source_domain=source,
                         handler=_Open(engine, intake), duration=config.tick_step)
