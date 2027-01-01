"""Boundary egress and intake shared by the composed examples (#1042, ADR-0006).

Egress. A handoff turns one kind of durable transition (an entity type and a
trigger) of one job into boundary messages. Each publisher used to rescan the
whole event log on every tick and drop what it had published already, so a run's
cost grew with the square of its history. :func:`publish_transitions` reads the
log incrementally instead: per persistence object it remembers, in memory, how
far it has read (a position in the append-only log) and which matching events
were not due yet. With the ``event_log_reads`` capability
(:class:`~sose.persistence.base.EventLogReads`) a tick reads only the events
appended since; without it, the reader slices ``events()`` and the result is the
same.

Nothing new is persisted. The published messages stay the durable record: a
transition is published when its deterministic message is absent, exactly as
before, so a reader rebuilt after a restart (or on another persistence object)
starts from position 0, rescans once and continues where the durable state
stands. The position is remembered only once the messages it covers are
published, and :func:`pending_transitions` never moves it. A reader checks that
the event it last read still sits at its position; if not (the store was rebuilt
in place), it reads from the start again.

Intake. :func:`due_deliveries` and :func:`lease_delivery` are the consumer side
every intake used to copy: the unconsumed deliveries of one contract for a
domain, produced by now, in production order, and a fresh claim or the owner's
live claim left by an interrupted tick. The claim reads the one delivery it
leases (``BoundaryService.claim_delivery``), not every delivery.
"""

from __future__ import annotations

import weakref
from collections.abc import Callable, Hashable
from dataclasses import dataclass
from datetime import datetime

from sose.composition.boundary import BoundaryService
from sose.composition.model import BoundaryDelivery, BoundaryLease, BoundaryMessage, DeliveryStatus
from sose.core.capability import supports
from sose.core.events import DomainEvent
from sose.persistence.base import EventLogReads

TRANSITION = "entity.state_transition"

__all__ = [
    "TRANSITION",
    "BoundaryIdentityConflict",
    "TransitionSource",
    "due_deliveries",
    "entity_message",
    "lease_delivery",
    "pending_transitions",
    "publish_transitions",
    "source_identity",
]


@dataclass(frozen=True, slots=True)
class TransitionSource:
    """One kind of transition of one job, read for one destination.

    ``reader`` tells apart two handoffs of the same transitions (two destinations,
    or two contracts), so each keeps its own read position.
    """

    entity_type: str
    trigger: str
    owner_id: str
    reader: Hashable

    def matches(self, event: DomainEvent) -> bool:
        return (event.name == TRANSITION and event.entity_type == self.entity_type
                and event.owner_id == self.owner_id and event.payload.get("trigger") == self.trigger)


@dataclass(frozen=True, slots=True)
class _Cursor:
    position: int = 0  # events read so far
    last_event_id: str | None = None  # the event at position - 1
    waiting: tuple[DomainEvent, ...] = ()  # matching events read but not due yet


_START = _Cursor()
_CURSORS: weakref.WeakKeyDictionary[object, dict[TransitionSource, _Cursor]] = weakref.WeakKeyDictionary()


def _cursors(persistence) -> dict[TransitionSource, _Cursor]:
    try:
        return _CURSORS.setdefault(persistence, {})
    except TypeError:  # not weakly referenceable: every read starts over, as a scan would
        return {}


def _log_from(persistence, start: int) -> tuple[DomainEvent, ...]:
    if supports(persistence, EventLogReads):
        return persistence.events_from(start)
    return persistence.events()[start:]


def _new_events(persistence, cursor: _Cursor) -> tuple[_Cursor, tuple[DomainEvent, ...]]:
    """The events appended after ``cursor``, or the whole log when its last event moved."""
    if cursor.position:
        log = _log_from(persistence, cursor.position - 1)
        if log and log[0].event_id == cursor.last_event_id:
            return cursor, log[1:]
        cursor = _START
    return cursor, _log_from(persistence, 0)


def _due(persistence, source: TransitionSource, until: datetime) -> tuple[tuple[DomainEvent, ...], _Cursor]:
    """Matching events up to ``until`` in log order, and the cursor past them."""
    cursor, new = _new_events(persistence, _cursors(persistence).get(source, _START))
    candidates = (*cursor.waiting, *(event for event in new if source.matches(event)))
    due = tuple(event for event in candidates if event.occurred_at <= until)
    waiting = tuple(event for event in candidates if event.occurred_at > until)
    position = cursor.position + len(new)
    last = new[-1].event_id if new else cursor.last_event_id
    return due, _Cursor(position=position, last_event_id=last, waiting=waiting)


MessageId = Callable[[str], str]
Build = Callable[[object, DomainEvent], BoundaryMessage]


def entity_message(entity_type: str, make: Callable[[object, DomainEvent], BoundaryMessage]) -> Build:
    """A ``build`` that reads the transition's entity, of ``entity_type``, and makes its message."""
    def build(uow, event: DomainEvent) -> BoundaryMessage:
        return make(uow.get_entity(entity_type, event.entity_id), event)
    return build


def source_identity(owner_id: str, entity_id: str) -> str:
    """The owner-qualified identity of a producer entity in a shared contract's message (#1077).

    A shared contract has many producers whose entity ids may coincide; qualifying
    the entity by its producing job keeps their message identities apart, as
    ADR-0017 identities are owner-qualified.
    """
    return f"{owner_id}/{entity_id}"


class BoundaryIdentityConflict(ValueError):
    """A message identity is already held by the message of another fact (#1077)."""


def _unpublished(persistence, events, message_id: MessageId, build: Build) -> tuple[BoundaryMessage, ...]:
    """The messages of the events not yet published.

    A message already stored under an event's identity must be that event's: the
    same cause and instant. Another fact holding the identity is a conflict, never a
    silent skip, so a colliding producer cannot hide a fact.
    """
    messages = []
    with persistence.transaction() as uow:
        for event in events:
            stored = uow.get_boundary_message(message_id(event.entity_id))
            if stored is None:
                # Only a transition not yet published reads its entity.
                messages.append(build(uow, event))
            elif stored.causation_id != event.event_id or stored.produced_at != event.occurred_at:
                raise BoundaryIdentityConflict(
                    f"boundary message {stored.message_id} is held by cause {stored.causation_id} at "
                    f"{stored.produced_at.isoformat()}, not by transition {event.event_id} at "
                    f"{event.occurred_at.isoformat()}")
    return tuple(messages)


def pending_transitions(persistence, source: TransitionSource, *, until: datetime, message_id: MessageId,
                        build: Build) -> tuple[BoundaryMessage, ...]:
    """Messages of the ``source`` transitions up to ``until`` not yet published, in log order.

    ``message_id(entity_id)`` is the deterministic identity of an entity's message;
    ``build(uow, event)`` builds it. Reads only; the read position does not move.
    """
    due, _cursor = _due(persistence, source, until)
    return _unpublished(persistence, due, message_id, build)


def publish_transitions(persistence, source: TransitionSource, *, until: datetime, message_id: MessageId,
                        build: Build) -> tuple[BoundaryMessage, ...]:
    """Publish every ``source`` transition up to ``until`` once; return the new messages.

    Idempotent: a transition already published is skipped, and a publication
    retried after a crash finds the same message identity. An identity held by the
    message of another fact raises :class:`BoundaryIdentityConflict`.
    """
    due, cursor = _due(persistence, source, until)
    messages = _unpublished(persistence, due, message_id, build)
    service = BoundaryService(persistence)
    for message in messages:
        service.publish(message)
    _cursors(persistence)[source] = cursor
    return messages


def due_deliveries(persistence, now: datetime, *, domain: str, contract: tuple[str, int],
                   source_domain: str | None) -> list[tuple[datetime, BoundaryDelivery]]:
    """Unconsumed ``contract`` deliveries from ``source_domain`` to ``domain`` produced by ``now``.

    As (produced_at, delivery), in production order (ties by delivery id). A
    ``source_domain`` of None takes every producer: a shared consumer (#1077)
    does not depend on which domain sent the message.
    """
    with persistence.transaction() as uow:
        due = []
        for delivery in uow.boundary_deliveries():
            if (delivery.destination_domain != domain or delivery.status is DeliveryStatus.CONSUMED
                    or (delivery.contract_name, delivery.contract_version) != contract):
                continue
            message = uow.get_boundary_message(delivery.message_id)
            if source_domain in (None, message.source_domain) and message.produced_at <= now:
                due.append((message.produced_at, delivery.delivery_id, delivery))
    return [(produced_at, delivery) for produced_at, _id, delivery in sorted(due, key=lambda item: item[:2])]


def lease_delivery(service: BoundaryService, delivery, *, domain: str, contract: tuple[str, int],
                   owner_id: str, now, duration) -> BoundaryLease | None:
    """A fresh claim, or this owner's live claim left by an interrupted tick."""
    lease = service.claim_delivery(delivery_id=delivery.delivery_id, owner_id=owner_id, now=now,
                                   lease_duration=duration, destination_domain=domain,
                                   accepted_contracts=frozenset({contract}))
    if lease is not None or delivery.claim_owner_id != owner_id:
        return lease
    return BoundaryLease(delivery_id=delivery.delivery_id, message_id=delivery.message_id,
                         owner_id=owner_id, epoch=delivery.claim_epoch,
                         lease_expires_at=delivery.lease_expires_at)
