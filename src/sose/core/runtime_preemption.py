"""Durable preemptive-resource record types, split from ``sose.core.runtime``."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime

from sose.core.identity import deterministic_id


@dataclass(frozen=True, slots=True)
class PreemptiveResourceDefinition:
    name: str
    capacity: int

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("resource name cannot be empty")
        if self.capacity < 1:
            raise ValueError("resource capacity must be >= 1")


@dataclass(frozen=True, order=True, slots=True)
class PreemptiveResourceDemand:
    priority: int
    sequence: int
    request_id: str
    resource_name: str
    preempt: bool
    requested_at: datetime
    # Owner of an owner-stamped queue (#909); None otherwise, and then omitted by the
    # codec so unstamped records keep their bytes.
    owner_id: str | None

    def __init__(
        self,
        request_id: str,
        resource_name: str,
        priority: int,
        preempt: bool,
        requested_at: datetime,
        sequence: int,
        owner_id: str | None = None,
    ) -> None:
        if not request_id:
            raise ValueError("request_id cannot be empty")
        if not resource_name:
            raise ValueError("resource_name cannot be empty")
        if sequence < 1:
            raise ValueError("preemptive resource demand sequence must be >= 1")
        object.__setattr__(self, "priority", priority)
        object.__setattr__(self, "sequence", sequence)
        object.__setattr__(self, "request_id", request_id)
        object.__setattr__(self, "resource_name", resource_name)
        object.__setattr__(self, "preempt", preempt)
        object.__setattr__(self, "requested_at", requested_at)
        object.__setattr__(self, "owner_id", owner_id)


@dataclass(frozen=True, slots=True)
class PreemptiveResourceReservation:
    reservation_id: str
    request_id: str
    resource_name: str
    acquired_at: datetime
    priority: int
    sequence: int
    owner_id: str | None = None

    def __post_init__(self) -> None:
        if not self.reservation_id:
            raise ValueError("reservation_id cannot be empty")
        if not self.request_id:
            raise ValueError("request_id cannot be empty")
        if not self.resource_name:
            raise ValueError("resource_name cannot be empty")
        if self.sequence < 1:
            raise ValueError("preemptive resource reservation sequence must be >= 1")


@dataclass(frozen=True, slots=True)
class PreemptiveResourceReleaseIntent:
    intent_id: str
    reservation_id: str
    resource_name: str
    requested_at: datetime
    owner_id: str | None = None


@dataclass(frozen=True, slots=True)
class ResourcePreemptionResult:
    result_id: str
    resource_name: str
    displaced_reservation_id: str
    displaced_request_id: str
    preempting_request_id: str
    successor_reservation_id: str
    preempted_at: datetime
    sequence: int
    # The preempting request's owner (#909); None for unstamped queues.
    owner_id: str | None = None

    def __post_init__(self) -> None:
        if not self.result_id:
            raise ValueError("preemption result_id cannot be empty")
        if not self.resource_name:
            raise ValueError("resource_name cannot be empty")
        if not self.displaced_reservation_id:
            raise ValueError("displaced_reservation_id cannot be empty")
        if not self.displaced_request_id:
            raise ValueError("displaced_request_id cannot be empty")
        if not self.preempting_request_id:
            raise ValueError("preempting_request_id cannot be empty")
        if not self.successor_reservation_id:
            raise ValueError("successor_reservation_id cannot be empty")
        if self.sequence < 1:
            raise ValueError("preemption result sequence must be >= 1")



RELEASED, PREEMPTED = "released", "preempted"


def preemptive_occupancy_id_for(reservation_id: str, grant_ordinal: int) -> str:
    """Identity of the ``grant_ordinal``-th grant of a preemptive reservation identity.

    A preemptive reservation id is derived from the request id. A request that is
    preempted and requested again (MRO resumes an interrupted order with the same
    bay request) reuses it: each grant is a separate occupancy with the next ordinal.
    """
    return deterministic_id("preemptive-resource-occupancy", reservation_id, grant_ordinal)


@dataclass(frozen=True, slots=True)
class PreemptiveOccupancy:
    """Durable history of one owner-stamped preemptive grant (#909).

    Written in the grant's transaction (a normal grant, or the successor of a
    preemption) with the demand's request time, priority and ``preempt`` flag. It
    is closed exactly once, in the transaction that deletes its reservation:

    - ``end_reason="released"`` at the effective release, with the release
      intent's logical time (a release that restart recovery finishes keeps it);
    - ``end_reason="preempted"`` in the preemption's transaction, at the
      ``preempted_at`` of its ``ResourcePreemptionResult``, naming that result and
      the preempting request.

    It is never deleted. Only owner-stamped grants have one, so unstamped queues,
    and with them the canonical runs of the #702 guard, persist nothing new.
    """

    occupancy_id: str
    grant_ordinal: int
    reservation_id: str
    request_id: str
    resource_name: str
    owner_id: str
    sequence: int
    priority: int
    preempt: bool
    acquired_at: datetime
    requested_at: datetime | None = None
    ended_at: datetime | None = None
    end_reason: str | None = None
    preemption_result_id: str | None = None
    preempted_by_request_id: str | None = None
    preempted_by_owner_id: str | None = None

    def __post_init__(self) -> None:
        for label in ("occupancy_id", "reservation_id", "request_id", "resource_name",
                      "owner_id"):
            value = getattr(self, label)
            if not isinstance(value, str) or not value:
                raise ValueError(f"preemptive occupancy {label} must be a nonempty string")
        if (isinstance(self.grant_ordinal, bool) or not isinstance(self.grant_ordinal, int)
                or self.grant_ordinal < 1 or self.occupancy_id
                != preemptive_occupancy_id_for(self.reservation_id, self.grant_ordinal)):
            raise ValueError("preemptive occupancy identity must follow its grant ordinal")
        _require_consistent_end(self)

    def ended(self, ended_at: datetime, reason: str, *, result=None) -> PreemptiveOccupancy:
        """This occupancy, closed by a release or by the preemption ``result``."""
        if result is None:
            return replace(self, ended_at=ended_at, end_reason=reason)
        return replace(self, ended_at=ended_at, end_reason=reason,
                       preemption_result_id=result.result_id,
                       preempted_by_request_id=result.preempting_request_id,
                       preempted_by_owner_id=result.owner_id)


def _require_consistent_end(occupancy: PreemptiveOccupancy) -> None:
    if occupancy.end_reason is None:
        if occupancy.ended_at is not None or _names_any_preemption(occupancy):
            raise ValueError("an open preemptive occupancy has no end")
        return
    _require_valid_close(occupancy)
    preempted = occupancy.end_reason == PREEMPTED
    named = occupancy.preemption_result_id and occupancy.preempted_by_request_id
    if (bool(named) != preempted) or (not preempted and _names_any_preemption(occupancy)):
        raise ValueError("only a preempted occupancy names its preemption result and request")


def _require_valid_close(occupancy: PreemptiveOccupancy) -> None:
    if occupancy.end_reason not in (RELEASED, PREEMPTED) or occupancy.ended_at is None:
        raise ValueError("a closed preemptive occupancy needs an end time and a known reason")
    if occupancy.ended_at < occupancy.acquired_at:
        raise ValueError("a preemptive occupancy cannot end before its grant")


def _names_any_preemption(occupancy: PreemptiveOccupancy) -> bool:
    """Whether any preemption field is set. The preemptor's owner may be None (an
    unstamped preemptor), but only a preempted occupancy can name one."""
    return any((occupancy.preemption_result_id, occupancy.preempted_by_request_id,
                occupancy.preempted_by_owner_id))


# Defined in ``sose.core.runtime`` before the split and still re-exported from it.
# ``__module__`` stays pinned to that public home so class paths (codec, pickle,
# reprs) are unchanged by the move.
for _moved in (
    PreemptiveResourceDefinition,
    PreemptiveResourceDemand,
    PreemptiveResourceReservation,
    PreemptiveResourceReleaseIntent,
    ResourcePreemptionResult,
    PreemptiveOccupancy,
):
    _moved.__module__ = "sose.core.runtime"
del _moved
