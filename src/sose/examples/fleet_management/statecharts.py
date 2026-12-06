"""Vehicle (#765), assignment (#764) and trip (#766) lifecycles.

``AssignmentChart`` is deterministic: every assignment event is a recorded fact
(``docs/examples/fleet-management/assignment-history.md``). ``TripChart`` samples
only the two process branches of a trip (``trip-lifecycle.md``). The rest of this
docstring is about the vehicle, a flat, probabilistic ``StateChart``.

The chart is the legal topology of a vehicle's operational status. Its states,
events, guards and invariants are documented in
``docs/examples/fleet-management/vehicle-lifecycle.md``.

Only one decision is sampled: the triage of a reported fault (``FAULT_TRIAGE``).
Every other event is the deterministic consequence of another lifecycle (an
assignment, #764; a trip, #766; an MRO work order, #768) or of a scheduled fact
(an incident, a maintenance due date, a decommissioning date), so it is excluded
from sampling and dispatched explicitly by the reconciler that observes it.

Guards read keyword arguments, never other aggregates: the reconciler passes
``assignment_open`` (the vehicle has an active assignment, #764) and
``trip_in_progress`` (the vehicle has a trip in progress, #766), and the engine
hands the same keywords to the guard check and to the executed event.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from statemachine import State, StateChart

from sose.probability import probabilistic_transitions
from sose.probability.policy import TransitionEvaluation
from sose.workload.decisions import DecisionPoint, require_declared_weights

from . import vocabulary

VEHICLE_STATES = (
    "available", "assigned", "in_operation", "unavailable", "under_maintenance", "retired",
)
INITIAL_STATE = "available"
IN_SERVICE = frozenset({"available", "assigned", "in_operation"})
OUT_OF_SERVICE = frozenset({"unavailable", "under_maintenance"})
FINAL_STATES = frozenset({"retired"})

# Outcomes of other lifecycles or of scheduled facts: never sampled.
DETERMINISTIC_EVENTS = (
    "assign", "release", "depart", "arrive", "report_fault", "schedule_maintenance",
    "maintenance_completed", "decommission",
)
# Fault triage outcomes: the only genuinely stochastic decision of the vehicle.
TRIAGE_EVENTS = ("clear_fault", "request_maintenance", "write_off")

# Assumed, synthetic weights (not empirical frequencies). The write-off weight grows
# with the vehicle's initial odometer, its only stored age proxy in v1.
CLEAR_FAULT_WEIGHT = 0.55
REQUEST_MAINTENANCE_WEIGHT = 0.40
WRITE_OFF_BASE_WEIGHT = 0.02
WRITE_OFF_AGE_WEIGHT = 0.08


def write_off_weight(evaluation: TransitionEvaluation) -> float:
    """``0.02`` for a new vehicle, up to ``0.10`` at the maximum initial odometer."""
    odometer = evaluation.entity.attributes["initial_odometer_km"]
    age = min(odometer, vocabulary.MAX_INITIAL_ODOMETER_KM) / vocabulary.MAX_INITIAL_ODOMETER_KM
    return WRITE_OFF_BASE_WEIGHT + WRITE_OFF_AGE_WEIGHT * age


TRIAGE_WEIGHTS = {
    "clear_fault": CLEAR_FAULT_WEIGHT,
    "request_maintenance": REQUEST_MAINTENANCE_WEIGHT,
    "write_off": write_off_weight,
}

# The decision point a workload reconciler (#772) declares for the triage. The
# candidates are not always enabled: ``write_off`` is guarded by the assignment.
FAULT_TRIAGE = DecisionPoint("fault_triage", frozenset(TRIAGE_EVENTS))


@probabilistic_transitions(TRIAGE_WEIGHTS, strict=True, excluded_events=DETERMINISTIC_EVENTS)
class VehicleChart(StateChart):
    """Operational status of one ``fleet_vehicle``; see the module docstring."""

    # An event the current state or a guard does not allow is an error, not a no-op:
    # a reconciler that dispatches it has observed something the vehicle cannot do.
    allow_event_without_transition = False

    available = State(initial=True)
    assigned = State()
    in_operation = State()
    unavailable = State()
    under_maintenance = State()
    retired = State(final=True)

    # Assignment (#764): only an idle, in-service vehicle starts one.
    assign = available.to(assigned, cond="has_open_assignment")
    release = assigned.to(available, unless="has_open_assignment")
    # Trip (#766): only under an assignment, never out of service (FLEET-X4).
    depart = assigned.to(in_operation, cond="has_trip_in_progress")
    arrive = in_operation.to(assigned, unless="has_trip_in_progress")
    # Out of service: an incident, or maintenance falling due. Not during a trip.
    report_fault = available.to(unavailable) | assigned.to(unavailable)
    schedule_maintenance = available.to(under_maintenance) | assigned.to(under_maintenance)
    # MRO work order (#768) completed: back in service, under the open assignment if any.
    maintenance_completed = (
        under_maintenance.to(assigned, cond="has_open_assignment")
        | under_maintenance.to(available, unless="has_open_assignment")
    )
    decommission = available.to(retired, unless="has_open_assignment")
    # Sampled fault triage.
    clear_fault = (
        unavailable.to(assigned, cond="has_open_assignment")
        | unavailable.to(available, unless="has_open_assignment")
    )
    request_maintenance = unavailable.to(under_maintenance)
    write_off = unavailable.to(retired, unless="has_open_assignment")

    def has_open_assignment(self, assignment_open: bool = False, **_kwargs: object) -> bool:
        return assignment_open

    def has_trip_in_progress(self, trip_in_progress: bool = False, **_kwargs: object) -> bool:
        return trip_in_progress


require_declared_weights(VehicleChart, FAULT_TRIAGE)


# --- Assignment lifecycle (#764) ---------------------------------------------------

ASSIGNMENT_STATES = ("scheduled", "active", "ended", "cancelled")
ASSIGNMENT_INITIAL_STATE = "scheduled"
ASSIGNMENT_FINAL_STATES = frozenset({"ended", "cancelled"})
ASSIGNMENT_EVENTS = ("activate", "end", "cancel")


class AssignmentChart(StateChart):
    """Lifecycle of one ``fleet_assignment`` (``assignment-history.md``, section 2).

    ``end`` is the only transition that writes an attribute: it sets ``valid_to``,
    which is ``null`` until then, once. Its guard is FLEET-T1: the end it is given
    (an ISO-8601 instant, the ``valid_to`` keyword) is after ``valid_from``. Nothing
    leaves ``ended`` or ``cancelled``, so a recorded interval is never rewritten.
    """

    allow_event_without_transition = False

    scheduled = State(initial=True)
    active = State()
    ended = State(final=True)
    cancelled = State(final=True)

    activate = scheduled.to(active)
    end = active.to(ended, cond="ends_after_start", on="record_end")
    cancel = scheduled.to(cancelled)

    def ends_after_start(self, valid_to: str | None = None, **_kwargs: object) -> bool:
        if not isinstance(valid_to, str):
            return False
        start = datetime.fromisoformat(self.model.attributes["valid_from"])
        return datetime.fromisoformat(valid_to) > start

    def record_end(self, valid_to: str, **_kwargs: object) -> None:
        self.model.attributes["valid_to"] = valid_to


# --- Trip lifecycle (#766) ---------------------------------------------------------

TRIP_STATES = ("planned", "in_progress", "interrupted", "completed", "aborted", "cancelled")
TRIP_INITIAL_STATE = "planned"
TRIP_OPEN_STATES = frozenset({"in_progress", "interrupted"})
TRIP_FINAL_STATES = frozenset({"completed", "aborted", "cancelled"})
# Facts other processes establish: the departure and the withdrawal of a plan.
TRIP_DETERMINISTIC_EVENTS = ("start", "cancel")
# The two stochastic branches of a trip in motion, and their assumed weights.
TRIP_PROGRESS = DecisionPoint("trip_progress", frozenset({"complete", "interrupt"}))
TRIP_INTERRUPTION = DecisionPoint("trip_interruption", frozenset({"resume", "abort"}))
TRIP_WEIGHTS = {"complete": 0.9, "interrupt": 0.1, "resume": 0.8, "abort": 0.2}


def _not_before(attributes: dict[str, Any], at: object) -> bool:
    """``at`` is an instant no earlier than the trip's last recorded instant."""
    if not isinstance(at, str):
        return False
    last = attributes["departed_at"]
    for interval in attributes["interruptions"]:
        last = interval[1] or interval[0]
    return last is None or datetime.fromisoformat(at) >= datetime.fromisoformat(last)


@probabilistic_transitions(TRIP_WEIGHTS, strict=True, excluded_events=TRIP_DETERMINISTIC_EVENTS)
class TripChart(StateChart):
    """Lifecycle of one ``fleet_trip`` (``trip-lifecycle.md``, section 2).

    Every transition takes ``at``, the logical instant it happens (an ISO-8601
    string). The guards keep the trip's instants non-decreasing; ``start`` also
    needs ``assignment_active`` (the trip's assignment is in force). The actions
    write ``departed_at`` and ``arrived_at`` once and append to ``interruptions``;
    nothing recorded is rewritten.
    """

    allow_event_without_transition = False

    planned = State(initial=True)
    in_progress = State()
    interrupted = State()
    completed = State(final=True)
    aborted = State(final=True)
    cancelled = State(final=True)

    start = planned.to(in_progress, cond=["assignment_in_force", "in_order"], on="record_departure")
    cancel = planned.to(cancelled)
    complete = in_progress.to(completed, cond="in_order", on="record_arrival")
    interrupt = in_progress.to(interrupted, cond="in_order", on="record_interruption")
    resume = interrupted.to(in_progress, cond="in_order", on="record_resumption")
    abort = interrupted.to(aborted, cond="in_order", on="record_arrival")

    def assignment_in_force(self, assignment_active: bool = False, **_kwargs: object) -> bool:
        return assignment_active

    def in_order(self, at: object = None, **_kwargs: object) -> bool:
        return _not_before(self.model.attributes, at)

    def record_departure(self, at: str, **_kwargs: object) -> None:
        self.model.attributes["departed_at"] = at

    def record_arrival(self, at: str, **_kwargs: object) -> None:
        self.model.attributes["arrived_at"] = at

    def record_interruption(self, at: str, **_kwargs: object) -> None:
        intervals = self.model.attributes["interruptions"]
        self.model.attributes["interruptions"] = [*intervals, [at, None]]

    def record_resumption(self, at: str, **_kwargs: object) -> None:
        *closed, (started, _) = self.model.attributes["interruptions"]
        self.model.attributes["interruptions"] = [*closed, [started, at]]


require_declared_weights(TripChart, TRIP_PROGRESS)
require_declared_weights(TripChart, TRIP_INTERRUPTION)
