"""What one reconciliation needs, shared by both run modes (#738).

A ``Responder`` supplies the choices the process leaves open: whether screening
finds a complaint to be a duplicate, the verdict of its investigation, what an
upheld complaint gets, and whether a CAPA's effectiveness check passes.
Canonical mode reads them from the configuration (``reconcile.py``); workload
mode samples them (``workload.py``). Every other step is fixed by the charts and
the configured delays.

A step is due when the instant it waits from is at least the delay before
``now``. Every side effect is idempotent, so a retried tick completes a step that
a crash interrupted and a replayed tick changes nothing.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Protocol

from sose.domain.entity import Entity

from . import lifecycle


class Responder(Protocol):
    def duplicate_of(self, complaint: Entity) -> str | None: ...

    def verdict(self, complaint: Entity) -> tuple[str, str]: ...

    def action(self, complaint: Entity) -> str: ...

    def effective(self, capa: Entity) -> bool: ...


@dataclass(frozen=True, slots=True)
class Flow:
    """The engine, the resource backend, the configuration and the responder of one tick."""

    engine: Any
    backend: Any
    config: Any
    responder: Responder

    @property
    def store(self) -> Any:
        return self.engine.persistence

    def due(self, since: datetime, delay: timedelta) -> bool:
        return since + delay <= lifecycle.now(self.engine)

    def reread(self, entity: Entity) -> Entity:
        return self.store.entity(entity.entity_type, entity.id)
