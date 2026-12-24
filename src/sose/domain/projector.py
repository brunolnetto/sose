"""Reference bridge that exports committed domain entities to a DomainWarehouse."""

from __future__ import annotations

from collections.abc import Iterable

from sose.core.capability import supports
from sose.core.identity import deterministic_id
from sose.domain.outbox import DomainMutationOutbox
from sose.domain.warehouse import DomainMutation, DomainWarehouse
from sose.persistence.base import EntityReads, PersistenceCore


class DomainWarehouseProjector:
    """Project committed execution shadows through the durable domain outbox.

    Engine entities remain execution shadows until the kernel can read business
    state directly from DomainWarehouse.  The warehouse is nevertheless a
    physically independent, idempotently recoverable representation of domain
    truth for consumers.
    """

    def __init__(self, persistence: PersistenceCore, warehouse: DomainWarehouse) -> None:
        self.persistence = persistence
        self.outbox = DomainMutationOutbox(persistence, warehouse)

    def prepare_entities(self, identities: Iterable[tuple[str, str]]) -> int:
        prepared = 0
        for entity in self._committed(tuple(identities)):
            if entity is None:
                continue
            mutation = DomainMutation(
                mutation_id=deterministic_id(
                    "domain-entity-version",
                    entity.entity_type,
                    entity.id,
                    entity.version,
                ),
                entity=entity,
            )
            self.outbox.prepare(mutation)
            prepared += 1
        return prepared

    def _committed(self, identities: tuple[tuple[str, str], ...]) -> list:
        """Committed entities, through ``entity_reads`` when the store has it.

        A core-only store (ADR-0022) is read through one unit of work instead.
        """
        persistence = self.persistence
        if supports(persistence, EntityReads):
            return [persistence.entity(kind, entity_id) for kind, entity_id in identities]
        with persistence.transaction() as uow:
            return [uow.get_entity(kind, entity_id) for kind, entity_id in identities]

    def sync_entities(self, identities: Iterable[tuple[str, str]]) -> int:
        self.prepare_entities(identities)
        return self.outbox.flush()
