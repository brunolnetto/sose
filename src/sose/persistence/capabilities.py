"""Registry capability flags and the protocols they promise (#907, #978, ADR-0022).

A flag set to True on :class:`PersistenceCapabilities` promises the capability
protocols :data:`CAPABILITY_PROTOCOLS` names for it. The registry checks the
``Persistence``-side protocols when it creates an adapter
(:func:`verify_capabilities`); the ``UnitOfWork``-side ones are checked by
:func:`verify_unit_of_work` wherever a unit of work is at hand, and by the
conformance tests for the built-in adapters. A method present while its flag is
False is allowed: callers branch on ``supports()``, never on the flag alone.
"""

from __future__ import annotations

from dataclasses import dataclass

from sose.core.capability import supports
from sose.persistence.base import (
    EntityReads,
    EventLogReads,
    OccupancyHistoryReads,
    OccupancyHistoryUnitOfWork,
    PostingLedgerReads,
    PostingLedgerUnitOfWork,
    ScheduledSequenceQuery,
    SharedEntityReads,
)


@dataclass(frozen=True, slots=True)
class PersistenceCapabilities:
    process_durable: bool
    transactional_commits: bool
    incremental_updates: bool
    concurrent_writers: bool
    remote: bool
    analytical_reads: bool
    append_only: bool
    schema_migrations: bool
    authoritative_read_after_commit: bool = False
    conditional_writes: bool = False
    durable_job_leases: bool = False
    fencing: bool = False
    restart_reconstructible: bool = False
    # Beyond the frozen core: each promises its CAPABILITY_PROTOCOLS (ADR-0022).
    posting_ledger: bool = False
    occupancy_history: bool = False
    shared_entity_reads: bool = False
    scheduled_sequence_query: bool = False
    entity_reads: bool = False
    event_log_reads: bool = False

    def names(self) -> tuple[str, ...]:
        return tuple(
            name
            for name in (
                "process_durable",
                "transactional_commits",
                "incremental_updates",
                "concurrent_writers",
                "remote",
                "analytical_reads",
                "append_only",
                "schema_migrations",
                "authoritative_read_after_commit",
                "conditional_writes",
                "durable_job_leases",
                "fencing",
                "restart_reconstructible",
                "posting_ledger",
                "occupancy_history",
                "shared_entity_reads",
                "scheduled_sequence_query",
                "entity_reads",
                "event_log_reads",
            )
            if getattr(self, name)
        )


# Flag -> protocols the persistence itself satisfies.
PERSISTENCE_PROTOCOLS: dict[str, tuple[type, ...]] = {
    "posting_ledger": (PostingLedgerReads,),
    "occupancy_history": (OccupancyHistoryReads,),
    "shared_entity_reads": (),
    "scheduled_sequence_query": (),
    "entity_reads": (EntityReads,),
    "event_log_reads": (EventLogReads,),
}
# Flag -> protocols its units of work satisfy.
UNIT_OF_WORK_PROTOCOLS: dict[str, tuple[type, ...]] = {
    "posting_ledger": (PostingLedgerUnitOfWork,),
    "occupancy_history": (OccupancyHistoryUnitOfWork,),
    "shared_entity_reads": (SharedEntityReads,),
    "scheduled_sequence_query": (ScheduledSequenceQuery,),
    "entity_reads": (),
    "event_log_reads": (),
}
CAPABILITY_PROTOCOLS: dict[str, tuple[type, ...]] = {
    flag: PERSISTENCE_PROTOCOLS[flag] + UNIT_OF_WORK_PROTOCOLS[flag]
    for flag in PERSISTENCE_PROTOCOLS
}


def _refuse_missing(
    name: str, what: str, obj: object, capabilities: PersistenceCapabilities,
    promised: dict[str, tuple[type, ...]],
) -> None:
    missing = [
        f"{flag} ({protocol.__name__})"
        for flag, protocols in promised.items() if getattr(capabilities, flag)
        for protocol in protocols if not supports(obj, protocol)
    ]
    if missing:
        raise TypeError(
            f"persistence adapter {name!r} declares capabilities its {what} "
            f"{type(obj).__name__} lacks: " + ", ".join(missing)
        )


def verify_capabilities(
    name: str, persistence: object, capabilities: PersistenceCapabilities
) -> None:
    """Refuse a persistence that lacks a protocol one of its True flags promises."""
    _refuse_missing(name, "persistence", persistence, capabilities, PERSISTENCE_PROTOCOLS)


def verify_unit_of_work(
    name: str, uow: object, capabilities: PersistenceCapabilities
) -> None:
    """Refuse a unit of work that lacks a protocol one of its True flags promises."""
    _refuse_missing(name, "unit of work", uow, capabilities, UNIT_OF_WORK_PROTOCOLS)


__all__ = [
    "CAPABILITY_PROTOCOLS",
    "PERSISTENCE_PROTOCOLS",
    "UNIT_OF_WORK_PROTOCOLS",
    "PersistenceCapabilities",
    "verify_capabilities",
    "verify_unit_of_work",
]
