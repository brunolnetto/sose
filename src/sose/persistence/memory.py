from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, fields
from typing import TYPE_CHECKING

from sose.composition.bindings import CustomerSettlementBinding
from sose.composition.effects import BusinessEffectApplied
from sose.composition.model import BoundaryConsumption, BoundaryDelivery, BoundaryMessage
from sose.core.events import Command, DomainEvent
from sose.core.runtime import (
    ContainerDefinition,
    ContainerOperationIntent,
    ContainerOperationResult,
    ContainerState,
    DurableStoreItem,
    PreemptiveOccupancy,
    PreemptiveResourceDefinition,
    PreemptiveResourceDemand,
    PreemptiveResourceReleaseIntent,
    PreemptiveResourceReservation,
    ResourceDefinition,
    ResourceDemand,
    ResourceOccupancy,
    ResourcePreemptionResult,
    ResourceReleaseIntent,
    ResourceReservation,
    ScheduledWork,
    SimulationPosition,
    StoreDefinition,
    StoreGetRequest,
    StoreGetResult,
    StorePutIntent,
)
from sose.domain.delivery import DomainDelivery
from sose.domain.entity import Entity
from sose.jobs.model import SimulationJobState
from sose.scenarios.model import ScenarioRuntimeState
from sose.sinks.model import SinkCheckpoint, SinkDelivery

if TYPE_CHECKING:
    from sose.accounting.durable import PostingRecord

from .memory_fencing import (
    MemoryWriterFencingMixin,
    ScopedWriterLease,
    StaleWriterError,
    WriterLease,
    hide_fencing_on_instance,
    hide_inherited_fencing,
)
from .memory_reads import MemoryCommittedReadsMixin
from .memory_uow_boundary import BoundaryRecordsUnitOfWorkMixin
from .memory_uow_core import CoreRecordsUnitOfWorkMixin
from .memory_uow_postings import PostingRecordsUnitOfWorkMixin
from .memory_uow_resources import ResourceRecordsUnitOfWorkMixin
from .memory_uow_stores import StoreContainerRecordsUnitOfWorkMixin


@dataclass
class _State:
    entities: dict[tuple[str, str], Entity] = field(default_factory=dict)
    events: list[DomainEvent] = field(default_factory=list)
    commands: dict[str, Command] = field(default_factory=dict)
    scheduled_work: dict[str, ScheduledWork] = field(default_factory=dict)
    simulation_positions: dict[str, SimulationPosition] = field(default_factory=dict)
    scenario_states: dict[str, ScenarioRuntimeState] = field(default_factory=dict)
    resource_definitions: dict[str, ResourceDefinition] = field(default_factory=dict)
    resource_demands: dict[str, ResourceDemand] = field(default_factory=dict)
    resource_reservations: dict[str, ResourceReservation] = field(default_factory=dict)
    resource_release_intents: dict[str, ResourceReleaseIntent] = field(default_factory=dict)
    # Owner-stamped grant history by occupancy_id (#838); empty for unstamped queues.
    resource_occupancies: dict[str, ResourceOccupancy] = field(default_factory=dict)
    # Owner-stamped preemptive grant history by occupancy_id (#909); empty for
    # unstamped queues.
    preemptive_occupancies: dict[str, PreemptiveOccupancy] = field(default_factory=dict)
    store_definitions: dict[str, StoreDefinition] = field(default_factory=dict)
    store_items: dict[str, DurableStoreItem] = field(default_factory=dict)
    store_put_intents: dict[str, StorePutIntent] = field(default_factory=dict)
    store_get_requests: dict[str, StoreGetRequest] = field(default_factory=dict)
    store_get_results: dict[str, StoreGetResult] = field(default_factory=dict)
    container_definitions: dict[str, ContainerDefinition] = field(default_factory=dict)
    container_states: dict[str, ContainerState] = field(default_factory=dict)
    container_operation_intents: dict[str, ContainerOperationIntent] = field(default_factory=dict)
    container_operation_results: dict[str, ContainerOperationResult] = field(default_factory=dict)
    preemptive_resource_definitions: dict[str, PreemptiveResourceDefinition] = field(
        default_factory=dict
    )
    preemptive_resource_demands: dict[str, PreemptiveResourceDemand] = field(default_factory=dict)
    preemptive_resource_reservations: dict[str, PreemptiveResourceReservation] = field(
        default_factory=dict
    )
    preemptive_resource_release_intents: dict[str, PreemptiveResourceReleaseIntent] = field(
        default_factory=dict
    )
    resource_preemption_results: dict[str, ResourcePreemptionResult] = field(default_factory=dict)
    job_states: dict[str, SimulationJobState] = field(default_factory=dict)
    sink_deliveries: dict[str, SinkDelivery] = field(default_factory=dict)
    sink_checkpoints: dict[tuple[str, str], SinkCheckpoint] = field(default_factory=dict)
    boundary_messages: dict[str, BoundaryMessage] = field(default_factory=dict)
    boundary_deliveries: dict[str, BoundaryDelivery] = field(default_factory=dict)
    boundary_consumptions: dict[str, BoundaryConsumption] = field(default_factory=dict)
    business_effects: dict[str, BusinessEffectApplied] = field(default_factory=dict)
    customer_settlement_bindings: dict[tuple[str, str], CustomerSettlementBinding] = field(
        default_factory=dict
    )
    domain_deliveries: dict[str, DomainDelivery] = field(default_factory=dict)
    # Accounting posting entries keyed by entry_id (#739, ADR-0017); append-only.
    posting_entries: dict[str, PostingRecord] = field(default_factory=dict)
    committed_ticks: dict[str, int] = field(default_factory=dict)


def fork_state(state: _State) -> _State:
    """Create a transaction-local structural copy of durable state.

    Top-level mutable collections are copied, while existing record objects are
    shared until a UnitOfWork explicitly reads/saves them through methods that
    already deepcopy values. This avoids an O(total object graph) deepcopy at
    transaction entry without weakening rollback isolation.
    """

    values: dict[str, object] = {}
    for field_info in fields(_State):
        value = getattr(state, field_info.name)
        if isinstance(value, dict):
            values[field_info.name] = dict(value)
        elif isinstance(value, list):
            values[field_info.name] = list(value)
        else:
            values[field_info.name] = value
    return _State(**values)


class MemoryUnitOfWork(
    BoundaryRecordsUnitOfWorkMixin,
    CoreRecordsUnitOfWorkMixin,
    ResourceRecordsUnitOfWorkMixin,
    StoreContainerRecordsUnitOfWorkMixin,
    PostingRecordsUnitOfWorkMixin,
):
    def __init__(self, working: _State, owner: MemoryPersistence, *, fence=None) -> None:
        self._working = working
        self._owner = owner
        # Set by fenced MemoryPersistence transactions: re-checks the writer epoch
        # while the working state is published (memory_fencing._CommitFence).
        self._fence = fence
        self._closed = False
        self._dirty_records: set[tuple[str, object]] = set()

    @property
    def dirty_records(self) -> frozenset[tuple[str, object]]:
        """Internal record identities touched by this unit of work."""
        return frozenset(self._dirty_records)

    def _mark_dirty(self, collection: str, key: object) -> None:
        self._dirty_records.add((collection, key))

    def commit(self) -> None:
        store_overlap = (
            self._working.store_get_requests.keys() & self._working.store_get_results.keys()
        )
        if store_overlap:
            request_id = min(store_overlap)
            raise ValueError(f"store get identity cannot be pending and completed: {request_id}")
        container_overlap = (
            self._working.container_operation_intents.keys()
            & self._working.container_operation_results.keys()
        )
        if container_overlap:
            request_id = min(container_overlap)
            raise ValueError(
                f"container operation identity cannot be pending and completed: {request_id}"
            )
        if self._fence is None:
            self._owner._state = self._working
        else:
            with self._fence.publishing():
                self._owner._state = self._working
        self._closed = True

    def rollback(self) -> None:
        self._closed = True


@dataclass(slots=True)
class _TransactionLifetime:
    """Shared mutable lifetime across copied asyncio ContextVar contexts."""

    active: bool = True


def _transaction_tracker(store):
    """Lazy bootstrap for explicit adapter/coverage probes skipping __init__."""
    tracker = getattr(store, "_transaction_depth", None)
    if tracker is None:
        tracker = ContextVar(
            f"sose-memory-transaction-depth-{id(store)}",
            default=(),
        )
        store._transaction_depth = tracker
    return tracker


def tracked_transaction_depth(factory):
    """Track the live transaction context in Memory-derived persistence adapters.

    Overrides that construct their own UoW must opt in as well; otherwise a
    nested queue service can fork/commit an inner snapshot that disagrees with
    its outer UoW (especially the incremental JSONL journal).
    """

    @contextmanager
    def scope(self, *args, **kwargs):
        lifetime = _TransactionLifetime()
        tracker = _transaction_tracker(self)
        inherited = tracker.get()
        token = tracker.set((*inherited, lifetime))
        try:
            with factory(self, *args, **kwargs) as uow:
                yield uow
        finally:
            # Child tasks may inherit this ContextVar by reference. Mark the
            # shared lifetime dead BEFORE resetting the parent's context.
            lifetime.active = False
            tracker.reset(token)

    return scope


__all__ = [
    "MemoryPersistence",
    "MemoryUnitOfWork",
    "ScopedWriterLease",
    "StaleWriterError",
    "WriterLease",
    "fork_state",
    "tracked_transaction_depth",
]


class MemoryPersistence(MemoryWriterFencingMixin, MemoryCommittedReadsMixin):
    """In-process persistence with process-local writer fencing (#637).

    ``claim_writer``/``claim_scoped_writer`` and ``transaction(owner_epoch=...,
    writer_scope=...)`` follow the SQLite/PostgreSQL contract; see
    ``memory_fencing``. The leases are process-local, not durable
    (``durable_writer_fencing = False``), and do not make concurrent writers of
    different scopes safe against each other: a memory transaction publishes a
    whole-state fork and the last commit wins.

    A subclass that replaces ``transaction`` does not inherit this fencing unless
    it provides its own: on JSONL journal, full-snapshot SQLite, DuckDB, DuckLake
    and ClickHouse the fencing methods are ``None``. Read-only snapshot views have
    no fencing methods either (they would report epochs of nothing).
    """

    durable_writer_fencing = False

    def __init_subclass__(cls, **kwargs) -> None:
        super().__init_subclass__(**kwargs)
        hide_inherited_fencing(cls, MemoryPersistence)

    def __init__(self) -> None:
        self._state = _State()
        # Queryable per async/thread context. Memory UoW forks must never be
        # mistaken for nested commits: the outer fork can overwrite the inner.
        self._transaction_depth = ContextVar(
            f"sose-memory-transaction-depth-{id(self)}",
            default=(),
        )
        self._active_read_snapshot = ContextVar(
            f"sose-memory-read-snapshot-{id(self)}",
            default=None,
        )
        self._read_only = False

    @property
    def transaction_depth(self) -> int:
        return sum(lifetime.active for lifetime in _transaction_tracker(self).get())

    def _snapshot_state(self) -> _State:
        """Return the state version observed by a read-snapshot operation."""
        return self._state

    @staticmethod
    def _read_view(state: _State) -> MemoryPersistence:
        """Build an in-memory read facade without copying the captured state."""
        view = MemoryPersistence()
        view._state = state
        view._read_only = True
        hide_fencing_on_instance(view)
        return view

    @contextmanager
    def read_snapshot(self) -> Iterator[MemoryPersistence]:
        """Yield one detached read-only view for this context and nested scopes."""
        active = self._active_read_snapshot.get()
        if active is not None:
            yield active
            return
        if self.transaction_depth:
            raise RuntimeError("cannot open read snapshot inside a write transaction")

        view = self._read_view(self._snapshot_state())
        token = self._active_read_snapshot.set(view)
        try:
            yield view
        finally:
            self._active_read_snapshot.reset(token)

    @tracked_transaction_depth
    @contextmanager
    def transaction(
        self,
        *,
        owner_epoch: int | None = None,
        writer_scope: str | None = None,
        owner_id: str | None = None,
    ) -> Iterator[MemoryUnitOfWork]:
        if self._read_only:
            raise RuntimeError("read snapshot is read-only")
        if owner_id is not None and not owner_id:
            raise ValueError("owner_id must not be empty")
        fence = self._commit_fence(owner_epoch, writer_scope)
        uow = MemoryUnitOfWork(fork_state(self._state), self, fence=fence)
        try:
            yield uow
            if not uow._closed:
                uow.commit()
        except Exception:
            uow.rollback()
            raise

    def boundary_protocol_snapshot(
        self,
    ) -> tuple[
        tuple[BoundaryMessage, ...], tuple[BoundaryDelivery, ...], tuple[BoundaryConsumption, ...]
    ]:
        """Read three protocol families from one immutable in-memory snapshot.

        This never opens a mutation transaction or publishes the forked state.
        Persistent subclasses override it with a coherent database snapshot.
        """
        uow = MemoryUnitOfWork(fork_state(self._state), self)
        try:
            return (
                uow.boundary_messages(),
                uow.boundary_deliveries(),
                uow.boundary_consumptions(),
            )
        finally:
            uow.rollback()
