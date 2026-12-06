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

from sose.core.runtime import (
    ResourceDemand,
    ResourceOccupancy,
    ResourceReservation,
    occupancy_id_for,
)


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
    if reservation.owner_id is None:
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
    if reservation.owner_id is None:
        return
    latest, ordinal = _latest(uow, reservation.reservation_id)
    if latest is None or latest.released_at is not None:
        latest = _occupancy(reservation, ordinal)
    uow.save_resource_occupancy(latest.closed_at(released_at))
