"""Owner-stamped grant history of the durable resource queue (#838).

``DurableResourceManager`` keeps current state only: a demand is deleted at its
grant and a reservation at its effective release. These two helpers run inside
those same transactions and keep what the deletions would lose, as one
``ResourceOccupancy`` per grant: the request time and priority at the grant, and
the effective release time at the release.

Only owner-stamped records (organization-attested jobs, #496) get a history. An
unstamped queue writes nothing, so a standalone job's persisted bytes, including
every canonical run the #702 guard digests, are unchanged. Stamping standalone
jobs is a separate, proposed decision (ADR-0019).
"""

from __future__ import annotations

from datetime import datetime
from typing import Protocol, runtime_checkable

from sose.core.capability import supports
from sose.core.runtime import (
    PreemptiveOccupancy,
    ResourceDemand,
    ResourceOccupancy,
    ResourceReservation,
    occupancy_id_for,
)


@runtime_checkable
class OccupancyHistoryWriter(Protocol):
    """Twin of ``sose.persistence.base.OccupancyHistoryUnitOfWork`` (#978, ADR-0022).

    The registry flag is ``occupancy_history``. An owner-stamped grant in a unit of
    work without it is refused, never silently left out of the history that the
    canonical export reads (#705). ``core`` gains no import of ``persistence`` for
    this (ADR-0021); a test keeps the two protocols' signatures equal.
    """

    def get_resource_occupancy(self, occupancy_id: str) -> ResourceOccupancy | None: ...
    def save_resource_occupancy(self, occupancy: ResourceOccupancy) -> None: ...
    def get_preemptive_occupancy(self, occupancy_id: str) -> PreemptiveOccupancy | None: ...
    def save_preemptive_occupancy(self, occupancy: PreemptiveOccupancy) -> None: ...


class OccupancyHistoryUnavailable(TypeError):
    """An owner-stamped grant needs the ``occupancy_history`` capability."""


def records_history(uow, owner_id: str | None) -> bool:
    """Whether a grant of ``owner_id`` gets a history row in ``uow``.

    Unstamped grants never do. A stamped grant in a unit of work without the
    capability raises :class:`OccupancyHistoryUnavailable`.
    """
    if owner_id is None:
        return False
    if not supports(uow, OccupancyHistoryWriter):
        raise OccupancyHistoryUnavailable(
            f"unit of work {type(uow).__name__} lacks the 'occupancy_history' "
            f"persistence capability; owner {owner_id!r} grants need it"
        )
    return True


def _latest(uow, reservation_id: str) -> tuple[ResourceOccupancy | None, int]:
    """The reservation identity's last recorded grant, and the next free ordinal.

    A caller may request a released request id again; its grants then share the
    reservation id and are told apart by ordinal. Probing costs one read per
    earlier grant of that identity.
    """
    latest, ordinal = None, 1
    while True:
        found = uow.get_resource_occupancy(occupancy_id_for(reservation_id, ordinal))
        if found is None:
            return latest, ordinal
        latest, ordinal = found, ordinal + 1


def _occupancy(reservation: ResourceReservation, ordinal: int, **extra) -> ResourceOccupancy:
    return ResourceOccupancy(
        occupancy_id=occupancy_id_for(reservation.reservation_id, ordinal),
        grant_ordinal=ordinal, reservation_id=reservation.reservation_id,
        request_id=reservation.request_id, resource_name=reservation.resource_name,
        owner_id=reservation.owner_id, sequence=reservation.sequence,
        acquired_at=reservation.acquired_at, **extra,
    )


def record_grant(uow, demand: ResourceDemand, reservation: ResourceReservation) -> None:
    """Open the reservation's occupancy in the grant's transaction."""
    if not records_history(uow, reservation.owner_id):
        return
    latest, ordinal = _latest(uow, reservation.reservation_id)
    if latest is not None and latest.released_at is None:
        raise RuntimeError(f"resource occupancy is still open: {latest.occupancy_id}")
    uow.save_resource_occupancy(_occupancy(
        reservation, ordinal, requested_at=demand.requested_at, priority=demand.priority,
    ))


def record_release(uow, reservation: ResourceReservation, released_at: datetime) -> None:
    """Close the occupancy in the transaction that deletes the reservation.

    A reservation granted before the history existed has no open record; its
    occupancy is recorded at the release, without request time or priority.
    """
    if not records_history(uow, reservation.owner_id):
        return
    latest, ordinal = _latest(uow, reservation.reservation_id)
    if latest is None or latest.released_at is not None:
        latest = _occupancy(reservation, ordinal)
    uow.save_resource_occupancy(latest.closed_at(released_at))
