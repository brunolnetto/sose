"""A producer-independent maintenance request, handed to MRO by boundary message (#1077).

A domain that owns assets (aircraft, vehicles, network equipment) asks MRO to
maintain one through one contract, ``mro.maintenance_requested`` v1, from the
asset owner to ``mro`` (ADR-0006). MRO opens a work order and reports its
completion back (``maintenance_handoff``).

A producer names one kind of durable transition of its own job (an entity type
and a trigger) and maps it to a :class:`MaintenanceRequest`;
:func:`publish_maintenance_requests` publishes each such transition once. Opt-in:
nothing runs unless a composition calls it.

The message is immutable and stable:

- identity: the asset owner's domain, its job (``owner_id``, as ADR-0017
  qualifies identities by owner), the request id (the entity of the transition)
  and the occurrence (``request``), so a retry or a second publication of the same
  request is the same message; the ``source_identity`` is
  ``<owner_id>/<request_id>``;
- causation: the durable transition event (``causation_kind`` is ``event``),
  with its correlation; ``produced_at`` is the transition time;
- payload: ``requester_owner`` (the asset owner's job), ``request_id`` and ``request_type`` (the owner's entity id and type
  of the request, so the export can check the reference), ``asset_id`` and ``asset_type`` (the owner's entity
  id and type of the asset), ``kind`` (``failure`` or ``scheduled``),
  ``reason`` (the owner's code) and ``requested_at``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from functools import partial

from sose.composition.model import BoundaryMessage
from sose.core.events import DomainEvent
from sose.core.identity import deterministic_id

from ..boundary_handoff import TransitionSource, pending_transitions, publish_transitions

__all__ = [
    "CONTRACT_NAME",
    "CONTRACT_VERSION",
    "DESTINATION",
    "KINDS",
    "MaintenanceRequest",
    "MaintenanceRequestSource",
    "maintenance_request_message",
    "maintenance_request_message_id",
    "pending_maintenance_requests",
    "publish_maintenance_requests",
]

CONTRACT_NAME = "mro.maintenance_requested"
CONTRACT_VERSION = 1
DESTINATION = "mro"
# The first producer, for the organization inventory (one producer per contract);
# any asset owner may request maintenance, named by its ``MaintenanceRequestSource``.
SOURCE_DOMAIN = "aviation"
OCCURRENCE = "request"
KINDS = ("failure", "scheduled")


@dataclass(frozen=True, slots=True)
class MaintenanceRequest:
    """One asset to maintain, and why."""

    asset_id: str
    asset_type: str
    kind: str
    reason: str

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise ValueError(f"a maintenance request is one of {KINDS}, not {self.kind!r}")
        if not (self.asset_id and self.asset_type and self.reason):
            raise ValueError("a maintenance request names its asset, the asset's type and a reason")


# (uow, entity, transition event) -> the request of that transition.
Request = Callable[[object, object, DomainEvent], MaintenanceRequest]


@dataclass(frozen=True, slots=True)
class MaintenanceRequestSource:
    """The transitions of one job of ``domain`` that request maintenance, and their request."""

    domain: str
    entity_type: str
    trigger: str
    request: Request


def owner_identity(owner_id: str, entity_id: str) -> str:
    """The owner-qualified source identity of an asset owner's entity (ADR-0017)."""
    return f"{owner_id}/{entity_id}"


def maintenance_request_message_id(source_domain: str, owner_id: str, request_id: str, *,
                                   destination: str = DESTINATION) -> str:
    """The message identity of job ``owner_id``'s request; ``BoundaryMessage.create`` derives the same."""
    return deterministic_id("boundary-message", source_domain, owner_identity(owner_id, request_id), CONTRACT_NAME,
                            CONTRACT_VERSION, destination, OCCURRENCE)


def maintenance_request_message(source_domain: str, request_type: str, request_id: str,
                                request: MaintenanceRequest, event: DomainEvent, *,
                                destination: str = DESTINATION) -> BoundaryMessage:
    """The boundary message of one request, caused by its transition ``event`` of the asset owner's job."""
    owner_id = event.owner_id
    return BoundaryMessage.create(
        contract_name=CONTRACT_NAME, contract_version=CONTRACT_VERSION,
        source_domain=source_domain, source_identity=owner_identity(owner_id, request_id),
        destination_domain=destination,
        occurrence_key=OCCURRENCE, correlation_id=event.correlation_id,
        causation_id=event.event_id, causation_kind="event", produced_at=event.occurred_at,
        payload={"requester_owner": owner_id, "request_id": request_id, "request_type": request_type,
                 "asset_id": request.asset_id, "asset_type": request.asset_type,
                 "kind": request.kind, "reason": request.reason, "requested_at": event.occurred_at.isoformat()},
    )


def _build(source: MaintenanceRequestSource, destination: str, uow, event: DomainEvent) -> BoundaryMessage:
    entity = uow.get_entity(source.entity_type, event.entity_id)
    return maintenance_request_message(source.domain, source.entity_type, entity.id,
                                       source.request(uow, entity, event), event, destination=destination)


def _handoff(source: MaintenanceRequestSource, owner_id: str, destination: str):
    transitions = TransitionSource(entity_type=source.entity_type, trigger=source.trigger, owner_id=owner_id,
                                   reader=(CONTRACT_NAME, source.domain, destination))
    return transitions, {"message_id": partial(maintenance_request_message_id, source.domain, owner_id,
                                               destination=destination),
                         "build": partial(_build, source, destination)}


def pending_maintenance_requests(persistence, source: MaintenanceRequestSource, *, owner_id: str, until: datetime,
                                 destination: str = DESTINATION) -> tuple[BoundaryMessage, ...]:
    """Messages of the requests of job ``owner_id`` up to ``until`` not yet published."""
    transitions, handoff = _handoff(source, owner_id, destination)
    return pending_transitions(persistence, transitions, until=until, **handoff)


def publish_maintenance_requests(persistence, source: MaintenanceRequestSource, *, owner_id: str, until: datetime,
                                 destination: str = DESTINATION) -> tuple[BoundaryMessage, ...]:
    """Publish every request of job ``owner_id`` up to ``until`` once; return the new messages.

    Idempotent: a request already published is skipped, and a publication retried
    after a crash finds the same message identity.
    """
    transitions, handoff = _handoff(source, owner_id, destination)
    return publish_transitions(persistence, transitions, until=until, **handoff)
