"""What a workload run stored, read back for ground-truth assessment (#699).

Everything here is read from the authoritative store. Case identities, arrival
times and decision commands are recomputed from the configuration, so a missing
or extra record shows up as a difference instead of being silently skipped.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sose.core.entity_reads import entity_reads_of
from sose.core.events import DomainEvent
from sose.domain.entity import Entity
from sose.workload.decisions import decision_command_id
from sose.workload.driver import CURSOR_TYPE, case_id, cursor_id
from sose.workload.spec import WorkloadSpec
from sose.workload.support import WorkloadSupport

TRANSITION = "entity.state_transition"


@dataclass(frozen=True, slots=True)
class CaseRecord:
    index: int
    case_id: str
    entity: Entity | None
    transitions: tuple[DomainEvent, ...]


@dataclass(frozen=True, slots=True)
class WorkloadObservation:
    """One workload job's stored cases, transitions and decisions."""

    owner_id: str
    domain: str
    spec: WorkloadSpec
    support: WorkloadSupport
    start_at: datetime
    observed_until: datetime
    created: int
    cases: tuple[CaseRecord, ...]
    # point -> event -> number of decisions that chose it
    decisions: dict[str, dict[str, int]] = field(default_factory=dict)

    @property
    def window(self) -> timedelta:
        return self.observed_until - self.start_at


def observe_workload(
    persistence,
    *,
    owner_id: str,
    domain: str,
    spec: WorkloadSpec,
    support: WorkloadSupport,
    start_at: datetime,
    observed_until: datetime,
) -> WorkloadObservation:
    persistence = entity_reads_of(persistence)  # entity_reads or a core fallback (#978)
    cursor = persistence.entity(CURSOR_TYPE, cursor_id(owner_id))
    created = 0 if cursor is None else int(cursor.attributes["next_index"])
    ids = [case_id(owner_id, domain, spec, support, index) for index in range(created)]
    wanted = set(ids)
    transitions: dict[str, list[DomainEvent]] = defaultdict(list)
    by_cause: dict[str, DomainEvent] = {}
    for event in persistence.events():
        if event.name == TRANSITION and event.entity_id in wanted:
            transitions[event.entity_id].append(event)
            if event.causation_id is not None:
                by_cause[event.causation_id] = event
    case_type = support.case_entity_type.name
    cases = tuple(
        CaseRecord(index, cid, persistence.entity(case_type, cid), tuple(transitions[cid]))
        for index, cid in enumerate(ids)
    )
    return WorkloadObservation(
        owner_id=owner_id, domain=domain, spec=spec, support=support, start_at=start_at,
        observed_until=observed_until, created=created, cases=cases,
        decisions=_decisions(cases, support, by_cause, owner_id),
    )


def observe_job(job) -> WorkloadObservation:
    """Observe one workload ``SimulationJob`` at its last completed tick."""
    state = job.state()
    if state is None or state.workload_json is None:
        raise ValueError(f"job {job.job_id} is not a workload job")
    config = job.definition.config_model.model_validate_json(state.config_json)
    return observe_workload(
        job.domain_persistence, owner_id=job.job_id, domain=job.definition.name,
        spec=WorkloadSpec.model_validate_json(state.workload_json), support=job.definition.workload,
        start_at=config.start_at, observed_until=state.logical_time,
    )


def _visit_bound(case) -> int:
    version = 0 if case.entity is None else case.entity.version
    return max(version, len(case.transitions)) + 1


def _decisions(cases, support, by_cause, owner_id) -> dict[str, dict[str, int]]:
    counts: dict[str, dict[str, int]] = {}
    for name, point in support.decision_points.items():
        chosen: dict[str, int] = dict.fromkeys(sorted(point.candidates), 0)
        for case in cases:
            # Visits need not be consecutive (a domain may key them by the case's
            # version at the decision), but each is below the case's current version.
            for visit in range(_visit_bound(case)):
                event = by_cause.get(decision_command_id(owner_id, case.case_id, name, visit))
                if event is not None:
                    trigger = event.payload.get("trigger")
                    chosen[trigger] = chosen.get(trigger, 0) + 1
        counts[name] = chosen
    return counts
