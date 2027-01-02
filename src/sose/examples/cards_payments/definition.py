from datetime import datetime

from sose.core.entity_reads import entity_reads_of
from sose.domain.config import DomainDefinition
from sose.export.attributes import WHEN_OBSERVED, AttributeColumn
from sose.persistence.base import Persistence

from .config import CardsPaymentsConfig
from .payment_intake import reconcile_intake
from .simulation import (
    build_runtime,
    reconcile_authorization,
    reconcile_capture_and_schedule_settlement,
    reconcile_settlement,
    seed_reference,
)


def _build(persistence: Persistence, config: CardsPaymentsConfig, now: datetime, tick: int, owner_id: str):
    return build_runtime(persistence, owner_id=owner_id, now=now, tick=tick, step=config.tick_step, random_seed=config.random_seed)

def _seed(persistence: Persistence, config: CardsPaymentsConfig, owner_id: str):
    if config.payment_intake is not None:
        # Payments come from billing domains' requests (#1077): no reference payment.
        return None
    return seed_reference(
        persistence, owner_id=owner_id,
        now=config.start_at,
        amount=config.amount,
        currency=config.currency,
        processor_capacity=config.processor_capacity,
    )

def _reconcile_tick(persistence, engine, backend, config, entities):
    if config.payment_intake is not None:
        reconcile_intake(persistence, engine, config)
        return
    persistence = entity_reads_of(persistence)
    payment = persistence.entity("card_payment", entities.payment_id)
    if payment is None:
        raise RuntimeError("configured payment was not persisted")

    if payment.state == "authorization_requested":
        reconcile_authorization(
            persistence,
            engine,
            backend,
            entities=entities,
            outcome="authorize",
        )
        payment = persistence.entity("card_payment", entities.payment_id)

    if payment is not None and payment.state == "authorized":
        reconcile_capture_and_schedule_settlement(
            persistence,
            engine,
            backend,
            entities=entities,
            delay=config.settlement_delay,
        )
        return

    if payment is not None and payment.state == "settlement_pending":
        reconcile_settlement(
            persistence,
            engine,
            backend,
            entities=entities,
            outcome="success",
        )


def _column(name: str, column_type: str, meaning: str, value_kind: str) -> AttributeColumn:
    # ``when_observed``: the reference payment carries none of these attributes,
    # so canonical exports keep their columns (#1041).
    return AttributeColumn("card_payment", name, column_type, nullable=True, meaning=meaning,
                           value_kind=value_kind, emit=WHEN_OBSERVED)


# The payment intake's facts (#1077).
INTAKE_EXPORT_ATTRIBUTES = (
    _column("amount_minor", "integer", "the requested amount in integer minor units of currency", "quantity"),
    _column("requested_at", "timestamp", "when the billing domain asked for the payment", "timestamp"),
    _column("decided_at", "timestamp", "when the payment was authorized or declined", "timestamp"),
)


definition = DomainDefinition(
    name="cards_payments",
    description="Cards and payments reference domain.",
    config_model=CardsPaymentsConfig,
    build_runtime=_build,
    seed=_seed,
    reconcile_tick=_reconcile_tick,
    runtime_mutable_fields=frozenset(["tick_step","random_seed","settlement_delay"]),
    export_attributes=INTAKE_EXPORT_ATTRIBUTES,
)
