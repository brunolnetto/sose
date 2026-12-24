"""Committed entity reads on any persistence (#978, ADR-0022).

``entity`` and ``entities`` are the ``entity_reads`` capability
(``sose.persistence.base.EntityReads``), not core. :func:`entity_reads_of` returns
a persistence that has them unchanged, and gives a core-only one an equivalent
read through a core unit of work (``get_entity`` / ``entities``), one transaction
per read. ``core`` may not import ``persistence`` here (ADR-0021), so
:class:`EntityReader` is a structural twin; a test keeps the two in step.
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from sose.core.capability import supports


@runtime_checkable
class EntityReader(Protocol):
    """Twin of ``sose.persistence.base.EntityReads``."""

    def entity(self, entity_type: str, entity_id: str) -> Any: ...
    def entities(self) -> Any: ...


class TransactionEntityReads:
    """A core-only persistence with ``entity_reads`` answered by its units of work.

    A store that has one of the two methods keeps it; every other attribute is the
    wrapped persistence's own.
    """

    def __init__(self, persistence: Any) -> None:
        self.persistence = persistence

    def __getattr__(self, name: str) -> Any:
        if name == "persistence":
            raise AttributeError(name)
        return getattr(self.persistence, name)

    def entity(self, entity_type: str, entity_id: str) -> Any:
        own = getattr(self.persistence, "entity", None)  # a partial reader keeps its own
        if callable(own):
            return own(entity_type, entity_id)
        with self.persistence.transaction() as uow:
            return uow.get_entity(entity_type, entity_id)

    def entities(self) -> tuple[Any, ...]:
        own = getattr(self.persistence, "entities", None)
        if callable(own):
            return own()
        with self.persistence.transaction() as uow:
            return tuple(uow.entities())


def entity_reads_of(persistence: Any) -> Any:
    """``persistence`` itself when it has ``entity_reads``, else a unit-of-work view."""
    if supports(persistence, EntityReader):
        return persistence
    return TransactionEntityReads(persistence)


__all__ = ["EntityReader", "TransactionEntityReads", "entity_reads_of"]
