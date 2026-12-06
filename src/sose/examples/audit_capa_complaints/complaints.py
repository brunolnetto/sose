"""The complaint lifecycle, shared by both run modes (#738).

- ``delays.screen`` after its receipt a complaint is screened: a duplicate is
  merged into the complaint it repeats; any other asks for a quality engineer and
  is ``assign``-ed once one is free (it waits while every engineer is busy);
- ``delays.investigate`` after the assignment the verdict is recorded: rejected
  (``dismiss``), or upheld (``substantiate``), in which case a CAPA is opened
  first when the action is ``raise_capa``; the engineer is released;
- an unsubstantiated complaint, or an upheld one only corrected, is closed
  ``delays.respond`` after its verdict; an upheld complaint with a CAPA is closed
  once that CAPA is closed or cancelled.

The canonical ``acc_complaint`` and the workload ``acc_workload_complaint`` share
these steps: their charts agree on every state and event used here.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from sose.domain.entity import Entity

from . import identity, lifecycle
from . import vocabulary as v
from .flow import Flow

CAPA_RESOLUTIONS = {"closed": "capa_closed", "cancelled": "capa_cancelled"}


def received_at(complaint: Entity) -> datetime:
    """A canonical complaint is received when recorded; a workload case at its arrival."""
    arrived = complaint.attributes.get("arrived_at")
    return complaint.created_at if arrived is None else datetime.fromisoformat(arrived)


def _received(flow: Flow, complaint: Entity) -> bool:
    if not flow.due(received_at(complaint), flow.config.delays.screen):
        return False
    duplicate = flow.responder.duplicate_of(complaint)
    if duplicate is not None:
        lifecycle.dispatch(flow.engine, complaint, "merge", duplicate_of=duplicate)
        return True
    if lifecycle.request_engineer(flow.engine, flow.backend, complaint.id) is None:
        return False
    lifecycle.dispatch(flow.engine, complaint, "assign",
                       engineer_request=identity.engineer_request_id(complaint.id),
                       engineer_reserved=True)
    return True


def _investigating(flow: Flow, complaint: Entity) -> bool:
    # A recorded workload verdict is a self-loop that moves ``updated_at``; it is only
    # taken once the investigation is due, so a retried tick goes on from it.
    decided = "verdict" in complaint.attributes
    if not decided and not flow.due(complaint.updated_at, flow.config.delays.investigate):
        return False
    verdict, reason = flow.responder.verdict(complaint)
    if verdict == "reject":
        lifecycle.dispatch(flow.engine, flow.reread(complaint), "dismiss", reason=reason)
        return True
    capa_id = None
    if flow.responder.action(flow.reread(complaint)) == "raise_capa":
        capa_id = lifecycle.open_capa(flow.engine, complaint, source_type="complaint",
                                      basis="complaint", allowance=flow.config.allowance).id
    lifecycle.dispatch(flow.engine, flow.reread(complaint), "substantiate",
                       root_cause=f"root-cause:{complaint.id}", capa_id=capa_id)
    return True


def _unsubstantiated(flow: Flow, complaint: Entity) -> bool:
    lifecycle.release_engineer(flow.engine, flow.backend, complaint.id)
    if not flow.due(complaint.updated_at, flow.config.delays.respond):
        return False
    lifecycle.dispatch(flow.engine, complaint, "close", resolution="response_sent")
    return True


def _substantiated(flow: Flow, complaint: Entity) -> bool:
    lifecycle.release_engineer(flow.engine, flow.backend, complaint.id)
    capa_id = complaint.attributes["capa_id"]
    if capa_id is None:
        if not flow.due(complaint.updated_at, flow.config.delays.respond):
            return False
        resolution = "corrected"
    else:
        resolution = CAPA_RESOLUTIONS.get(flow.store.entity(v.CAPA, capa_id).state)
        if resolution is None:
            return False
    lifecycle.dispatch(flow.engine, complaint, "close", resolution=resolution)
    return True


def _settled(flow: Flow, complaint: Entity) -> bool:
    return False


Step = Callable[[Flow, Entity], bool]
STEPS: dict[str, Step] = {
    "pending": _settled, "received": _received, "merged": _settled,
    "investigating": _investigating, "substantiated": _substantiated,
    "unsubstantiated": _unsubstantiated, "closed": _settled,
}


def advance_complaint(flow: Flow, complaint: Entity) -> None:
    """Take every step of one complaint due at ``now``."""
    while STEPS[complaint.state](flow, complaint):
        complaint = flow.reread(complaint)


def advance_complaints(flow: Flow, complaints: list[Entity]) -> None:
    """Advance complaints past screening first, then those received (oldest first).

    A verdict in the first pass frees an engineer that the longest-waiting
    complaint then takes in the same tick.
    """
    waiting = [complaint for complaint in complaints if complaint.state == "received"]
    for complaint in complaints:
        if complaint.state != "received":
            advance_complaint(flow, complaint)
    for complaint in waiting:
        advance_complaint(flow, complaint)
