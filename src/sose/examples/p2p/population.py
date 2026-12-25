"""The tick of the opt-in supplier population of Procure-to-Pay (#1028, ADR-0006).

The suppliers and contracts seeded at initialization are announced by the first
tick. Then each ``warehouse_management.replenishment_ordered`` v1 boundary message
(``warehouse_management.replenishment_handoff``, published to this domain)
produced by now is consumed once, through the durable boundary protocol (claim,
consume, acknowledge). The consumption creates the reorder's
``p2p_purchase_order`` in the same transaction, at the tick's instant:

- the contracts of the SKU in force at that instant are the candidates; with
  two or more, one is drawn with equal weights (stream ``p2p/population``,
  mechanism ``supplier``, keyed by the reorder), so no draw depends on the tick
  or on a restart;
- the order is ``placed`` with the contract's supplier at its unit price, and
  ``amount_minor`` is ``unit_price_minor * quantity``: an exact integer product
  in minor units of the contract's currency, with no rounding;
- it is ``received`` the contract's ``lead_time`` later (``due_at``);
- without a contract in force it is ``unsourced``: no supplier, no price, no
  receipt; every purchase value is null, and ``retry_at`` is the next start of a
  contract for the SKU (null when none starts later), which the warehouse waits
  for before it reorders.

The order's announcement (``place`` or ``decline``) and its receipt are durable
work scheduled in the consumption transaction, and the announcement runs at once
after the commit. After a crash in between, the recovered tick runs it at the same
instant, before anything else: the history is that of an uncrashed run.
"""

from __future__ import annotations

from datetime import datetime

from sose.composition.boundary import BoundaryConsumerRegistry, BoundaryService
from sose.composition.model import BoundaryLease, DeliveryStatus
from sose.core.durable import DurableScheduledItem
from sose.core.identity import deterministic_id
from sose.core.randomness import CounterRandomSource
from sose.domain.entity import Entity

from .foundation import build_runtime
from .population_chart import BIRTH, CONTRACT_TYPE, PENDING, PURCHASE_TYPE, SUPPLIER_TYPE

CONTRACT = ("warehouse_management.replenishment_ordered", 1)
SOURCE_DOMAIN = "warehouse_management"
DOMAIN = "p2p"
STREAM = "p2p/population"
KEY_PREFIX = "p2p-population"


def population_id(entity_type: str, *key: object) -> str:
    return deterministic_id("entity", entity_type, KEY_PREFIX, *key)


def _contract_key(contract) -> tuple[object, ...]:
    start = "open" if contract.valid_from is None else contract.valid_from.isoformat()
    return ("contract", contract.supplier, contract.sku, start)


def _iso(value: datetime | None) -> str | None:
    return None if value is None else value.isoformat()


def seed(persistence, config, *, owner_id: str) -> None:
    """Persist the configured suppliers and contracts, pending until the first tick."""
    context, _ = build_runtime(persistence, owner_id=owner_id, now=config.start_at)
    create = context.entities.create
    population = config.population
    with persistence.transaction() as uow:
        for supplier in population.suppliers:
            uow.save_entity(create(Entity, key=(KEY_PREFIX, "supplier", supplier.supplier),
                                   entity_type=SUPPLIER_TYPE, state=PENDING,
                                   attributes={"supplier": supplier.supplier, "name": supplier.name}))
        for contract in population.contracts:
            uow.save_entity(create(Entity, key=(KEY_PREFIX, *_contract_key(contract)),
                                   entity_type=CONTRACT_TYPE, state=PENDING, attributes={
                                       "supplier": contract.supplier,
                                       "supplier_id": population_id(SUPPLIER_TYPE, "supplier", contract.supplier),
                                       "sku": contract.sku, "unit_price_minor": contract.unit_price_minor,
                                       "currency": contract.currency,
                                       "lead_time_hours": contract.lead_time.total_seconds() / 3600,
                                       "valid_from": _iso(contract.valid_from),
                                       "valid_to": _iso(contract.valid_to)}))


def _seeded_ids(population) -> list[tuple[str, str]]:
    return [*((SUPPLIER_TYPE, population_id(SUPPLIER_TYPE, "supplier", s.supplier)) for s in population.suppliers),
            *((CONTRACT_TYPE, population_id(CONTRACT_TYPE, *_contract_key(c))) for c in population.contracts)]


def announce_seeded(persistence, engine, population) -> None:
    """Give every seeded supplier and contract still pending its first transition, once."""
    for entity_type, entity_id in _seeded_ids(population):
        with persistence.transaction() as uow:
            record = uow.get_entity(entity_type, entity_id)
        if record.state == PENDING:
            engine.dispatch(engine.context.commands.create(
                BIRTH[entity_type], target=record, correlation_id=record.id,
                key=(KEY_PREFIX, record.id, BIRTH[entity_type])))


def choose_contract(population, seed: int, replenishment_id: str, sku: str, instant: datetime):
    """The contract a reorder is bought under at ``instant``, or None without one in force."""
    candidates = population.in_force(sku, instant)
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0][1]
    drawn = CounterRandomSource(root_seed=seed).uniform(
        stream=STREAM, entity_id=(PURCHASE_TYPE, replenishment_id), mechanism="supplier")
    return candidates[min(int(drawn * len(candidates)), len(candidates) - 1)][1]


def _terms(contract, quantity: int, now: datetime, retry_at: datetime | None) -> dict[str, object]:
    if contract is None:
        return {"supplier": None, "supplier_id": None, "contract_id": None, "unit_price_minor": None,
                "currency": None, "amount_minor": None, "due_at": None,
                "retry_at": None if retry_at is None else retry_at.isoformat()}
    return {"supplier": contract.supplier,
            "supplier_id": population_id(SUPPLIER_TYPE, "supplier", contract.supplier),
            "contract_id": population_id(CONTRACT_TYPE, *_contract_key(contract)),
            "unit_price_minor": contract.unit_price_minor, "currency": contract.currency,
            "amount_minor": contract.unit_price_minor * quantity,
            "due_at": (now + contract.lead_time).isoformat(), "retry_at": None}


class _Purchase:
    """The boundary handler: buy one reorder inside the consumption transaction."""

    def __init__(self, engine, config) -> None:
        self.engine, self.config = engine, config
        self.announcement: DurableScheduledItem | None = None

    def _command(self, order: Entity, event: str, due_at: datetime, correlation_id: str):
        return self.engine.context.commands.create(event, target=order, due_at=due_at, correlation_id=correlation_id,
                                                   key=(KEY_PREFIX, order.id, event))

    def __call__(self, message, uow) -> str:
        payload = message.payload()
        replenishment_id, sku = str(payload["replenishment_id"]), str(payload["sku"])
        quantity = int(payload["quantity"])
        if quantity <= 0:
            raise ValueError(f"reorder {replenishment_id} has a non-positive quantity {quantity}")
        now = self.engine.context.clock.now
        contract = choose_contract(self.config.population, self.config.random_seed, replenishment_id, sku, now)
        order = self.engine.context.entities.create(
            Entity, key=(KEY_PREFIX, "purchase", replenishment_id), entity_type=PURCHASE_TYPE, state=PENDING,
            attributes={"replenishment_id": replenishment_id, "message_id": message.message_id,
                        "warehouse": str(payload["warehouse"]), "sku": sku, "quantity": quantity,
                        "reordered_at": str(payload["ordered_at"]), "ordered_at": now.isoformat(),
                        **_terms(contract, quantity, now, self.config.population.next_start(sku, now))})
        uow.save_entity(order)
        birth = self._command(order, "decline" if contract is None else "place", now, message.correlation_id)
        commands = (birth,) if contract is None else (
            birth, self._command(order, "receive", now + contract.lead_time, message.correlation_id))
        works = self.engine.scheduler.schedule_in(uow, commands)
        self.announcement = DurableScheduledItem(work=works[0], command=birth)
        return order.id


def due_deliveries(persistence, now: datetime) -> list[tuple[datetime, object]]:
    """Unconsumed reorder messages for this domain produced by ``now``: (produced_at, delivery)."""
    with persistence.transaction() as uow:
        due = []
        for delivery in uow.boundary_deliveries():
            if (delivery.destination_domain != DOMAIN or delivery.status is DeliveryStatus.CONSUMED
                    or (delivery.contract_name, delivery.contract_version) != CONTRACT):
                continue
            message = uow.get_boundary_message(delivery.message_id)
            if message.source_domain == SOURCE_DOMAIN and message.produced_at <= now:
                due.append((message.produced_at, delivery.delivery_id, delivery))
    return [(produced_at, delivery) for produced_at, _id, delivery in sorted(due, key=lambda item: item[:2])]


def _lease(service: BoundaryService, delivery, *, owner_id: str, now, duration) -> BoundaryLease | None:
    """A fresh claim, or this owner's live claim left by an interrupted tick."""
    lease = service.claim_next(owner_id=owner_id, now=now, lease_duration=duration,
                               destination_domain=DOMAIN, accepted_contracts=frozenset({CONTRACT}),
                               message_id=delivery.message_id)
    if lease is not None or delivery.claim_owner_id != owner_id:
        return lease
    return BoundaryLease(delivery_id=delivery.delivery_id, message_id=delivery.message_id,
                         owner_id=owner_id, epoch=delivery.claim_epoch,
                         lease_expires_at=delivery.lease_expires_at)


def purchase(persistence, engine, config, delivery) -> None:
    """Consume one reorder message, create its purchase order, then announce it."""
    now = engine.context.clock.now
    handler = _Purchase(engine, config)
    registry = BoundaryConsumerRegistry()
    registry.register(destination_domain=DOMAIN, contract_name=CONTRACT[0], contract_version=CONTRACT[1],
                      source_domain=SOURCE_DOMAIN, handler=handler)
    service = BoundaryService(persistence)
    lease = _lease(service, delivery, owner_id=engine.owner_id, now=now, duration=config.tick_step)
    if lease is None:
        return
    service.consume(lease=lease, registry=registry, now=now)
    if handler.announcement is not None:
        engine.dispatch_scheduled(handler.announcement)


def reconcile_population(persistence, engine, config) -> None:
    """Announce the seeded population, then buy every reorder delivered by now."""
    announce_seeded(persistence, engine, config.population)
    for _produced_at, delivery in due_deliveries(persistence, engine.context.clock.now):
        purchase(persistence, engine, config, delivery)
