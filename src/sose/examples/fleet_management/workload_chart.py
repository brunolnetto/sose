"""The workload case of Fleet: one trip request (#772, ADR-0012).

A request is the demand for one trip. The workload driver creates it in ``pending``
and its arrival command moves it to ``waiting``; the reconciler (``workload.py``)
then dispatches it as a trip of the vehicle it is routed to (``dispatch``) and
settles it once the trip has ended: ``serve`` after a completed trip, ``fail``
after an aborted one, once the breakdown it caused was reported.

Every event is a fact the reconciler observed, so the chart samples none of them:
the stochastic branches of Fleet are the trip's (``trip_progress``,
``trip_interruption``) and the vehicle's (``fault_triage``), drawn on those
aggregates by the #761 runtime. The canonical Fleet charts are unchanged; this
type is registered only for workload jobs.
"""

from __future__ import annotations

from statemachine import State, StateChart

from sose.probability import probabilistic_transitions

CASE_TYPE = "fleet_trip_request"
REQUEST_EVENTS = ("arrive", "dispatch", "serve", "fail")
SETTLED_STATES = frozenset({"served", "failed"})
# The trip state that settles a request, by the request's terminal state.
OUTCOMES = {"served": "completed", "failed": "aborted"}


@probabilistic_transitions({}, excluded_events=set(REQUEST_EVENTS))
class FleetTripRequestChart(StateChart):
    """Lifecycle of one ``fleet_trip_request``; see the module docstring."""

    allow_event_without_transition = False

    pending = State(initial=True)
    waiting = State()
    dispatched = State()
    served = State(final=True)
    failed = State(final=True)

    arrive = pending.to(waiting)
    dispatch = waiting.to(dispatched, cond="names_trip", on="record_trip")
    serve = dispatched.to(served)
    fail = dispatched.to(failed)

    def names_trip(self, tenant_id: object = None, vehicle_id: object = None,
                   trip_id: object = None, **_kwargs: object) -> bool:
        return all(isinstance(value, str) and value for value in (tenant_id, vehicle_id, trip_id))

    def record_trip(self, tenant_id: str, vehicle_id: str, trip_id: str,
                    **_kwargs: object) -> None:
        self.model.attributes.update(tenant_id=tenant_id, vehicle_id=vehicle_id, trip_id=trip_id)
