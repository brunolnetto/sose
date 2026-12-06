"""Support metrics of an ITSM workload run (#700), from persisted records only.

Inputs are the persisted ``entity.state_transition`` events of the workload
incidents (payload ``trigger``/``from_state``/``to_state``, ``occurred_at``),
the persisted ``itsm_workload.reservation_released`` events, the reservations
still held, and the resource definitions. No wall-clock time is read: every
time is a logical ``occurred_at`` or reservation time, and the window is
``[start_at, observed_until]`` of the job (its configured start and its last
completed tick). Reconciler actions happen at tick boundaries, so triage,
assignment, resolution and releases are quantized by ``tick_step``
(TRD-0007 §3.4); scheduled ``work`` ends are exact.

Timestamps of one incident:

- arrival: ``occurred_at`` of its ``arrive`` transition;
- first response: ``occurred_at`` of its first ``assign`` transition (an agent
  was granted), not triage, which happens at the next tick boundary for every
  incident whether or not an agent is free;
- first resolution: ``occurred_at`` of its first transition into ``resolved``.

Durations are in minutes. The population of every incident metric is the
incidents whose arrival is in the window; an incident without the end
timestamp by the window end is counted as ``censored``, not as a value.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sose.examples.itsm.workload import (
    ESCALATION_MANAGER,
    RESERVATION_RELEASED,
    SUPPORT_AGENT,
    agent_request_id,
    manager_request_id,
)
from sose.workload.observation import WorkloadObservation, observe_job

_MINUTE = timedelta(minutes=1)
ARRIVAL_TRIGGER = "arrive"
FIRST_RESPONSE_TRIGGER = "assign"
RESOLVED_STATE = "resolved"
# Open and not yet assigned: a new incident, or a reopened one queued for its next agent.
WAITING_STATES = frozenset({"opened", "triaged", "waiting"})
RESOURCES = (SUPPORT_AGENT, ESCALATION_MANAGER)


@dataclass(frozen=True, slots=True)
class DurationSummary:
    """Minutes from arrival to an end timestamp, over the incidents that reached it."""

    population: str
    values: tuple[float, ...] = ()
    censored: int = 0
    unit: str = "minutes"

    @property
    def mean(self) -> float | None:
        return sum(self.values) / len(self.values) if self.values else None

    @property
    def maximum(self) -> float | None:
        return max(self.values, default=None)


@dataclass(frozen=True, slots=True)
class Rate:
    """``numerator / denominator``; ``None`` when the population is empty."""

    population: str
    numerator: int = 0
    denominator: int = 0
    pending: int = 0
    unit: str = "share of incidents"

    @property
    def value(self) -> float | None:
        return self.numerator / self.denominator if self.denominator else None


@dataclass(frozen=True, slots=True)
class ResourceUtilization:
    """Held time of one resource from its reservation intervals in the window.

    ``utilization`` is held time over ``capacity`` times the window; the
    capacity is the persisted resource definition's.
    """

    resource: str
    capacity: int
    held_minutes: float
    window_minutes: float
    intervals: int
    open_intervals: int
    unit: str = "share of capacity-time"

    @property
    def utilization(self) -> float | None:
        if self.window_minutes <= 0 or self.capacity <= 0:
            return None
        return self.held_minutes / (self.capacity * self.window_minutes)


@dataclass(frozen=True, slots=True)
class SupportMetrics:
    window_start: datetime
    window_end: datetime
    sla_delay: timedelta
    volume: int
    first_response: DurationSummary
    resolution: DurationSummary
    escalation: Rate
    reopen: Rate
    sla_breach: Rate
    # Change points (time, open not-yet-assigned incidents after every change at that time).
    backlog: tuple[tuple[datetime, int], ...]
    utilization: dict[str, ResourceUtilization] = field(default_factory=dict)

    def backlog_at(self, at: datetime) -> int:
        """Incidents open and not yet assigned at ``at`` (after every change at ``at``)."""
        count = 0
        for time, value in self.backlog:
            if time > at:
                break
            count = value
        return count


@dataclass(frozen=True, slots=True)
class _Incident:
    arrival: datetime
    transitions: tuple

    def first(self, predicate) -> datetime | None:
        return next((e.occurred_at for e in self.transitions if predicate(e.payload)), None)

    def any(self, predicate) -> bool:
        return any(predicate(e.payload) for e in self.transitions)


def _incidents(observation: WorkloadObservation) -> list[_Incident]:
    """Incidents that arrived in the window, with their transitions in time order."""
    end, incidents = observation.observed_until, []
    for case in observation.cases:
        ordered = tuple(sorted((e for e in case.transitions if e.occurred_at <= end),
                               key=lambda e: e.occurred_at))
        arrival = next((e.occurred_at for e in ordered if e.payload.get("trigger") == ARRIVAL_TRIGGER), None)
        if arrival is not None:
            incidents.append(_Incident(arrival, ordered))
    return incidents


def _durations(incidents, population: str, predicate) -> DurationSummary:
    values, censored = [], 0
    for incident in incidents:
        end = incident.first(predicate)
        if end is None:
            censored += 1
        else:
            values.append((end - incident.arrival) / _MINUTE)
    return DurationSummary(population, tuple(values), censored)


def _rate(incidents, population: str, reached, chosen) -> Rate:
    reached_cases = [i for i in incidents if i.any(reached)]
    return Rate(population, sum(1 for i in reached_cases if i.any(chosen)), len(reached_cases))


def _is_first_response(payload) -> bool:
    return payload.get("trigger") == FIRST_RESPONSE_TRIGGER


def _sla_breach(incidents, sla_delay: timedelta, window_end: datetime) -> Rate:
    """First response later than ``arrival + sla_delay`` (a response at the deadline meets it).

    An incident not yet assigned is breached once the deadline is before the
    window end, and ``pending`` while it is not.
    """
    breached = met = pending = 0
    for incident in incidents:
        deadline = incident.arrival + sla_delay
        responded = incident.first(_is_first_response)
        if responded is not None:
            breached, met = (breached + 1, met) if responded > deadline else (breached, met + 1)
        elif window_end > deadline:
            breached += 1
        else:
            pending += 1
    return Rate("incidents whose first-response deadline outcome is known by the window end",
                breached, breached + met, pending)


def _waiting_intervals(incident: _Incident):
    """``(begin, end)`` of every stretch spent waiting; ``end`` is ``None`` if still waiting."""
    since = None
    for event in incident.transitions:
        waiting = event.payload.get("to_state") in WAITING_STATES
        if waiting and since is None:
            since = event.occurred_at
        elif not waiting and since is not None:
            yield since, event.occurred_at
            since = None
    if since is not None:
        yield since, None


def _backlog(incidents, window_start: datetime) -> tuple[tuple[datetime, int], ...]:
    deltas: Counter = Counter()
    for incident in incidents:
        for begin, end in _waiting_intervals(incident):
            deltas[begin] += 1
            if end is not None:
                deltas[end] -= 1
    series, count = [(window_start, 0)], 0
    for time in sorted(deltas):
        count += deltas[time]
        if count != series[-1][1]:
            series.append((time, count))
    return tuple(series)


def _intervals(persistence, observation: WorkloadObservation):
    """``(resource, acquired_at, released_at, open)`` of every reservation of the run's incidents.

    Released reservations come from their persisted release events; a
    reservation still held at the window end is cut at the window end. Request
    ids derive from case ids, which derive from the job, so another job's
    reservations in the same store are not counted.
    """
    requests = {request(case.case_id) for case in observation.cases
                for request in (agent_request_id, manager_request_id)}
    for event in persistence.events():
        if event.name == RESERVATION_RELEASED and event.payload.get("request_id") in requests:
            payload = event.payload
            yield (payload["resource_name"], datetime.fromisoformat(payload["acquired_at"]),
                   datetime.fromisoformat(payload["released_at"]), False)
    for reservation in persistence.resource_reservations():
        if reservation.request_id in requests:
            yield reservation.resource_name, reservation.acquired_at, observation.observed_until, True


def _utilization(persistence, observation: WorkloadObservation) -> dict[str, ResourceUtilization]:
    start, end = observation.start_at, observation.observed_until
    capacities = {d.name: d.capacity for d in persistence.resource_definitions()}
    held = dict.fromkeys(RESOURCES, 0.0)
    counts = {name: [0, 0] for name in RESOURCES}
    for resource, acquired, released, is_open in _intervals(persistence, observation):
        clipped = min(released, end) - max(acquired, start)
        if clipped > timedelta(0):
            held[resource] += clipped / _MINUTE
            counts[resource][0] += 1
            counts[resource][1] += int(is_open)
    window = (end - start) / _MINUTE
    return {name: ResourceUtilization(name, capacities.get(name, 0), held[name], window, *counts[name])
            for name in RESOURCES}


def support_metrics(observation: WorkloadObservation, persistence, *, sla_delay: timedelta) -> SupportMetrics:
    """Every support metric of one observed workload run.

    ``sla_delay`` is the declared first-response deadline; ``job_support_metrics``
    reads it from the job's configuration (``ITSMConfig.sla_delay``).
    """
    incidents = _incidents(observation)
    start, end = observation.start_at, observation.observed_until
    return SupportMetrics(
        window_start=start, window_end=end, sla_delay=sla_delay, volume=len(incidents),
        first_response=_durations(incidents, "incidents arrived in the window, by first assignment",
                                  _is_first_response),
        resolution=_durations(incidents, "incidents arrived in the window, by first resolution",
                              lambda p: p.get("to_state") == RESOLVED_STATE),
        escalation=_rate(incidents, "incidents with at least one outcome decision",
                         lambda p: p.get("from_state") == "worked", lambda p: p.get("trigger") == "escalate"),
        reopen=_rate(incidents, "incidents with at least one closure decision",
                     lambda p: p.get("from_state") == RESOLVED_STATE, lambda p: p.get("trigger") == "reopen"),
        sla_breach=_sla_breach(incidents, sla_delay, end),
        backlog=_backlog(incidents, start),
        utilization=_utilization(persistence, observation),
    )


def job_support_metrics(job) -> SupportMetrics:
    """Support metrics of an ITSM workload job at its last completed tick.

    The SLA deadline is the job configuration's ``sla_delay``.
    """
    observation = observe_job(job)
    config = job.definition.config_model.model_validate_json(job.state().config_json)
    return support_metrics(observation, job.domain_persistence, sla_delay=config.sla_delay)
