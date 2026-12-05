"""At-most-once markers for directly dispatched commands (#811).

A scheduled command is consumed once because its durable work is deleted in the
transaction that executes it. ``Engine.dispatch_probabilistic`` dispatches
directly, so it records a marker event with a deterministic id in the same
transaction; replaying the same command finds the marker and does nothing.
"""

from __future__ import annotations

from sose.core.events import Command, DomainEvent
from sose.core.identity import deterministic_id

CONSUMED_EVENT = "engine.command_consumed"


def consumed_marker_id(owner_id: str, command_id: str) -> str:
    return deterministic_id("event", owner_id, CONSUMED_EVENT, command_id)


def consumed_marker(command: Command, *, owner_id: str, occurred_at, tick: int) -> DomainEvent:
    return DomainEvent(
        event_id=consumed_marker_id(owner_id, command.command_id),
        name=CONSUMED_EVENT,
        entity_type=command.entity_type,
        entity_id=command.entity_id,
        occurred_at=occurred_at,
        tick=tick,
        payload={"command": command.name},
        causation_id=command.command_id,
        correlation_id=command.correlation_id,
        owner_id=owner_id,
    )
