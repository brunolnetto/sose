"""Organization boundary fixtures and crash hooks for the #716 conformance tests.

Spawned child processes import this module, so it holds everything a worker needs
to rebuild the admitted organization, its router and the store: the three-component
definition of ``test_organization_boundary_backends`` (fulfillment -> warehouse ->
logistics), handlers that write a durable, countable logical effect, and a
persistence wrapper that crashes inside one named transactional window.
"""
from __future__ import annotations

import os
from collections import Counter
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from sose.composition.model import BoundaryLease, BoundaryMessage, DeliveryStatus
from sose.composition.organization_runtime import (
    OrganizationBoundaryConsumerRegistry,
    OrganizationBoundaryService,
)
from sose.core.events import DomainEvent
from sose.domain.entity import Entity
from tests.integration.sose.composition.test_organization_boundary_backends import (
    _DOMAINS,
    _OWNERS,
    REPLY,
    REQUEST,
    WF_OWNER,
    _catalog,
    _definition,
    _domain_contracts,
    _manifests,
)
from tests.support.faults import InjectedCrash

T0 = datetime(2026, 11, 30, 9, tzinfo=UTC)
LEASE = timedelta(seconds=30)
WORKER = "worker:warehouse-1"
EFFECT_TYPE = "boundary_effect"
CRASH_EXIT = 91
SOURCE_EVENT = "event:fulfillment:716"
FLOW = "flow:716"

# Each in-transaction window names the record write the crash precedes. The
# protocol order inside one consume transaction is: handler effect, consumption
# record, delivery status CONSUMED, commit.
WINDOWS = {
    "publish": ("save_boundary_delivery", DeliveryStatus.PENDING),
    "claim": ("save_boundary_delivery", DeliveryStatus.CLAIMED),
    "effect": ("save_boundary_consumption", None),
    "ack": ("save_boundary_delivery", DeliveryStatus.CONSUMED),
}


def definition(organization_id: str | None = None):
    spec = _definition()
    if organization_id is None:
        return spec
    return replace(spec, organization_id=organization_id)


def router(spec=None, *, calls: Counter | None = None) -> OrganizationBoundaryConsumerRegistry:
    """The admitted router; every handler applies one countable durable effect."""
    spec = spec or definition()
    calls = Counter() if calls is None else calls
    registry = OrganizationBoundaryConsumerRegistry(
        spec, catalog=_catalog(), manifests=_manifests(), contracts=_domain_contracts(),
    )
    for producer, consumer, name in (
        ("fulfillment", "warehouse", REQUEST),
        ("warehouse", "logistics", REPLY),
    ):
        registry.register(
            producer_component_id=producer, consumer_component_id=consumer,
            contract_name=name, contract_version=1,
            handler=lambda message, uow, tag=name: apply_effect(message, uow, calls, tag),
        )
    return registry


def apply_effect(message: BoundaryMessage, uow, calls: Counter, tag: str) -> str:
    """Increment a durable counter: a second application would read 2."""
    calls[message.message_id] += 1
    current = uow.get_entity(EFFECT_TYPE, message.message_id)
    applied = current.attributes["applications"] if current is not None else 0
    uow.save_entity(Entity(
        id=message.message_id, entity_type=EFFECT_TYPE, state="applied",
        attributes={"applications": applied + 1, "contract": message.contract_name},
    ))
    return f"{tag}:{message.occurrence_key}"


def applications(store, message: BoundaryMessage) -> int:
    with store.transaction() as uow:
        effect = uow.get_entity(EFFECT_TYPE, message.message_id)
    return 0 if effect is None else effect.attributes["applications"]


def scoped(spec, *, contract, source, destination, cause, kind, at, key,
           correlation_id=FLOW, payload=None):
    return BoundaryMessage.create(
        contract_name=contract, contract_version=1,
        source_domain=_DOMAINS[source], source_identity="order:716",
        destination_domain=_DOMAINS[destination], occurrence_key=key,
        correlation_id=correlation_id, causation_id=cause, causation_kind=kind,
        produced_at=at, payload=payload or {"order_id": "716", "step": key},
        organization_id=spec.organization_id,
        definition_fingerprint=spec.fingerprint(),
        config_epoch=spec.config_epoch,
        source_component_id=source, source_owner_id=_OWNERS[source],
        destination_component_id=destination, destination_owner_id=_OWNERS[destination],
    )


def request(spec=None, **overrides) -> BoundaryMessage:
    fields = {"cause": SOURCE_EVENT, "kind": "event", "at": T0, "key": "request"}
    fields.update(overrides)
    return scoped(
        spec or definition(), contract=REQUEST, source="fulfillment",
        destination="warehouse", **fields,
    )


def reply(parent: BoundaryMessage, spec=None, **overrides) -> BoundaryMessage:
    fields = {
        "cause": parent.message_id, "kind": "boundary",
        "at": parent.produced_at + timedelta(seconds=5), "key": "reply",
        "correlation_id": parent.correlation_id,
    }
    fields.update(overrides)
    return scoped(
        spec or definition(), contract=REPLY, source="warehouse",
        destination="logistics", **fields,
    )


def source_event(*, event_id=SOURCE_EVENT, owner_id=WF_OWNER,
                 entity_type="warehouse_fulfillment_order", correlation_id=FLOW,
                 occurred_at=T0) -> DomainEvent:
    return DomainEvent(
        event_id=event_id, name="fulfillment.reservation_requested",
        entity_type=entity_type, entity_id="716", occurred_at=occurred_at,
        correlation_id=correlation_id, owner_id=owner_id,
    )


def seed(store, *events: DomainEvent) -> None:
    with store.transaction() as uow:
        for event in events or (source_event(),):
            uow.append_event(event)


def lease_for(message: BoundaryMessage, *, epoch=1, owner_id=WORKER,
              claimed_at=T0) -> BoundaryLease:
    """The lease a first claim at ``claimed_at`` grants (deterministic identities)."""
    from sose.composition.model import BoundaryDelivery

    return BoundaryLease(
        delivery_id=BoundaryDelivery.pending(message).delivery_id,
        message_id=message.message_id, owner_id=owner_id, epoch=epoch,
        lease_expires_at=claimed_at + LEASE,
    )


def open_store(adapter: str, location: str):
    """A fresh handle on one durable store (``location``: file path or namespace)."""
    if adapter == "sqlite":
        from sose.persistence.sqlite import SQLitePersistence

        return SQLitePersistence(location)
    if adapter == "sqlite-incremental":
        from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

        return SQLiteIncrementalPersistence(location)
    if adapter == "postgres":
        from sose.persistence.postgres import PostgresPersistence

        return PostgresPersistence(os.environ["SOSE_TEST_POSTGRES_DSN"], namespace=location)
    raise ValueError(f"no reopenable adapter: {adapter}")


class _CrashingUnitOfWork:
    def __init__(self, inner, crash) -> None:
        self._inner = inner
        self._crash = crash

    def __getattr__(self, name):
        attribute = getattr(self._inner, name)
        method, status = self._crash.window
        if name != method or not self._crash.armed:
            return attribute

        def write(record):
            if status is None or record.status is status:
                self._crash.fire()
            return attribute(record)

        return write


class CrashingPersistence:
    """Delegate to ``inner``; die at the first write that opens ``window``.

    ``exit_code=None`` raises ``InjectedCrash`` (the transaction rolls back);
    otherwise the process exits immediately, mid-transaction, without cleanup.
    """

    def __init__(self, inner, window: str, *, exit_code: int | None = None) -> None:
        self.inner = inner
        self.window = WINDOWS[window]
        self.name = window
        self.exit_code = exit_code
        self.armed = True

    def fire(self) -> None:
        self.armed = False
        if self.exit_code is not None:
            os._exit(self.exit_code)
        raise InjectedCrash(self.name)

    def transaction(self, **kwargs):
        return self._wrap(self.inner.transaction(**kwargs))

    def boundary_transaction(self, **kwargs):
        factory = getattr(self.inner, "boundary_transaction", None)
        return self._wrap(factory(**kwargs) if callable(factory) else self.inner.transaction())

    @contextmanager
    def _wrap(self, manager):
        with manager as uow:
            yield _CrashingUnitOfWork(uow, self)

    def __getattr__(self, name):
        return getattr(self.inner, name)


def run_window(service: OrganizationBoundaryService, window: str, message: BoundaryMessage):
    """The protocol step that crosses ``window``, from the state just before it."""
    if window == "publish":
        return service.publish(message)
    if window == "claim":
        return service.claim(
            message_id=message.message_id, owner_id=WORKER, now=T0, lease_duration=LEASE,
        )
    return service.consume(lease=lease_for(message), now=T0 + timedelta(seconds=1))


def crash_worker(adapter: str, location: str, window: str) -> None:
    """Child process: run one protocol step and exit inside ``window``."""
    store = open_store(adapter, location)
    service = OrganizationBoundaryService(
        CrashingPersistence(store, window, exit_code=CRASH_EXIT), router(),
    )
    run_window(service, window, request())
    os._exit(0)  # reaching here means the window was never crossed
