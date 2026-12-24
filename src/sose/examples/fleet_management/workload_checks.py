"""Invariants of a Fleet workload run (#772), read from the authoritative store.

Each check returns ``(holds, detail)``; the detail names the first violation. They
complement the domain-neutral invariants of ``sose.workload.invariants`` (index
continuity, arrival replay, transition precedence of the request chart, horizon):

- ``history``: ``check_history`` (#769) holds for every tenant of the population:
  assignment, trip, maintenance, transaction and causal rules.
- ``requests_follow_routing``: a request that left ``waiting`` names its tenant, its
  routed vehicle and the trip of its index (``workload.route``), and that trip exists.
- ``outcomes_follow_trips``: a served request's trip completed, a failed request's
  trip was aborted and its breakdown reaction is recorded, a dispatched request's
  trip has not settled a request yet.
- ``every_trip_has_its_request``: every trip of the store is the trip of exactly one
  request that left ``waiting``: the workload records no trip without demand.
- ``vehicle_order``: a request is dispatched no earlier than the previous request
  routed to the same vehicle is settled, so the trips of a vehicle follow its queue.

``check_job`` evaluates every check on one workload ``SimulationJob``.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sose.core.entity_reads import entity_reads_of
from sose.workload.observation import WorkloadObservation, observe_job

from . import identity
from .causality import BREAKDOWN, REACTION_EVENT
from .domain_config import FleetDomainConfig
from .history_checks import check_history
from .trip import TRIP_TYPE
from .workload import route, staffed_vehicles
from .workload_chart import OUTCOMES, SETTLED_STATES

Result = tuple[bool, str | None]
_LEFT_WAITING = frozenset({"dispatched", *SETTLED_STATES})


def _tenants(persistence: Any) -> list[str]:
    persistence = entity_reads_of(persistence)
    return sorted(entity.id for entity in persistence.entities()
                  if entity.entity_type == "fleet_tenant")


def history(persistence: Any) -> Result:
    for tenant in _tenants(persistence):
        violations = check_history(persistence, tenant)
        if violations:
            first = violations[0]
            return False, f"{first.rule} {first.subject}: {first.detail}"
    return True, None


def _dispatched(observation: WorkloadObservation):
    for case in observation.cases:
        if case.entity is not None and case.entity.state in _LEFT_WAITING:
            yield case


def requests_follow_routing(persistence: Any, observation: WorkloadObservation,
                            config: FleetDomainConfig) -> Result:
    persistence = entity_reads_of(persistence)
    slots = staffed_vehicles(config)
    for case in _dispatched(observation):
        slot, ordinal = route(slots, case.index)
        expected = (slot.tenant, slot.vehicle_id, identity.trip_id(slot.vehicle_id, ordinal))
        names = tuple(case.entity.attributes.get(key)
                      for key in ("tenant_id", "vehicle_id", "trip_id"))
        if names != expected:
            return False, f"request {case.index} names {names}, routed to {expected}"
        if persistence.entity(TRIP_TYPE, expected[2]) is None:
            return False, f"request {case.index} names trip {expected[2]}, which is not recorded"
    return True, None


def _breakdown_recorded(persistence: Any, trip_id: str) -> bool:
    return any(event.name == REACTION_EVENT and event.payload["reaction"] == BREAKDOWN
               and event.correlation_id == trip_id for event in persistence.events())


def _outcome_violation(persistence: Any, case: Any) -> str | None:
    persistence = entity_reads_of(persistence)
    trip = persistence.entity(TRIP_TYPE, case.entity.attributes["trip_id"])
    state = case.entity.state
    if trip is None:
        return f"request {case.index} is {state} but its trip is not recorded"
    if state in OUTCOMES and trip.state != OUTCOMES[state]:
        return f"request {case.index} is {state} but its trip is {trip.state}"
    if state == "dispatched" and trip.state in {"cancelled", "planned"}:
        return f"request {case.index} is dispatched but its trip is {trip.state}"
    if state == "failed" and not _breakdown_recorded(persistence, trip.id):
        return f"request {case.index} failed without the breakdown of its trip"
    return None


def outcomes_follow_trips(persistence: Any, observation: WorkloadObservation) -> Result:
    for case in _dispatched(observation):
        violation = _outcome_violation(persistence, case)
        if violation is not None:
            return False, violation
    return True, None


def every_trip_has_its_request(persistence: Any, observation: WorkloadObservation) -> Result:
    persistence = entity_reads_of(persistence)
    named = [case.entity.attributes["trip_id"] for case in _dispatched(observation)]
    if len(set(named)) != len(named):
        return False, "two requests name the same trip"
    stray = sorted({entity.id for entity in persistence.entities()
                    if entity.entity_type == TRIP_TYPE} - set(named))
    if stray:
        return False, f"trip {stray[0]} has no request"
    return True, None


def _at(case: Any, trigger: str):
    return next((event.occurred_at for event in case.transitions
                 if event.payload.get("trigger") == trigger), None)


def vehicle_order(observation: WorkloadObservation, config: FleetDomainConfig) -> Result:
    width = len(staffed_vehicles(config))
    for case in _dispatched(observation):
        if case.index < width:
            continue
        previous = observation.cases[case.index - width]
        settled = _at(previous, "serve") or _at(previous, "fail")
        if settled is None or settled > _at(case, "dispatch"):
            return False, f"request {case.index} was dispatched before request {previous.index} settled"
    return True, None


Check = Callable[[Any, WorkloadObservation, FleetDomainConfig], Result]
CHECKS: dict[str, Check] = {
    "history": lambda persistence, observation, config: history(persistence),
    "requests_follow_routing": requests_follow_routing,
    "outcomes_follow_trips": lambda persistence, observation, config: outcomes_follow_trips(
        persistence, observation),
    "every_trip_has_its_request": lambda persistence, observation, config: (
        every_trip_has_its_request(persistence, observation)),
    "vehicle_order": lambda persistence, observation, config: vehicle_order(observation, config),
}


def check_observation(persistence: Any, observation: WorkloadObservation,
                      config: FleetDomainConfig) -> dict[str, Result]:
    return {name: check(persistence, observation, config) for name, check in CHECKS.items()}


def check_job(job: Any) -> dict[str, Result]:
    """Every Fleet workload invariant of one job at its last completed tick."""
    config = job.definition.config_model.model_validate_json(job.state().config_json)
    return check_observation(job.domain_persistence, observe_job(job), config)
