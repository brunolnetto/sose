from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime

from sose.core.identity import deterministic_id
from sose.core.runtime_containers import (
    ContainerDefinition,
    ContainerOperationIntent,
    ContainerOperationResult,
    ContainerState,
)
from sose.core.runtime_preemption import (
    PreemptiveOccupancy,
    PreemptiveResourceDefinition,
    PreemptiveResourceDemand,
    PreemptiveResourceReleaseIntent,
    PreemptiveResourceReservation,
    ResourcePreemptionResult,
)
from sose.core.runtime_stores import (
    DurableStoreItem,
    StoreDefinition,
    StoreGetRequest,
    StoreGetResult,
    StorePutIntent,
)

# Re-exported classes here keep this module as their __module__ (codec and
# deterministic_id class paths), so they must stay importable from it.
__all__ = [
    "ContainerDefinition", "ContainerOperationIntent", "ContainerOperationResult",
    "ContainerState", "DurableStoreItem", "PreemptiveOccupancy", "PreemptiveResourceDefinition",
    "PreemptiveResourceDemand", "PreemptiveResourceReleaseIntent", "PreemptiveResourceReservation",
    "ResourceDefinition", "ResourceDemand", "ResourceOccupancy", "ResourcePreemptionResult",
    "ResourceReleaseIntent", "ResourceReservation", "ScheduledWork", "SimulationPosition",
    "StoreDefinition", "StoreGetRequest", "StoreGetResult", "StorePutIntent",
]


@dataclass(frozen=True, order=True, slots=True)
class ScheduledWork:
    """Durable semantic intent for future command execution."""

    due_at: datetime
    priority: int
    sequence: int
    work_id: str
    command_id: str
    owner_id: str

    def __init__(
        self,
        work_id: str,
        due_at: datetime,
        priority: int,
        sequence: int,
        command_id: str,
        owner_id: str,
    ) -> None:
        if not isinstance(owner_id, str) or not owner_id.strip():
            raise ValueError("owner_id must not be empty")
        object.__setattr__(self, "owner_id", owner_id)
        object.__setattr__(self, "due_at", due_at)
        object.__setattr__(self, "priority", priority)
        object.__setattr__(self, "sequence", sequence)
        object.__setattr__(self, "work_id", work_id)
        object.__setattr__(self, "command_id", command_id)


@dataclass(frozen=True, slots=True)
class SimulationPosition:
    """Durable recovery boundary for logical time, tick, and execution ordering."""

    logical_time: datetime
    execution_sequence: int
    committed_sequence: int
    logical_tick: int = 0

    def __post_init__(self) -> None:
        if self.logical_tick < 0:
            raise ValueError("logical_tick must be >= 0")
        if self.execution_sequence < 0:
            raise ValueError("execution_sequence must be >= 0")
        if self.committed_sequence < 0:
            raise ValueError("committed_sequence must be >= 0")
        if self.committed_sequence > self.execution_sequence:
            raise ValueError("committed_sequence cannot exceed execution_sequence")


@dataclass(frozen=True, slots=True)
class ResourceDefinition:
    name: str
    capacity: int

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("resource name cannot be empty")
        if self.capacity < 1:
            raise ValueError("resource capacity must be >= 1")


@dataclass(frozen=True, order=True, slots=True)
class ResourceDemand:
    priority: int
    sequence: int
    request_id: str
    resource_name: str
    requested_at: datetime
    # The Engine owner of an organization-attested job (#496); None otherwise, and
    # then omitted by the codec so standalone records keep their bytes.
    owner_id: str | None

    def __init__(
        self,
        request_id: str,
        resource_name: str,
        priority: int,
        requested_at: datetime,
        sequence: int,
        owner_id: str | None = None,
    ) -> None:
        if not request_id:
            raise ValueError("request_id cannot be empty")
        if not resource_name:
            raise ValueError("resource_name cannot be empty")
        object.__setattr__(self, "priority", priority)
        object.__setattr__(self, "sequence", sequence)
        object.__setattr__(self, "request_id", request_id)
        object.__setattr__(self, "resource_name", resource_name)
        object.__setattr__(self, "requested_at", requested_at)
        object.__setattr__(self, "owner_id", owner_id)


@dataclass(frozen=True, slots=True)
class ResourceReservation:
    reservation_id: str
    request_id: str
    resource_name: str
    acquired_at: datetime
    sequence: int = 0
    owner_id: str | None = None


@dataclass(frozen=True, slots=True)
class ResourceReleaseIntent:
    intent_id: str
    reservation_id: str
    resource_name: str
    requested_at: datetime
    owner_id: str | None = None


def occupancy_id_for(reservation_id: str, grant_ordinal: int) -> str:
    """Identity of the ``grant_ordinal``-th grant of a reservation identity (#838).

    A reservation id is derived from the request id, which a caller may request
    again after the release; each grant is then a separate occupancy.
    """
    return deterministic_id("resource-occupancy", reservation_id, grant_ordinal)


@dataclass(frozen=True, slots=True)
class ResourceOccupancy:
    """Durable history of one owner-stamped grant (#838, TRD-0008 section 3.4).

    Written in the grant's transaction with the request time and priority the
    deleted ``ResourceDemand`` held, and closed in the effective release's
    transaction (the one that deletes the reservation) with ``released_at``. It
    is never deleted. Only records with an ``owner_id`` (organization-attested
    jobs) have one, so unstamped queues, and with them the canonical runs of the
    #702 guard, persist nothing new.

    ``released_at`` is the logical time of the release intent whose release
    committed: a live release commits at that time, and a release that restart
    recovery finishes keeps it, so a crash never moves it. ``requested_at`` and
    ``priority`` are ``None`` only for a reservation granted before this record
    existed.
    """

    occupancy_id: str
    grant_ordinal: int
    reservation_id: str
    request_id: str
    resource_name: str
    owner_id: str
    sequence: int
    acquired_at: datetime
    requested_at: datetime | None = None
    priority: int | None = None
    released_at: datetime | None = None

    def __post_init__(self) -> None:
        for label in ("occupancy_id", "reservation_id", "request_id", "resource_name",
                      "owner_id"):
            value = getattr(self, label)
            if not isinstance(value, str) or not value:
                raise ValueError(f"resource occupancy {label} must be a nonempty string")
        if (isinstance(self.grant_ordinal, bool) or not isinstance(self.grant_ordinal, int)
                or self.grant_ordinal < 1
                or self.occupancy_id != occupancy_id_for(self.reservation_id, self.grant_ordinal)):
            raise ValueError("resource occupancy identity must follow its grant ordinal")
        if self.released_at is not None and self.released_at < self.acquired_at:
            raise ValueError("a resource occupancy cannot be released before its grant")

    def closed_at(self, released_at: datetime) -> ResourceOccupancy:
        """This occupancy, closed by the effective release at ``released_at``."""
        return replace(self, released_at=released_at)
