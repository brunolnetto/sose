"""Deterministic PC6 recovery workloads for the composition benchmarks (#728).

Used only by ``test_composition_recovery_*.py``. Every identity, timestamp and
payload is derived from the correlation and the index, so two builds of the same
workload are equal record for record.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

from sose.composition.model import (
    BoundaryConsumption,
    BoundaryDelivery,
    BoundaryMessage,
    DeliveryStatus,
)
from sose.core.events import Command
from sose.core.resource_identity import ResourcePoolContract

NOW = datetime(2026, 12, 1, 9, tzinfo=UTC)

# Certified but never issued by these workloads: every journal Command keeps its
# unmapped admission semantics, as in the SQLite recovery tests (#634).
NEUTRAL_POLICY = {
    "composition.post_replenishment_journal": ResourcePoolContract(
        resource_type="journal_clerk", pool_id="benchmark-composition-recovery",
        scope="shared", capacity=1,
    ),
}
PENDING_INTENT = "composition.post_customer_journal"
FOREIGN_INTENT = "composition.some_other_domain_effect"


@dataclass(frozen=True, slots=True)
class Accepted:
    """One consumed delivery and the Command its ACK committed (if any)."""

    message: BoundaryMessage
    delivery: BoundaryDelivery
    effect_id: str
    command: Command | None

    @property
    def pending(self) -> bool:
        return self.command is not None and self.command.name == PENDING_INTENT


def accepted(correlation: str, index: int, size: int) -> Accepted:
    """``index % 4``: 0 and 1 pending, 2 certified (no Command), 3 foreign intent."""
    journal_id = f"journal-{correlation}-{index:06d}"
    message = BoundaryMessage.create(
        contract_name="accounting.entry_requested", contract_version=1,
        source_domain="cards_payments", source_identity=f"{correlation}:{index:06d}",
        destination_domain="record_to_report", occurrence_key=f"{correlation}:{index:06d}",
        correlation_id=correlation, causation_id=None,
        # Newest first: insertion order is the reverse of the scan's order.
        produced_at=NOW + timedelta(seconds=size - index),
        payload={"journal_id": journal_id},
    )
    effect_id = f"effect-{message.message_id}"
    delivery = replace(
        BoundaryDelivery.pending(message), status=DeliveryStatus.CONSUMED,
        consumed_at=NOW, consumer_effect_id=effect_id,
    )
    kind = index % 4
    command = None if kind == 2 else Command(
        command_id=effect_id, name=FOREIGN_INTENT if kind == 3 else PENDING_INTENT,
        entity_type="journal_entry", entity_id=journal_id, due_at=NOW,
    )
    return Accepted(message, delivery, effect_id, command)


def seed_backlog(persistence, *, correlation: str, size: int) -> tuple[Accepted, ...]:
    """Write ``size`` consumed deliveries in one transaction; return them in index order."""
    backlog = tuple(accepted(correlation, index, size) for index in range(size))
    with persistence.transaction() as uow:
        for item in backlog:
            uow.save_boundary_message(item.message)
            uow.save_boundary_delivery(item.delivery)
            uow.save_boundary_consumption(BoundaryConsumption.create(
                delivery=item.delivery, consumer_effect_id=item.effect_id, consumed_at=NOW,
            ))
            if item.command is not None:
                uow.save_command(item.command)
    return backlog


def close(persistence) -> None:
    closer = getattr(persistence, "close", None)
    if callable(closer):
        closer()
