"""The CAPA lifecycle, shared by both run modes (#738).

A CAPA opens ``investigating`` (root-cause analysis). ``delays.plan`` later its
plan is approved; ``delays.implement`` later the implementation evidence is
submitted; ``delays.verify`` later its effectiveness is checked. A passed check
closes it; a failed one reopens implementation, and the cycle repeats. A CAPA is
cancelled by the withdrawal of the finding it answers (``audits.py``).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable

from sose.domain.entity import Entity

from . import lifecycle
from .flow import Flow


def _investigating(flow: Flow, capa: Entity) -> bool:
    if not flow.due(capa.updated_at, flow.config.delays.plan):
        return False
    lifecycle.dispatch(flow.engine, capa, "approve_plan",
                       root_cause=f"root-cause:{capa.attributes['source_id']}",
                       action_plan=f"plan:{capa.id}")
    return True


def _implementing(flow: Flow, capa: Entity) -> bool:
    if not flow.due(capa.updated_at, flow.config.delays.implement):
        return False
    lifecycle.dispatch(flow.engine, capa, "submit",
                       evidence=f"evidence:{capa.id}:{capa.attributes['rounds']}")
    return True


def _verifying(flow: Flow, capa: Entity) -> bool:
    if not flow.due(capa.updated_at, flow.config.delays.verify):
        return False
    check = f"{capa.id}:{capa.attributes['rounds']}"
    if flow.responder.effective(capa):
        lifecycle.dispatch(flow.engine, capa, "confirm_effective", verification=f"verification:{check}")
    else:
        lifecycle.dispatch(flow.engine, capa, "reopen", gap=f"gap:{check}")
    return True


def _settled(flow: Flow, capa: Entity) -> bool:
    return False


Step = Callable[[Flow, Entity], bool]
STEPS: dict[str, Step] = {
    "investigating": _investigating, "implementing": _implementing, "verifying": _verifying,
    "closed": _settled, "cancelled": _settled,
}


def advance_capa(flow: Flow, capa: Entity) -> Entity:
    """Take every step of one CAPA due at ``now``; return it as stored."""
    while STEPS[capa.state](flow, capa):
        capa = flow.reread(capa)
    return capa


def advance_capas(flow: Flow, capas: Iterable[Entity | None]) -> None:
    for capa in capas:
        if capa is not None:
            advance_capa(flow, capa)
