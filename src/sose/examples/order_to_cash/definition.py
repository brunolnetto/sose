from datetime import datetime

from sose.core.entity_reads import entity_reads_of
from sose.domain.config import DomainDefinition
from sose.export.attributes import AttributeColumn
from sose.persistence.base import Persistence

from .card_billing import ATTEMPT, ATTEMPT_ENTITY_TYPE, reconcile_payments
from .config import OrderToCashConfig
from .records import REGISTERED_ENTITY_TYPES
from .simulation import (
    build_runtime,
    collect_receivable,
    receivable_id,
    reconcile_collection,
    reconcile_credit,
    reconcile_fulfillment,
    schedule_due,
    schedule_overdue,
    seed_reference,
    ship_invoice_and_ensure_receivable,
)


def _build(
    persistence: Persistence,
    config: OrderToCashConfig,
    now: datetime,
    tick: int,
    owner_id: str,
):
    context, engine = build_runtime(
        persistence, owner_id=owner_id,
        now=now,
        tick=tick,
        step=config.tick_step,
        random_seed=config.random_seed,
    )
    if config.card_billing is not None:
        # Payment attempts exist only with card billing (#1077).
        engine.registry.register(ATTEMPT_ENTITY_TYPE)
    return context, engine


def _seed(persistence: Persistence, config: OrderToCashConfig, owner_id: str):
    return seed_reference(
        persistence, owner_id=owner_id,
        now=config.start_at,
        amount=config.amount,
        currency=config.currency,
    )

def _order_or_error(persistence, entities):
    persistence = entity_reads_of(persistence)
    order = persistence.entity("sales_order", entities.order_id)
    if order is None:
        raise RuntimeError("sales order was not persisted")
    return order


def _receivable_or_create(persistence, engine, *, entities):
    persistence = entity_reads_of(persistence)
    receivable = persistence.entity(
        "receivable",
        receivable_id(entities.order_id),
    )
    if receivable is not None:
        return receivable
    return ship_invoice_and_ensure_receivable(
        persistence,
        engine,
        entities=entities,
    )


def _reconcile_card_billing(persistence, engine, backend, *, entities, receivable, config) -> None:
    """Card billing (#1077): pay the due receivable by card; after the last decline, collect it by case."""
    if receivable.state == "due":
        reconcile_payments(persistence, engine, config, receivable)
        return
    reconcile_collection(persistence, engine, backend, entities=entities, promise=False)


def _reconcile_receivable_state(
    persistence,
    engine,
    backend,
    config,
    *,
    entities,
    receivable,
) -> None:
    if config.card_billing is not None and receivable.state in {"due", "overdue"}:
        _reconcile_card_billing(persistence, engine, backend, entities=entities, receivable=receivable,
                                config=config)
        return
    if receivable.state == "open":
        schedule_due(
            persistence,
            engine,
            backend,
            entities=entities,
            delay=config.due_delay,
        )
        return
    if receivable.state == "due":
        if config.auto_collect:
            collect_receivable(
                persistence,
                engine,
                entities=entities,
            )
        else:
            schedule_overdue(
                persistence,
                engine,
                backend,
                entities=entities,
                delay=config.overdue_delay,
            )
        return
    if receivable.state != "overdue":
        return
    if config.auto_collect:
        collect_receivable(
            persistence,
            engine,
            entities=entities,
        )
        return
    reconcile_collection(
        persistence,
        engine,
        backend,
        entities=entities,
        promise=config.collection_promise,
    )


def _reconcile_tick(persistence, engine, backend, config, entities) -> None:
    order = _order_or_error(persistence, entities)

    if order.state in {"submitted", "credit_hold"}:
        reconcile_credit(
            persistence,
            engine,
            entities=entities,
        )
        return

    if order.state in {"ordered", "fulfilling", "partial_fulfillment"}:
        reconcile_fulfillment(
            persistence,
            engine,
            backend,
            entities=entities,
            partial=config.partial_fulfillment,
        )
        return

    if order.state in {"fulfilled", "shipped"}:
        ship_invoice_and_ensure_receivable(
            persistence,
            engine,
            entities=entities,
        )
        return

    if order.state != "invoiced":
        return

    receivable = _receivable_or_create(
        persistence,
        engine,
        entities=entities,
    )
    _reconcile_receivable_state(
        persistence,
        engine,
        backend,
        config,
        entities=entities,
        receivable=receivable,
    )


def _column(name: str, column_type: str, meaning: str, value_kind: str, *, nullable: bool = False):
    return AttributeColumn(ATTEMPT, name, column_type, nullable=nullable, meaning=meaning, value_kind=value_kind)


# Card billing's payment attempts (#1077); present only in runs that set ``card_billing``.
CARD_BILLING_COLUMNS = (
    _column("requested_at", "timestamp", "when the attempt is requested (a retry's drawn instant)", "timestamp"),
    _column("payment_id", "string", "the card payment that decided the attempt; null until its outcome",
            "identifier", nullable=True),
    _column("payment_outcome", "string", "authorized or declined; null until the outcome", "category",
            nullable=True),
)


definition = DomainDefinition(
    name="order_to_cash",
    description="Order-to-Cash reference domain.",
    config_model=OrderToCashConfig,
    build_runtime=_build,
    seed=_seed,
    reconcile_tick=_reconcile_tick,
    registered_entity_types=REGISTERED_ENTITY_TYPES,
    runtime_mutable_fields=frozenset(["tick_step","random_seed","auto_collect","collection_promise","partial_fulfillment","due_delay","overdue_delay"]),
    export_attributes=CARD_BILLING_COLUMNS,
)
