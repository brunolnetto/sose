from __future__ import annotations

from dataclasses import dataclass, fields
from typing import Any

from sose.core.diagnostics_references import reference_issues
from sose.core.runtime import SimulationPosition
from sose.persistence.base import (
    BatchCommandExistence,
    OwnerEventCount,
    PersistenceCore,
    ReadSnapshot,
)


@dataclass(frozen=True, slots=True)
class DiagnosticIssue:
    code: str
    message: str


@dataclass(frozen=True, slots=True)
class RuntimeCounts:
    events: int
    scheduled_work: int
    scenario_decisions: int
    scenario_activations: int
    resource_demands: int
    resource_reservations: int
    resource_release_intents: int
    store_items: int
    store_put_intents: int
    store_get_requests: int
    store_get_results: int
    container_operation_intents: int
    container_operation_results: int
    preemptive_resource_demands: int
    preemptive_resource_reservations: int
    preemptive_resource_release_intents: int
    resource_preemption_results: int
    sink_deliveries_pending: int = 0
    sink_deliveries_failed: int = 0


_NO_COUNTS = RuntimeCounts(**{field.name: 0 for field in fields(RuntimeCounts)})


@dataclass(frozen=True, slots=True)
class UnattributedDiagnostics:
    """Records that carry no owner, so no owner's diagnostics can claim them (#857).

    Store, Container and preemptive Resource records have no ``owner_id``; normal
    Resource records have one only when written by an owned manager. These are
    the same for every owner of a store and never enter an owner's ``counts``,
    ``issues`` or ``healthy``. Events, ScheduledWork, scenario state and sink
    deliveries are always attributed, so their counts here are zero.
    """

    counts: RuntimeCounts = _NO_COUNTS
    issues: tuple[DiagnosticIssue, ...] = ()

    @property
    def healthy(self) -> bool:
        return not self.issues


@dataclass(frozen=True, slots=True)
class RuntimeDiagnostics:
    """One owner's runtime view: ``counts``/``issues`` hold only its records."""

    position: SimulationPosition | None
    counts: RuntimeCounts
    issues: tuple[DiagnosticIssue, ...]
    unattributed: UnattributedDiagnostics = UnattributedDiagnostics()

    @property
    def healthy(self) -> bool:
        """The owner's own health; see ``unattributed.healthy`` for shared records."""
        return not self.issues


# Record families read once per diagnostics call. Only normal Resource records
# carry ``owner_id``; the others carry no owner (#857).
_OWNED_FAMILIES = frozenset({
    "resource_demands", "resource_reservations", "resource_release_intents",
})
_COUNTED_FAMILIES = (
    "resource_demands", "resource_reservations", "resource_release_intents",
    "store_items", "store_put_intents", "store_get_requests", "store_get_results",
    "container_operation_intents", "container_operation_results",
    "preemptive_resource_demands", "preemptive_resource_reservations",
    "preemptive_resource_release_intents", "resource_preemption_results",
)
_RECORD_FAMILIES = (*_COUNTED_FAMILIES, "container_states")
_DEFINITION_READERS = {
    "resource": "resource_definitions",
    "store": "store_definitions",
    "container": "container_definitions",
    "preemptive": "preemptive_resource_definitions",
}


def _append_missing_command_issues(
    issues: list[DiagnosticIssue],
    persistence: PersistenceCore,
    scheduled,
) -> None:
    if isinstance(persistence, BatchCommandExistence):
        missing_command_ids = persistence.missing_command_ids(work.command_id for work in scheduled)
    else:
        # Preserve compatibility with third-party Persistence implementations
        # that have not adopted the optional batch capability.
        missing_command_ids = frozenset(
            work.command_id for work in scheduled if persistence.command(work.command_id) is None
        )

    for work in scheduled:
        if work.command_id in missing_command_ids:
            issues.append(
                DiagnosticIssue(
                    "scheduled.command_missing",
                    f"scheduled work {work.work_id} references missing command {work.command_id}",
                )
            )


def _sink_delivery_health(sink_deliveries) -> tuple[tuple[Any, ...], tuple[Any, ...]]:
    pending_sink_deliveries = tuple(
        delivery for delivery in sink_deliveries if delivery.status == "pending"
    )
    failed_sink_deliveries = tuple(
        delivery for delivery in pending_sink_deliveries if delivery.last_error is not None
    )
    return pending_sink_deliveries, failed_sink_deliveries


def collect_runtime_diagnostics(persistence: PersistenceCore, *, owner_id: str) -> RuntimeDiagnostics:
    """Inspect one owner's durable runtime truth without mutating it."""
    if not isinstance(owner_id, str) or not owner_id.strip():
        raise ValueError("owner_id must not be empty")

    if isinstance(persistence, ReadSnapshot):
        with persistence.read_snapshot() as snapshot:
            return _collect_runtime_diagnostics(snapshot, owner_id=owner_id)
    return _collect_runtime_diagnostics(persistence, owner_id=owner_id)


def _read_families(persistence: PersistenceCore) -> dict[str, tuple[Any, ...]]:
    return {name: tuple(getattr(persistence, name)()) for name in _RECORD_FAMILIES}


def _views(
    families: dict[str, tuple[Any, ...]],
    owner_id: str,
) -> tuple[dict[str, tuple[Any, ...]], dict[str, tuple[Any, ...]]]:
    """Split the record families into the owner's records and the unattributed ones.

    Only normal Resource records carry ``owner_id``; a record owned by another
    owner is in neither view. Every other family carries no owner (#857).
    """
    owned: dict[str, tuple[Any, ...]] = {}
    unattributed: dict[str, tuple[Any, ...]] = {}
    for name, records in families.items():
        if name in _OWNED_FAMILIES:
            owned[name] = tuple(record for record in records if record.owner_id == owner_id)
            unattributed[name] = tuple(record for record in records if record.owner_id is None)
        else:
            owned[name] = ()
            unattributed[name] = records
    return owned, unattributed


def _family_counts(records: dict[str, tuple[Any, ...]]) -> dict[str, int]:
    return {name: len(records[name]) for name in _COUNTED_FAMILIES}


def _wrap(issues) -> list[DiagnosticIssue]:
    return [DiagnosticIssue(code, message) for code, message in issues]


def _unattributed_diagnostics(definitions, records) -> UnattributedDiagnostics:
    return UnattributedDiagnostics(
        counts=RuntimeCounts(
            events=0, scheduled_work=0, scenario_decisions=0, scenario_activations=0,
            **_family_counts(records),
        ),
        issues=tuple(_wrap(reference_issues(definitions, records))),
    )


def _collect_runtime_diagnostics(
    persistence: PersistenceCore,
    *,
    owner_id: str,
) -> RuntimeDiagnostics:
    issues: list[DiagnosticIssue] = []

    # Snapshot every durable collection once. Besides making diagnostics cheaper
    # on remote stores, this ensures counts and referential checks describe the
    # same observation rather than independent reads.
    scheduled = tuple(work for work in persistence.scheduled_work() if work.owner_id == owner_id)
    if isinstance(persistence, OwnerEventCount):
        event_count = persistence.count_events(owner_id=owner_id)
    else:
        event_count = sum(event.owner_id == owner_id for event in persistence.events())
    definitions = {kind: tuple(getattr(persistence, reader)())
                   for kind, reader in _DEFINITION_READERS.items()}
    owned, unattributed = _views(_read_families(persistence), owner_id)
    # A sink delivery belongs to the job of its batch; a job's Engine owner is
    # its job id (``sose.jobs``), so the owner's deliveries are its job's.
    sink_deliveries = persistence.sink_deliveries(job_id=owner_id)

    _append_missing_command_issues(
        issues,
        persistence,
        scheduled,
    )
    issues.extend(_wrap(reference_issues(definitions, owned)))

    pending_sink_deliveries, failed_sink_deliveries = _sink_delivery_health(sink_deliveries)
    issues.extend(
        DiagnosticIssue(
            "sink.delivery_failed",
            f"sink delivery {delivery.delivery_id} to "
            f"{delivery.sink_name!r} failed: {delivery.last_error}",
        )
        for delivery in failed_sink_deliveries
    )

    scenario_state = persistence.scenario_state(owner_id=owner_id)
    counts = RuntimeCounts(
        events=event_count,
        scheduled_work=len(scheduled),
        scenario_decisions=0 if scenario_state is None else len(scenario_state.decisions),
        scenario_activations=0 if scenario_state is None else len(scenario_state.activations),
        **_family_counts(owned),
        sink_deliveries_pending=len(pending_sink_deliveries),
        sink_deliveries_failed=len(failed_sink_deliveries),
    )
    return RuntimeDiagnostics(
        position=persistence.simulation_position(owner_id=owner_id),
        counts=counts,
        issues=tuple(issues),
        unattributed=_unattributed_diagnostics(definitions, unattributed),
    )
