"""Dispatch the vehicle lifecycle (#765) through the real ``Engine``.

No transition logic lives here: the ``VehicleChart`` owns legality, the probabilistic
runtime owns the sampled triage, and the ``Engine`` persists every transition as an
``entity.state_transition`` event in one transaction with the new state.

- ``dispatch_event`` runs one deterministic event (``DETERMINISTIC_EVENTS``) through
  ``Engine.dispatch``, at most once per vehicle version and event.
- ``choose_triage`` / ``dispatch_triage`` run the fault triage through
  ``Engine.choose_transition`` / ``Engine.dispatch_probabilistic``. The draw is keyed
  by the engine's seed, the vehicle, its state, ``triage_scope(visit)`` and the tick.

Guard inputs are the two keywords of ``lifecycle_kwargs``. A reconciler of the
assignment (#764) or trip (#766) lifecycle passes what it observed; the same
keywords reach the guard check and the executed event.
"""

from __future__ import annotations

from typing import Any

from sose.domain.entity import Entity
from sose.probability.model import TransitionDecision

from .statecharts import DETERMINISTIC_EVENTS, FAULT_TRIAGE

DECISION_SCOPE = "fleet.vehicle"


class FleetLifecycleError(ValueError):
    """A lifecycle event was dispatched by the wrong path or to the wrong entity."""


def lifecycle_kwargs(*, assignment_open: bool = False, trip_in_progress: bool = False
                     ) -> dict[str, bool]:
    """The guard inputs of the vehicle chart, as event keywords."""
    return {"assignment_open": assignment_open, "trip_in_progress": trip_in_progress}


def triage_scope(visit: int = 0) -> tuple[object, ...]:
    """The decision scope of the ``visit``-th triage of a vehicle (0-based)."""
    if visit < 0:
        raise FleetLifecycleError("triage visit must be >= 0")
    return (DECISION_SCOPE, FAULT_TRIAGE.name, visit)


def dispatch_event(engine: Any, vehicle: Entity, event: str, *, assignment_open: bool = False,
                   trip_in_progress: bool = False, caused_by: Any = None) -> None:
    """Execute one deterministic lifecycle event of ``vehicle`` durably.

    The command id is keyed by the vehicle, the version it was read at and the event,
    so delivering the same observation twice commits it once. A triage event is
    refused: it is a sampled decision (``dispatch_triage``). An event the chart does
    not allow raises ``statemachine.exceptions.TransitionNotAllowed`` and writes
    nothing.
    """
    _require_vehicle(vehicle)
    if event not in DETERMINISTIC_EVENTS:
        raise FleetLifecycleError(f"{event!r} is not a deterministic vehicle event")
    command = engine.context.commands.create(
        event,
        target=vehicle,
        caused_by=caused_by,
        payload=lifecycle_kwargs(assignment_open=assignment_open,
                                 trip_in_progress=trip_in_progress),
        key=(DECISION_SCOPE, vehicle.id, vehicle.version, event),
    )
    engine.dispatch(command, once=True)


def choose_triage(engine: Any, vehicle: Entity, *, assignment_open: bool = False,
                  visit: int = 0) -> TransitionDecision:
    """Sample the triage of an ``unavailable`` vehicle without executing it."""
    _require_vehicle(vehicle)
    return engine.choose_transition(
        vehicle, event_kwargs=lifecycle_kwargs(assignment_open=assignment_open),
        scope=triage_scope(visit),
    )


def dispatch_triage(engine: Any, vehicle: Entity, *, assignment_open: bool = False,
                    visit: int = 0, caused_by: Any = None) -> TransitionDecision:
    """Sample and durably execute the triage of an ``unavailable`` vehicle."""
    _require_vehicle(vehicle)
    return engine.dispatch_probabilistic(
        vehicle, event_kwargs=lifecycle_kwargs(assignment_open=assignment_open),
        scope=triage_scope(visit), caused_by=caused_by,
    )


def _require_vehicle(entity: Entity) -> None:
    if entity.entity_type != "fleet_vehicle":
        raise FleetLifecycleError(f"{entity.entity_type!r} has no vehicle lifecycle")
