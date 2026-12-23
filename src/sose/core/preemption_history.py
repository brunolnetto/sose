"""Owner-stamped grant history of the durable preemptive queue (#909).

``DurablePreemptiveResourceManager`` keeps current state only: a demand is deleted
at its grant, and a reservation is deleted either at its effective release or when
a higher-priority request preempts it. These helpers run inside those same
transactions and keep what the deletions would lose, as one ``PreemptiveOccupancy``
per grant: the request time, priority and ``preempt`` flag at the grant, and how and
when the grant ended.

- A preemption closes the displaced grant at the result's ``preempted_at`` and
  opens the successor's grant, in one transaction.
- A request that is requested again after being preempted (MRO resumes an
  interrupted order with the same bay request) is a new grant of the same
  reservation identity with the next ordinal. Its ``acquired_at`` is the resume
  time; nothing is inferred.

Only owner-stamped records get a history. An unstamped queue writes nothing, so
the canonical runs of the #702 guard are unchanged.
"""

from __future__ import annotations

from datetime import datetime

from sose.core.runtime import (
    PreemptiveOccupancy,
    PreemptiveResourceDemand,
    PreemptiveResourceReservation,
    ResourcePreemptionResult,
)
from sose.core.resource_history import records_history
from sose.core.runtime_preemption import PREEMPTED, RELEASED, preemptive_occupancy_id_for


def _latest(uow, reservation_id: str) -> tuple[PreemptiveOccupancy | None, int]:
    """The reservation identity's last recorded grant, and the next free ordinal."""
    latest, ordinal = None, 1
    while True:
        found = uow.get_preemptive_occupancy(preemptive_occupancy_id_for(reservation_id, ordinal))
        if found is None:
            return latest, ordinal
        latest, ordinal = found, ordinal + 1


def _occupancy(reservation: PreemptiveResourceReservation, ordinal: int, *,
               demand: PreemptiveResourceDemand) -> PreemptiveOccupancy:
    return PreemptiveOccupancy(
        occupancy_id=preemptive_occupancy_id_for(reservation.reservation_id, ordinal),
        grant_ordinal=ordinal, reservation_id=reservation.reservation_id,
        request_id=reservation.request_id, resource_name=reservation.resource_name,
        owner_id=reservation.owner_id, sequence=reservation.sequence,
        priority=reservation.priority, preempt=demand.preempt,
        requested_at=demand.requested_at, acquired_at=reservation.acquired_at,
    )


def record_grant(uow, demand: PreemptiveResourceDemand,
                 reservation: PreemptiveResourceReservation) -> None:
    """Open the reservation's occupancy in the grant's transaction."""
    if not records_history(uow, reservation.owner_id):
        return
    latest, ordinal = _latest(uow, reservation.reservation_id)
    if latest is not None and latest.end_reason is None:
        raise RuntimeError(f"preemptive occupancy is still open: {latest.occupancy_id}")
    uow.save_preemptive_occupancy(_occupancy(reservation, ordinal, demand=demand))


def _open_for(uow, reservation: PreemptiveResourceReservation) -> PreemptiveOccupancy:
    """The open grant of the stamped ``reservation``.

    The preemptive owner and its history arrived together (#909): every stamped
    grant opened a record in its grant's transaction. A stamped reservation whose
    history is missing or already ended therefore means the history and the queue
    disagree, and the end is refused rather than recorded with guessed values.
    """
    latest, _ordinal = _latest(uow, reservation.reservation_id)
    if latest is None or latest.end_reason is not None:
        raise RuntimeError(
            f"preemptive grant history disagrees with the queue: {reservation.reservation_id}"
        )
    return latest


def record_preemption(uow, displaced: PreemptiveResourceReservation,
                      result: ResourcePreemptionResult) -> None:
    """Close the displaced grant in the preemption's transaction."""
    if not records_history(uow, displaced.owner_id):
        return
    uow.save_preemptive_occupancy(
        _open_for(uow, displaced).ended(result.preempted_at, PREEMPTED, result=result),
    )


def record_release(uow, reservation: PreemptiveResourceReservation,
                   released_at: datetime) -> None:
    """Close the grant in the transaction that deletes the released reservation."""
    if not records_history(uow, reservation.owner_id):
        return
    uow.save_preemptive_occupancy(_open_for(uow, reservation).ended(released_at, RELEASED))
