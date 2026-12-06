"""#716: adversarial conformance of the organization boundary protocol (#496).

Complements ``test_organization_boundary_backends`` (end-to-end chain, a predecessor
that does not terminate at the source owner, foreign-owner source event, generic
publish/claim/consume refusal) and ``test_organization_boundary_runtime``.

Each refusal also asserts that nothing durable changed. The logical effect is a
durable counter written by the handler inside the consume transaction, so a second
application would be visible as ``applications == 2``.

Memory, SQLite, SQLite incremental and (with ``SOSE_TEST_POSTGRES_DSN``) PostgreSQL.
"""
from __future__ import annotations

import os
from collections import Counter
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest

from sose.composition.boundary import (
    BoundaryConsumerRegistry,
    BoundaryService,
    DeliveryStatus,
    StaleBoundaryClaimError,
    UnsupportedBoundaryContractError,
)
from sose.composition.effects import BusinessEffectService
from sose.composition.model import BoundaryDelivery, BoundaryMessage
from sose.composition.organization import (
    BoundaryBinding,
    OrganizationDefinition,
    ProcessComponent,
)
from sose.composition.organization_runtime import (
    OrganizationBoundaryConsumerRegistry,
    OrganizationBoundaryService,
)
from sose.core.events import Command
from sose.domain.entity import Entity
from sose.domain.registry import EntityType
from sose.examples.catalog import builtin_catalog
from sose.examples.process_manifest import builtin_process_manifests
from sose.persistence.memory import MemoryPersistence
from tests.integration.sose.composition.test_organization_boundary_backends import (
    REPLY,
    REQUEST,
    WF_OWNER,
    WM_OWNER,
    _attest,
    _catalog,
    _domain_contracts,
    _manifests,
)
from tests.support import organization_boundary_faults as fx

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
ADAPTERS = ["memory", "sqlite", "sqlite-incremental",
            pytest.param("postgres", marks=pytest.mark.skipif(not DSN, reason="PostgreSQL"))]
S = timedelta(seconds=1)


@pytest.fixture(params=ADAPTERS)
def opener(request, tmp_path):
    """Return open(): a fresh handle on ONE durable store (memory: the same object)."""
    opened = []
    if request.param == "memory":
        store = MemoryPersistence()

        def open_store():
            return store
    else:
        location = (
            f"p716_{uuid4().hex[:12]}" if request.param == "postgres"
            else str(tmp_path / "boundary.db")
        )

        def open_store():
            handle = fx.open_store(request.param, location)
            opened.append(handle)
            return handle
    yield open_store
    for handle in opened:
        handle.close()


def durable(store):
    """Every boundary and effect record a refused step could have written."""
    with store.transaction() as uow:
        return (
            uow.boundary_messages(), uow.boundary_deliveries(),
            uow.boundary_consumptions(), uow.entities(),
        )


def org(store, calls=None, spec=None):
    return OrganizationBoundaryService(store, fx.router(spec, calls=calls))


def claim(service, message, *, at, owner_id=fx.WORKER):
    return service.claim(
        message_id=message.message_id, owner_id=owner_id, now=at, lease_duration=fx.LEASE,
    )


# --- 1. Source event: owner, entity type, correlation and order ------------------

FORGED_SOURCES = {
    # A decoy event with the right owner/type/correlation/time exists, but the cause
    # names no durable event: causality is never inferred from the timestamp.
    "missing-cause": (
        {"cause": "event:never-written"}, fx.source_event(event_id="event:decoy"),
        ValueError, "source event is missing",
    ),
    "foreign-entity-type": (
        {}, fx.source_event(entity_type="warehouse_management_site"),
        PermissionError, "entity type is not owned by source component",
    ),
    # The correlation identity is not an owner: an event owned by "flow:716" is foreign.
    "correlation-as-owner": (
        {}, fx.source_event(owner_id=fx.FLOW),
        PermissionError, "different component owner",
    ),
    "other-correlation": (
        {}, fx.source_event(correlation_id="flow:other"),
        ValueError, "correlation contradicts boundary message",
    ),
    "event-after-publication": (
        {}, fx.source_event(occurred_at=fx.T0 + S),
        ValueError, "precedes its source event",
    ),
    "untyped-cause": (
        {"kind": None}, fx.source_event(),
        ValueError, "typed event or boundary causation",
    ),
    "no-cause": (
        {"cause": None, "kind": None}, fx.source_event(),
        ValueError, "typed event or boundary causation",
    ),
}


@pytest.mark.parametrize("case", sorted(FORGED_SOURCES))
def test_a_source_event_must_match_owner_type_correlation_and_order(opener, case):
    store = opener()
    overrides, event, error, match = FORGED_SOURCES[case]
    fx.seed(store, event)
    before = durable(store)
    with pytest.raises(error, match=match):
        org(store).publish(fx.request(**overrides))
    assert durable(store) == before


# --- 2. Boundary predecessor: validated and certified --------------------------

def _published_parent(store, spec=None, **overrides):
    parent = fx.request(spec, **overrides)
    org(store, spec=spec).publish(parent)
    return parent


def _foreign_org_parent(store):
    return _published_parent(store, fx.definition("organization:other"))


def _v1_parent(store):
    parent = BoundaryMessage.create(
        contract_name=REQUEST, contract_version=1, source_domain="warehouse_fulfillment",
        source_identity="order:716", destination_domain="warehouse_management",
        occurrence_key="v1-parent", correlation_id=fx.FLOW, causation_id=None,
        produced_at=fx.T0, payload={"order_id": "716"},
    )
    BoundaryService(store).publish(parent)
    return parent


def _other_flow_parent(store):
    fx.seed(store, fx.source_event(event_id="event:other-flow", correlation_id="flow:other"))
    return _published_parent(store, cause="event:other-flow", correlation_id="flow:other")


FORGED_PREDECESSORS = {
    "missing": (
        lambda store: fx.request(key="never-published"), {},
        ValueError, "predecessor is missing",
    ),
    "unscoped-v1": (_v1_parent, {}, ValueError, "requires a v2 scoped message"),
    "other-organization": (
        _foreign_org_parent, {}, ValueError, "different organization definition",
    ),
    "other-correlation": (
        _other_flow_parent, {"correlation_id": fx.FLOW}, ValueError, "correlation mismatch",
    ),
    "published-after-child": (
        _published_parent, {"at": fx.T0 - S}, ValueError, "precedes",
    ),
}


@pytest.mark.parametrize("case", sorted(FORGED_PREDECESSORS))
def test_a_boundary_predecessor_must_be_a_durable_same_flow_organization_parent(
    opener, case,
):
    store = opener()
    fx.seed(store)
    make_parent, overrides, error, match = FORGED_PREDECESSORS[case]
    parent = make_parent(store)
    before = durable(store)
    with pytest.raises(error, match=match):
        org(store).publish(fx.reply(parent, **overrides))
    assert durable(store) == before


def test_a_descendant_waits_for_its_predecessor_consumption_not_its_claim(opener):
    store = opener()
    fx.seed(store)
    service = org(store)
    parent = fx.request()
    child = fx.reply(parent)
    service.publish(parent)
    service.publish(child)
    parent_lease = claim(service, parent, at=fx.T0 + 6 * S)
    # Claimed but not consumed, then abandoned: the child stays blocked.
    assert claim(service, child, at=fx.T0 + 7 * S) is None
    assert claim(service, child, at=fx.T0 + 40 * S) is None  # parent lease expired
    reclaimed = claim(service, parent, at=fx.T0 + 40 * S, owner_id="worker:2")
    assert reclaimed.epoch == parent_lease.epoch + 1
    service.consume(lease=reclaimed, now=fx.T0 + 41 * S)
    assert claim(service, child, at=fx.T0 + 42 * S).message_id == child.message_id


def test_a_predecessor_whose_effect_is_a_pending_command_is_not_certified(opener):
    """An ACK that only enqueued a Command has not applied its business effect."""
    store = opener()
    fx.seed(store)
    registry = OrganizationBoundaryConsumerRegistry(
        fx.definition(), catalog=_catalog(), manifests=_manifests(),
        contracts=_domain_contracts(),
    )

    def enqueue(message, uow):
        uow.save_command(Command(
            command_id="command:reserve-716", name="warehouse.reserve",
            entity_type="warehouse_management_site", entity_id="site-1", due_at=fx.T0,
            causation_id=message.message_id, correlation_id=message.correlation_id,
        ))
        return "command:reserve-716"

    registry.register(producer_component_id="fulfillment", consumer_component_id="warehouse",
                      contract_name=REQUEST, contract_version=1, handler=enqueue)
    registry.register(producer_component_id="warehouse", consumer_component_id="logistics",
                      contract_name=REPLY, contract_version=1,
                      handler=lambda message, _uow: "shipped")
    service = OrganizationBoundaryService(store, registry)
    parent, child = fx.request(), fx.reply(fx.request())
    service.publish(parent)
    service.publish(child)
    service.consume(lease=claim(service, parent, at=fx.T0 + 6 * S), now=fx.T0 + 7 * S)
    assert service.delivery(BoundaryDelivery.pending(parent).delivery_id).status is (
        DeliveryStatus.CONSUMED
    )
    assert claim(service, child, at=fx.T0 + 8 * S) is None
    with store.transaction() as uow:
        uow.delete_command("command:reserve-716")  # the domain applied it
    assert claim(service, child, at=fx.T0 + 9 * S) is not None


DISPATCH, DELIVERED = "warehouse.dispatch_ready", "logistics.delivery_completed"


def SalesOrderChart():
    raise AssertionError("admission must never build a StateChart")


def _certified_chain_registry():
    """fulfillment -> logistics (dispatch_ready, a certified terminal contract) ->
    o2c (delivery_completed): the parent's ACK alone does not release the child."""
    catalog = _catalog()
    catalog.register(replace(
        builtin_catalog().get("order_to_cash"),
        registered_entity_types=(EntityType("sales_order", SalesOrderChart),),
    ))
    manifests = builtin_process_manifests()
    manifests["logistics"] = _attest(manifests["logistics"], ingress=(DISPATCH,),
                                     egress=(DELIVERED,))
    manifests["order_to_cash"] = _attest(manifests["order_to_cash"], ingress=(DELIVERED,))
    contracts = BoundaryConsumerRegistry()
    for source, destination, name in (("warehouse_fulfillment", "logistics", DISPATCH),
                                      ("logistics", "order_to_cash", DELIVERED)):
        contracts.register(source_domain=source, destination_domain=destination,
                           contract_name=name, contract_version=1,
                           handler=lambda _message, _uow: "DOMAIN-HANDLER-MUST-NOT-RUN")
    spec = OrganizationDefinition(
        organization_id="organization:certified-716", version=1, config_epoch=1,
        components=(
            ProcessComponent("fulfillment", "warehouse_fulfillment", WF_OWNER,
                             ("FulfillmentOrderChart",)),
            ProcessComponent("logistics", "logistics", "owner:logistics", ("ShipmentChart",)),
            ProcessComponent("o2c", "order_to_cash", "owner:o2c", ("SalesOrderChart",)),
        ),
        boundaries=(BoundaryBinding("fulfillment", "logistics", DISPATCH, 1),
                    BoundaryBinding("logistics", "o2c", DELIVERED, 1)),
    )
    registry = OrganizationBoundaryConsumerRegistry(
        spec, catalog=catalog, manifests=manifests, contracts=contracts,
    )
    registry.register(producer_component_id="fulfillment", consumer_component_id="logistics",
                      contract_name=DISPATCH, contract_version=1, handler=_enqueue_delivery)
    registry.register(producer_component_id="logistics", consumer_component_id="o2c",
                      contract_name=DELIVERED, contract_version=1,
                      handler=lambda message, _uow: "invoiced")
    return spec, registry


def _deliver_command(message):
    return Command(
        command_id="command:deliver-716", name="composition.deliver_shipment",
        entity_type="shipment", entity_id="shipment-716", due_at=fx.T0,
        causation_id=message.message_id, correlation_id=message.correlation_id,
    )


def _enqueue_delivery(message, uow):
    uow.save_command(_deliver_command(message))
    return "command:deliver-716"


def _certified_message(spec, contract, source, destination, cause, kind, at, key):
    owners = {"fulfillment": WF_OWNER, "logistics": "owner:logistics", "o2c": "owner:o2c"}
    domains = {"fulfillment": "warehouse_fulfillment", "logistics": "logistics",
               "o2c": "order_to_cash"}
    return BoundaryMessage.create(
        contract_name=contract, contract_version=1, source_domain=domains[source],
        source_identity="order:716", destination_domain=domains[destination],
        occurrence_key=key, correlation_id=fx.FLOW, causation_id=cause,
        causation_kind=kind, produced_at=at,
        payload={"order_id": "716", "shipment_id": "shipment-716"},
        organization_id=spec.organization_id, definition_fingerprint=spec.fingerprint(),
        config_epoch=spec.config_epoch, source_component_id=source,
        source_owner_id=owners[source], destination_component_id=destination,
        destination_owner_id=owners[destination],
    )


def test_a_terminal_predecessor_needs_a_business_certificate_not_just_its_ack(opener):
    store = opener()
    fx.seed(store)
    spec, registry = _certified_chain_registry()
    service = OrganizationBoundaryService(store, registry)
    parent = _certified_message(spec, DISPATCH, "fulfillment", "logistics",
                                fx.SOURCE_EVENT, "event", fx.T0, "dispatch")
    child = _certified_message(spec, DELIVERED, "logistics", "o2c", parent.message_id,
                               "boundary", fx.T0 + 5 * S, "delivered")
    service.publish(parent)
    service.publish(child)
    service.consume(lease=claim(service, parent, at=fx.T0 + 6 * S), now=fx.T0 + 7 * S)
    assert claim(service, child, at=fx.T0 + 8 * S) is None  # Command still pending
    with store.transaction() as uow:
        uow.delete_command("command:deliver-716")  # vanished without a certificate
    assert claim(service, child, at=fx.T0 + 9 * S) is None
    with store.transaction() as uow:
        uow.save_command(_deliver_command(parent))
        uow.save_entity(Entity(id="shipment-716", entity_type="shipment",
                               state="delivered", version=2))
    BusinessEffectService(store).complete(effect_id="command:deliver-716",
                                          completed_at=fx.T0 + 10 * S)
    restarted = OrganizationBoundaryService(opener(), registry)
    lease = claim(restarted, child, at=fx.T0 + 11 * S)
    assert lease.message_id == child.message_id
    receipt = restarted.consume(lease=lease, now=fx.T0 + 12 * S)
    assert receipt.consumer_effect_id == "invoiced"


# --- 3. Duplicate message / claim / consume ------------------------------------

def test_duplicate_publication_claim_and_consumption_apply_the_effect_once(opener):
    store = opener()
    fx.seed(store)
    calls = Counter()
    service = org(store, calls)
    message = fx.request()
    first = service.publish(message)
    assert service.publish(message) == first
    lease = claim(service, message, at=fx.T0 + S)
    assert claim(service, message, at=fx.T0 + 2 * S, owner_id="worker:2") is None
    receipt = service.consume(lease=lease, now=fx.T0 + 3 * S)
    assert service.consume(lease=lease, now=fx.T0 + 4 * S) == receipt
    assert claim(service, message, at=fx.T0 + 60 * S, owner_id="worker:2") is None
    assert service.publish(message).status is DeliveryStatus.CONSUMED

    reopened = org(opener(), calls)
    assert reopened.consume(lease=lease, now=fx.T0 + 5 * S) == receipt
    assert reopened.publish(message).status is DeliveryStatus.CONSUMED
    assert calls[message.message_id] == 1
    assert fx.applications(store, message) == 1
    with store.transaction() as uow:
        assert uow.boundary_messages() == (message,)


def test_a_conflicting_duplicate_is_refused_without_touching_the_original(opener):
    store = opener()
    fx.seed(store)
    service = org(store)
    message = fx.request()
    service.publish(message)
    before = durable(store)
    changed_payload = fx.request(payload={"order_id": "716", "step": "tampered"})
    later = fx.request(at=fx.T0 + S)
    for duplicate in (changed_payload, later):
        assert duplicate.message_id == message.message_id
        with pytest.raises(ValueError, match="identity conflict"):
            service.publish(duplicate)
    assert durable(store) == before


# --- 4. Stale, expired, superseded or forged leases ----------------------------

def test_an_expired_or_superseded_lease_cannot_apply_the_effect(opener):
    store = opener()
    fx.seed(store)
    calls = Counter()
    service = org(store, calls)
    message = fx.request()
    service.publish(message)
    first = claim(service, message, at=fx.T0)
    # Exactly at expiry the lease is gone: [claimed_at, lease_expires_at).
    with pytest.raises(StaleBoundaryClaimError, match="expired"):
        service.consume(lease=first, now=first.lease_expires_at)
    second = claim(service, message, at=first.lease_expires_at, owner_id="worker:2")
    assert (second.epoch, second.owner_id) == (first.epoch + 1, "worker:2")
    before = durable(store)
    for stale in (
        first,  # superseded although its own expiry is the reclaim instant
        replace(first, epoch=second.epoch),  # right epoch, wrong holder
        replace(second, epoch=second.epoch + 1),  # an epoch nobody was granted
        replace(second, owner_id=fx.WORKER),  # forged holder
    ):
        with pytest.raises(StaleBoundaryClaimError, match="stale"):
            service.consume(lease=stale, now=first.lease_expires_at + S)
    with pytest.raises(StaleBoundaryClaimError, match="clock regressed"):
        service.consume(lease=second, now=first.lease_expires_at - S)
    assert durable(store) == before
    assert calls[message.message_id] == 0
    service.consume(lease=second, now=first.lease_expires_at + S)
    assert fx.applications(store, message) == 1


def test_a_lease_cannot_redeem_another_messages_receipt(opener):
    """A lease naming message B never returns message A's consumption as B's ACK."""
    store = opener()
    fx.seed(store)
    service = org(store)
    first, other = fx.request(), fx.request(key="request-2")
    service.publish(first)
    service.publish(other)
    lease = claim(service, first, at=fx.T0 + S)
    service.consume(lease=lease, now=fx.T0 + 2 * S)
    forged = replace(lease, message_id=other.message_id)
    with pytest.raises(StaleBoundaryClaimError, match="stale"):
        service.consume(lease=forged, now=fx.T0 + 3 * S)
    assert service.delivery(BoundaryDelivery.pending(other).delivery_id).status is (
        DeliveryStatus.PENDING
    )


# --- 5. Routes and the generic path --------------------------------------------

def _no_reply_handler_service(store):
    registry = OrganizationBoundaryConsumerRegistry(
        fx.definition(), catalog=_catalog(), manifests=_manifests(),
        contracts=_domain_contracts(),
    )
    registry.register(producer_component_id="fulfillment", consumer_component_id="warehouse",
                      contract_name=REQUEST, contract_version=1,
                      handler=lambda message, _uow: "reserved")
    return OrganizationBoundaryService(store, registry)


def replace_destination_component(component_id):
    """A self-consistent v2 message bound to a component the definition lacks."""
    spec = fx.definition()
    return BoundaryMessage.create(
        contract_name=REQUEST, contract_version=1, source_domain="warehouse_fulfillment",
        source_identity="order:716", destination_domain="warehouse_management",
        occurrence_key="unknown", correlation_id=fx.FLOW, causation_id=fx.SOURCE_EVENT,
        causation_kind="event", produced_at=fx.T0, payload={},
        organization_id=spec.organization_id, definition_fingerprint=spec.fingerprint(),
        config_epoch=spec.config_epoch, source_component_id="fulfillment",
        source_owner_id="owner:fulfillment", destination_component_id=component_id,
        destination_owner_id=WM_OWNER,
    )


WRONG_ROUTES = {
    # The REPLY contract is admitted only on warehouse -> logistics.
    "contract-on-other-edge": (
        lambda: fx.scoped(fx.definition(), contract=REPLY, source="fulfillment",
                          destination="warehouse", cause=fx.SOURCE_EVENT, kind="event",
                          at=fx.T0, key="wrong-edge"),
        org, ValueError, "admitted component edge",
    ),
    "unknown-component": (
        lambda: replace_destination_component("billing"),
        org, ValueError, "unknown component",
    ),
    "older-config-epoch": (
        lambda: fx.request(replace(fx.definition(), config_epoch=2)),
        org, ValueError, "different organization definition",
    ),
    "edge-without-handler": (
        lambda: fx.reply(fx.request()), _no_reply_handler_service,
        UnsupportedBoundaryContractError, "no registered handler",
    ),
    "unscoped-v1": (
        lambda: BoundaryMessage.create(
            contract_name=REQUEST, contract_version=1,
            source_domain="warehouse_fulfillment", source_identity="order:716",
            destination_domain="warehouse_management", occurrence_key="v1",
            correlation_id=fx.FLOW, causation_id=fx.SOURCE_EVENT, causation_kind="event",
            produced_at=fx.T0, payload={}),
        org, ValueError, "requires a v2 scoped message",
    ),
}


@pytest.mark.parametrize("case", sorted(WRONG_ROUTES))
def test_a_wrong_route_is_refused_at_publish(opener, case):
    store = opener()
    fx.seed(store)
    make_message, make_service, error, match = WRONG_ROUTES[case]
    if case == "edge-without-handler":
        org(store).publish(fx.request())
    message = make_message()
    before = durable(store)
    with pytest.raises(error, match=match):
        make_service(store).publish(message)
    assert durable(store) == before


def test_the_facade_does_not_claim_or_consume_a_domain_level_message(opener):
    """The two paths are disjoint in both directions."""
    store = opener()
    generic = BoundaryService(store)
    v1 = WRONG_ROUTES["unscoped-v1"][0]()
    fx.seed(store)
    generic.publish(v1)
    lease = generic.claim_next(owner_id="worker:domain", now=fx.T0, lease_duration=fx.LEASE)
    service = org(store)
    before = durable(store)
    with pytest.raises(ValueError, match="requires a v2 scoped message"):
        claim(service, v1, at=fx.T0 + 60 * S)
    with pytest.raises(ValueError, match="requires a v2 scoped message"):
        service.consume(lease=lease, now=fx.T0 + S)
    assert durable(store) == before


def test_an_expired_organization_lease_is_never_reclaimed_by_the_domain_scan(opener):
    """Expiry makes the delivery claimable again, but only through the facade."""
    store = opener()
    fx.seed(store)
    service = org(store)
    message = fx.request()
    service.publish(message)
    lease = claim(service, message, at=fx.T0)
    generic = BoundaryService(store)
    for selection in ({"destination_domain": "warehouse_management"},
                      {"message_id": message.message_id}, {}):
        assert generic.claim_next(
            owner_id="worker:domain", now=fx.T0 + 60 * S, lease_duration=fx.LEASE,
            **selection,
        ) is None
    assert service.delivery(lease.delivery_id).claim_epoch == lease.epoch
    assert claim(service, message, at=fx.T0 + 60 * S).epoch == lease.epoch + 1
