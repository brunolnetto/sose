"""The consumer-side effects shared by the digital-chain intakes (#1079, ADR-0006).

An intake handler runs inside the boundary consumption transaction and writes
only its own domain's state: it creates entities and schedules their
transitions as durable ``ScheduledWork``. :class:`IntakeEffects` gives every
entity and every command a deterministic identity keyed by the intake's prefix,
so a retried consumption finds the same records, and it can withdraw a scheduled
command in the same transaction (a compensation: a revoked entitlement's usage
that has not happened yet).
"""

from __future__ import annotations

from datetime import datetime

from sose.core.identity import deterministic_id
from sose.domain.entity import Entity

__all__ = ["IntakeEffects"]


class IntakeEffects:
    """Entities and durable commands of one intake, keyed by ``prefix``."""

    def __init__(self, engine, prefix: str) -> None:
        self.engine, self.prefix = engine, prefix

    def create(self, entity_type: str, key: tuple[object, ...], attributes: dict) -> Entity:
        """A new ``pending`` entity; its first transition is scheduled by the caller."""
        return self.engine.context.entities.create(Entity, key=(self.prefix, *key), entity_type=entity_type,
                                                   state="pending", attributes=attributes)

    def entity_id(self, entity_type: str, key: tuple[object, ...]) -> str:
        """The id :meth:`create` gives an entity of ``entity_type`` and ``key``."""
        return deterministic_id("entity", entity_type, self.prefix, *key)

    def command(self, target: Entity, event: str, due_at: datetime, correlation_id: str, **payload):
        return self.engine.context.commands.create(event, target=target, due_at=due_at,
                                                   correlation_id=correlation_id, payload=payload,
                                                   key=(self.prefix, target.id, event))

    def schedule(self, uow, entities, commands) -> None:
        """Save ``entities`` and schedule ``commands`` in the consumption transaction."""
        for entity in entities:
            uow.save_entity(entity)
        self.engine.scheduler.schedule_in(uow, tuple(commands))

    def withdraw(self, uow, target_id: str, event: str) -> bool:
        """Delete the pending command ``event`` of ``target_id`` and its work; ``False`` if none is pending."""
        owner = self.engine.owner_id
        command_id = deterministic_id("command", owner, self.prefix, target_id, event)
        work_id = deterministic_id("scheduled-work", owner, command_id)
        if uow.get_scheduled_work(work_id) is None:
            return False
        uow.delete_scheduled_work(work_id)
        uow.delete_command(command_id)
        return True
