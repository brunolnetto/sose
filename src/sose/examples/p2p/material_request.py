"""A producer-independent request for material, handed to Procure-to-Pay by boundary message (#1077).

Any domain that consumes material (manufacturing, construction, hospitals, MRO)
requests it through one contract, ``p2p.material_requested`` v1, from the
requesting domain to ``p2p`` (ADR-0006). The warehouse network keeps its own
``warehouse_management.replenishment_ordered`` v1 (#1028): its message identities
and payload are part of the commerce export, and a second contract next to it
keeps them byte for byte.

A producer names one kind of durable transition of its own job (an entity type
and a trigger) and maps the transition's entity to a :class:`MaterialDemand`;
:func:`publish_material_requests` publishes each such transition once. Opt-in:
nothing runs unless a composition calls it.

The message is immutable and stable:

- identity: the requesting domain, the requesting job (its ``owner_id``, as
  ADR-0017 qualifies identities by owner: two jobs of one domain never share a
  demand), the demand id and the occurrence (``request``), so a retry or a second
  publication of the same demand is the same message; the ``source_identity`` is
  ``<owner_id>/<demand_id>``;
- causation: the durable transition event (``causation_kind`` is ``event``),
  with its correlation; ``produced_at`` is the transition time;
- payload: ``requester_owner`` (the requesting job), ``demand_id`` and ``demand_type`` (the requester's entity id and
  type, so the export can check the reference), ``site`` (where the
  material is needed, null when the requester has no sites), ``material`` (the
  requester's material code), ``quantity`` (whole units, positive) and
  ``requested_at``.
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
    "MaterialDemand",
    "MaterialDemandSource",
    "material_request_message",
    "material_request_message_id",
    "pending_material_requests",
    "publish_material_requests",
]

CONTRACT_NAME = "p2p.material_requested"
CONTRACT_VERSION = 1
DESTINATION = "p2p"
# The first producer, for the organization inventory (one producer per contract);
# any domain may request material, named by its ``MaterialDemandSource``.
SOURCE_DOMAIN = "manufacturing"
OCCURRENCE = "request"


@dataclass(frozen=True, slots=True)
class MaterialDemand:
    """What a requester needs: ``quantity`` whole units of ``material`` at ``site``."""

    material: str
    quantity: int
    site: str | None = None

    def __post_init__(self) -> None:
        if not self.material:
            raise ValueError("a material demand names its material")
        if isinstance(self.quantity, bool) or not isinstance(self.quantity, int) or self.quantity <= 0:
            raise ValueError(f"a material demand asks for a positive whole quantity, not {self.quantity!r}")


# (uow, entity, transition event) -> the demand of that transition.
Demand = Callable[[object, object, DomainEvent], MaterialDemand]


@dataclass(frozen=True, slots=True)
class MaterialDemandSource:
    """The transitions of one job of ``domain`` that request material, and their demand."""

    domain: str
    entity_type: str
    trigger: str
    demand: Demand


def owner_identity(owner_id: str, entity_id: str) -> str:
    """The owner-qualified source identity of a requester's entity (ADR-0017)."""
    return f"{owner_id}/{entity_id}"


def material_request_message_id(source_domain: str, owner_id: str, demand_id: str, *,
                                destination: str = DESTINATION) -> str:
    """The message identity of job ``owner_id``'s demand; ``BoundaryMessage.create`` derives the same."""
    return deterministic_id("boundary-message", source_domain, owner_identity(owner_id, demand_id), CONTRACT_NAME,
                            CONTRACT_VERSION, destination, OCCURRENCE)


def material_request_message(source_domain: str, demand_type: str, demand_id: str, demand: MaterialDemand,
                             event: DomainEvent, *, destination: str = DESTINATION) -> BoundaryMessage:
    """The boundary message of one demand, caused by its transition ``event`` of the requesting job."""
    owner_id = event.owner_id
    return BoundaryMessage.create(
        contract_name=CONTRACT_NAME, contract_version=CONTRACT_VERSION,
        source_domain=source_domain, source_identity=owner_identity(owner_id, demand_id), destination_domain=destination,
        occurrence_key=OCCURRENCE, correlation_id=event.correlation_id,
        causation_id=event.event_id, causation_kind="event", produced_at=event.occurred_at,
        payload={"requester_owner": owner_id, "demand_id": demand_id, "demand_type": demand_type, "site": demand.site, "material": demand.material,
                 "quantity": demand.quantity, "requested_at": event.occurred_at.isoformat()},
    )


def _build(source: MaterialDemandSource, destination: str, uow, event: DomainEvent) -> BoundaryMessage:
    entity = uow.get_entity(source.entity_type, event.entity_id)
    return material_request_message(source.domain, source.entity_type, entity.id, source.demand(uow, entity, event),
                                    event, destination=destination)


def _handoff(source: MaterialDemandSource, owner_id: str, destination: str):
    transitions = TransitionSource(entity_type=source.entity_type, trigger=source.trigger, owner_id=owner_id,
                                   reader=(CONTRACT_NAME, source.domain, destination))
    return transitions, {"message_id": partial(material_request_message_id, source.domain, owner_id,
                                               destination=destination),
                         "build": partial(_build, source, destination)}


def pending_material_requests(persistence, source: MaterialDemandSource, *, owner_id: str, until: datetime,
                              destination: str = DESTINATION) -> tuple[BoundaryMessage, ...]:
    """Messages of the demands of job ``owner_id`` up to ``until`` not yet published."""
    transitions, handoff = _handoff(source, owner_id, destination)
    return pending_transitions(persistence, transitions, until=until, **handoff)


def publish_material_requests(persistence, source: MaterialDemandSource, *, owner_id: str, until: datetime,
                              destination: str = DESTINATION) -> tuple[BoundaryMessage, ...]:
    """Publish every demand of job ``owner_id`` up to ``until`` once; return the new messages.

    Idempotent: a demand already published is skipped, and a publication retried
    after a crash finds the same message identity.
    """
    transitions, handoff = _handoff(source, owner_id, destination)
    return publish_transitions(persistence, transitions, until=until, **handoff)
