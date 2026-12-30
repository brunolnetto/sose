"""The tick of the opt-in warehouse network (#1027).

Each tick books, in instant order, every stock fact due by now: replenishments
received and transfers arrived (their scheduled transition has fired), the daily
cycle counts (``network_counts``) and the fulfillment shipments to pick (``network_intake``); with
``purchasing``, also the receipts and declines P2P reports (``network_purchases``). At an
equal instant, receipts come first, then counts, then picks. Each fact commits
in its own transaction, so a retried or restarted tick books none twice.

Then every position whose on-hand, on-order and in-transit units are at or
below its reorder point is replenished, in configuration order.

Records are saved ``pending`` with the fact that creates them and announced by
their first transition right after it commits (``network_stock.announce``); a
tick interrupted in between announces them first when it runs again. The
canonical export selects a run's records by their transitions, so the network
seeded at initialization is announced by the first tick.
"""

from __future__ import annotations

from functools import partial

from .network_counts import count_days, cycle_count
from .network_intake import due_deliveries, pick_shipment
from .network_purchases import check_purchasing, due_settlements, settle_purchase
from .network_stock import (
    announce,
    apply_arrival,
    arrived_orders,
    reorder,
    seed_network,
)
from .records import build_runtime

__all__ = ["reconcile_network", "seed"]


def seed(persistence, config, *, owner_id: str) -> None:
    """Persist the configured network, its opening stock and its ledger."""
    if config.network.purchasing is not None:
        check_purchasing(persistence, config.network)
    context, _ = build_runtime(persistence, owner_id=owner_id, now=config.start_at)
    with persistence.transaction() as uow:
        for entity in seed_network(context, config.network, start_at=config.start_at):
            uow.save_entity(entity)


def _due_facts(persistence, engine, config) -> list:
    now = engine.context.clock.now
    facts = [(at, 0, order_id, partial(apply_arrival, persistence, engine, entity_type, order_id))
             for at, entity_type, order_id in arrived_orders(persistence)]
    if config.network.purchasing is not None:
        facts.extend((at, 0, delivery.delivery_id,
                      partial(settle_purchase, persistence, engine, config, contract, delivery))
                     for at, contract, delivery in due_settlements(persistence, now))
    facts.extend((day, 1, day.isoformat(), partial(cycle_count, persistence, engine, config, day))
                 for day in count_days(persistence, now))
    facts.extend((at, 2, delivery.delivery_id, partial(pick_shipment, persistence, engine, config, delivery))
                 for at, delivery in due_deliveries(persistence, now))
    return sorted(facts, key=lambda fact: fact[:3])


def reconcile_network(persistence, engine, config) -> None:
    """Announce what an interrupted tick left, book every stock fact due by now, then replenish."""
    announce(persistence, engine)
    for *_order, book in _due_facts(persistence, engine, config):
        book()
        announce(persistence, engine)
    for line in config.network.stock:
        reorder(persistence, engine, config, line)
        announce(persistence, engine)
