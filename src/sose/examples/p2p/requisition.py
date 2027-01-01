"""Material demands bought by the supplier population of Procure-to-Pay (#1077, ADR-0006).

Opt-in with ``material_intake`` (which needs ``population``). Each tick, after the
warehouse reorders (``population``), every ``p2p.material_requested`` v1 message
(``material_request``) from a domain of ``material_intake.sources`` produced by now
is consumed once, in production order across the sources, through the durable
boundary protocol (claim, consume, acknowledge). The consumption creates the
demand's ``p2p_requisition`` in the same transaction, at the tick's instant, and
buys it as a reorder is bought:

- the SKU is ``material_intake.sku(material)``; the contracts of that SKU in
  force at that instant are the candidates; with two or more, one is drawn with
  equal weights (stream ``p2p/population``, mechanism ``supplier``, keyed by the
  requisition), so no draw depends on the tick or on a restart;
- the requisition is ``placed`` with the contract's supplier at its unit price
  (``amount_minor`` is the exact integer product, in minor units) and
  ``received`` the contract's ``lead_time`` later (``due_at``);
- without a contract in force it is ``unsourced``: every purchase value is null
  and ``retry_at`` is the next start of a contract for the SKU (null when none
  starts later).

The announcement (``place`` or ``decline``) and the receipt are durable work
scheduled in the consumption transaction; the announcement runs at once after
the commit, and a recovered tick runs it at the same instant after a crash.
"""

from __future__ import annotations

from datetime import datetime

from sose.core.durable import DurableScheduledItem
from sose.domain.entity import Entity
from sose.domain.registry import EntityType

from ..boundary_handoff import consume_delivery, due_deliveries_from
from . import material_request
from .population import KEY_PREFIX, _terms, choose_contract, population_id
from .population_chart import PENDING, PurchaseChart

REQUISITION_TYPE = "p2p_requisition"
CONTRACT = (material_request.CONTRACT_NAME, material_request.CONTRACT_VERSION)
DOMAIN = "p2p"

__all__ = ["CONTRACT", "REQUISITION_TYPE", "reconcile_requisitions", "register_requisition_type",
           "requisition_id"]


def register_requisition_type(registry) -> None:
    """Register the requisition chart: placed until received, or unsourced, as a purchase order."""
    registry.register(EntityType(REQUISITION_TYPE, PurchaseChart))


def _key(owner_id: str, source_domain: str, requester_owner: str, demand_id: str) -> tuple[str, ...]:
    # Owner-qualified (ADR-0017): the buying job, and the requesting domain and job.
    return ("requisition", owner_id, source_domain, requester_owner, demand_id)


def requisition_id(owner_id: str, source_domain: str, requester_owner: str, demand_id: str) -> str:
    """The id of P2P job ``owner_id``'s requisition for ``demand_id`` of job ``requester_owner`` of ``source_domain``."""
    return population_id(REQUISITION_TYPE, *_key(owner_id, source_domain, requester_owner, demand_id))


class _Requisition:
    """The boundary handler: buy one material demand inside the consumption transaction."""

    def __init__(self, engine, config) -> None:
        self.engine, self.config = engine, config
        self.announcements: list[DurableScheduledItem] = []

    def _command(self, order: Entity, event: str, due_at: datetime, correlation_id: str):
        return self.engine.context.commands.create(event, target=order, due_at=due_at, correlation_id=correlation_id,
                                                   key=(KEY_PREFIX, order.id, event))

    def _requisition(self, message, now: datetime) -> tuple[Entity, object]:
        payload = message.payload()
        demand_id, material, quantity = str(payload["demand_id"]), str(payload["material"]), payload["quantity"]
        if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0:
            raise ValueError(f"material demand {demand_id} of {message.source_domain} asks for {quantity!r}: "
                             "a positive whole quantity")
        sku = self.config.material_intake.sku(material)
        population = self.config.population
        requester_owner = str(payload["requester_owner"])
        key = _key(self.engine.owner_id, message.source_domain, requester_owner, demand_id)
        contract = choose_contract(population, self.config.random_seed, population_id(REQUISITION_TYPE, *key), sku,
                                   now, entity_type=REQUISITION_TYPE)
        order = self.engine.context.entities.create(
            Entity, key=(KEY_PREFIX, *key), entity_type=REQUISITION_TYPE,
            state=PENDING, attributes={
                "requester_domain": message.source_domain, "requester_owner": requester_owner,
                "demand_id": demand_id,
                "demand_type": str(payload["demand_type"]), "message_id": message.message_id,
                "site": payload["site"], "material": material, "sku": sku, "quantity": quantity,
                "requested_at": str(payload["requested_at"]), "ordered_at": now.isoformat(),
                **_terms(contract, quantity, now, population.next_start(sku, now))})
        return order, contract

    def __call__(self, message, uow) -> str:
        now = self.engine.context.clock.now
        order, contract = self._requisition(message, now)
        uow.save_entity(order)
        birth = self._command(order, "decline" if contract is None else "place", now, message.correlation_id)
        commands = (birth,) if contract is None else (
            birth, self._command(order, "receive", now + contract.lead_time, message.correlation_id))
        works = self.engine.scheduler.schedule_in(uow, commands)
        self.announcements.append(DurableScheduledItem(work=works[0], command=birth))
        return order.id


def reconcile_requisitions(persistence, engine, config) -> None:
    """Buy every material demand of ``material_intake.sources`` delivered by now, in production order."""
    sources = config.material_intake.sources
    for _produced_at, delivery in due_deliveries_from(persistence, engine.context.clock.now, domain=DOMAIN,
                                                      contract=CONTRACT, sources=sources):
        with persistence.transaction() as uow:
            source = uow.get_boundary_message(delivery.message_id).source_domain
        consume_delivery(persistence, engine, delivery, domain=DOMAIN, contract=CONTRACT, source_domain=source,
                         handler=_Requisition(engine, config), duration=config.tick_step)
