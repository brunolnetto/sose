"""Raw material bought by Procure-to-Pay, received back by the plant (#1077, ADR-0006).

Opt-in with ``purchasing`` (the P2P domain that buys the plant's material
requests; needs ``auto_seed_material`` false). Each tick, before the production
order is reconciled, every ``p2p.material_received`` and ``p2p.material_declined``
v1 message (``p2p.requisition_handoff``) from ``purchasing`` produced by now is
consumed once, in production order, through the durable boundary protocol; an
outcome of another job's request (its ``requester_owner``) is left to that job:

- a receipt records, on the waiting production order, the requisition
  (``material_requisition_id``), ``material_outcome`` ``received`` and
  ``material_settled_at``. The plant then stocks the received lot (idempotent,
  as ``seed_material`` does) and the order leaves ``waiting_material`` through
  ``material_ready`` at the same tick; after a crash between the consumption and
  the stocking, the recovered tick stocks it at the same instant;
- a decline records the same fields with outcome ``declined`` and the P2P
  ``material_retry_at`` (null when no contract starts later), and cancels the
  order: the ``cancel`` transition is durable work scheduled in the consumption
  transaction and run at once after the commit.

The consumption refuses a message that does not answer this plant's waiting
order, or whose quantity is not the order's.
"""

from __future__ import annotations

from sose.core.durable import DurableScheduledItem

from ..boundary_handoff import consume_delivery, due_deliveries
from ..p2p import requisition_handoff
from .simulation_runtime import flow_correlation_id

DOMAIN = "manufacturing"
ORDER_TYPE = "production_order"
RECEIVED_CONTRACT = (requisition_handoff.RECEIVED_CONTRACT_NAME, requisition_handoff.CONTRACT_VERSION)
DECLINED_CONTRACT = (requisition_handoff.DECLINED_CONTRACT_NAME, requisition_handoff.CONTRACT_VERSION)
CONTRACTS = {RECEIVED_CONTRACT: "received", DECLINED_CONTRACT: "declined"}

__all__ = ["CONTRACTS", "material_received", "reconcile_material_outcomes"]


def material_received(order) -> bool:
    """Whether P2P's receipt of the order's material was consumed."""
    return order.attributes.get("material_outcome") == "received"


class _Settle:
    """The boundary handler: settle the waiting order's material inside the consumption transaction."""

    def __init__(self, engine, outcome: str) -> None:
        self.engine, self.outcome = engine, outcome
        self.announcements: list[DurableScheduledItem] = []

    def _waiting_order(self, payload, uow):
        demand_id = str(payload["demand_id"])
        order = uow.get_entity(ORDER_TYPE, demand_id)
        if order is None or order.state != "waiting_material" or "material_outcome" in order.attributes:
            raise ValueError(f"material {self.outcome} for {demand_id}, which is not a production order "
                             "waiting for material")
        if float(order.attributes["quantity"]) != payload["quantity"]:
            raise ValueError(f"material {self.outcome} for {demand_id} reports {payload['quantity']} units, "
                             f"the order needs {order.attributes['quantity']}")
        return order

    def __call__(self, message, uow) -> str:
        payload = message.payload()
        order = self._waiting_order(payload, uow)
        now = self.engine.context.clock.now
        order.attributes.update({"material_requisition_id": str(payload["requisition_id"]),
                                 "material_outcome": self.outcome, "material_settled_at": now.isoformat(),
                                 "material_retry_at": payload.get("retry_at")})
        uow.save_entity(order)
        if self.outcome == "declined":
            cancel = self.engine.context.commands.create(
                "cancel", target=order, due_at=now, correlation_id=flow_correlation_id(),
                key=("manufacturing-purchasing", order.id, "cancel"))
            (work,) = self.engine.scheduler.schedule_in(uow, (cancel,))
            self.announcements.append(DurableScheduledItem(work=work, command=cancel))
        return order.id


def _addressed_to(persistence, delivery, owner_id: str) -> bool:
    """Whether the outcome answers a request of job ``owner_id`` (ADR-0017): another job's is left to it."""
    with persistence.transaction() as uow:
        return uow.get_boundary_message(delivery.message_id).payload()["requester_owner"] == owner_id


def reconcile_material_outcomes(persistence, engine, config) -> None:
    """Consume every receipt and decline from ``purchasing`` delivered by now, in production order."""
    now, source = engine.context.clock.now, config.purchasing
    due = sorted(((produced_at, delivery.delivery_id, delivery, contract)
                  for contract in CONTRACTS
                  for produced_at, delivery in due_deliveries(persistence, now, domain=DOMAIN, contract=contract,
                                                              source_domain=source)),
                 key=lambda item: item[:2])
    for _produced_at, _id, delivery, contract in due:
        if not _addressed_to(persistence, delivery, engine.owner_id):
            continue
        consume_delivery(persistence, engine, delivery, domain=DOMAIN, contract=contract, source_domain=source,
                         handler=_Settle(engine, CONTRACTS[contract]), duration=config.tick_step)
