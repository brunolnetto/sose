"""Manufacturing conservation checks of one workload run (#742).

Domain-level complements of the generic workload invariants (#699). Every check
reads the authoritative store only: the cases and their transitions, the durable
container results and the active resource reservations. Each returns
``(holds, detail)``; the detail names the first violation.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from sose.workload.observation import WorkloadObservation, observe_workload
from sose.workload.spec import WorkloadSpec

from .workload_chart import (
    FINISHED_GOODS,
    MACHINE_CAPACITY,
    OPERATOR_CAPACITY,
    RAW_MATERIAL,
    RAW_MATERIAL_STOCK,
    TERMINAL_STATES,
    WIP_STATES,
)
from .workload_flow import (
    issue_request_id,
    machine_request_id,
    operator_request_id,
    output_request_id,
    quantity,
)

CAPACITY = {"machine": MACHINE_CAPACITY, "operator": OPERATOR_CAPACITY}


@dataclass(frozen=True, slots=True)
class ConservationResult:
    name: str
    passed: bool
    detail: str | None = None


@dataclass(frozen=True, slots=True)
class _Ledger:
    """Durable material movements and resource holdings of one run."""

    issued: dict[str, float]
    shipped: dict[str, float]
    levels: dict[str, float]
    held: frozenset[str]
    reserved: dict[str, int]

    @classmethod
    def read(cls, persistence) -> _Ledger:
        results = {r.request_id: r for r in persistence.container_operation_results()}
        reservations = persistence.resource_reservations()
        reserved: dict[str, int] = {}
        for reservation in reservations:
            reserved[reservation.resource_name] = reserved.get(reservation.resource_name, 0) + 1
        return cls(
            issued={k: r.amount for k, r in results.items() if r.container_name == RAW_MATERIAL},
            shipped={k: r.amount for k, r in results.items() if r.container_name == FINISHED_GOODS},
            levels={s.name: s.level for s in persistence.container_states()},
            held=frozenset(
                [r.request_id for r in reservations]
                + [d.request_id for d in persistence.resource_demands()]
            ),
            reserved=reserved,
        )


def _triggers(case) -> list[str]:
    return [event.payload.get("trigger") for event in case.transitions]


def _terminal_outcome(observation, ledger) -> tuple[bool, str | None]:
    """Every order ends in at most one terminal outcome, and nothing follows it."""
    for case in observation.cases:
        states = [event.payload.get("to_state") for event in case.transitions]
        terminal = [i for i, state in enumerate(states) if state in TERMINAL_STATES]
        if len(terminal) > 1 or (terminal and terminal[0] != len(states) - 1):
            return False, f"case {case.index} has terminal outcomes at {terminal} of {len(states)}"
    return True, None


def _case_material(case, ledger) -> str | None:
    issued = ledger.issued.get(issue_request_id(case.case_id))
    shipped = ledger.shipped.get(output_request_id(case.case_id))
    setups = _triggers(case).count("begin_setup")
    expected = quantity(case.entity)
    if setups > 1 or (setups == 1) != (issued is not None):
        return f"case {case.index}: {setups} setups but issue {issued!r}"
    if issued is not None and not math.isclose(issued, expected):
        return f"case {case.index}: issued {issued} of {expected}"
    if (case.entity.state == "completed") != (shipped is not None):
        return f"case {case.index} in {case.entity.state!r} shipped {shipped!r}"
    if shipped is not None and not math.isclose(shipped, expected):
        return f"case {case.index}: shipped {shipped} of {expected}"
    return None


def _material_per_case(observation, ledger) -> tuple[bool, str | None]:
    """Material is issued once per order that set up and shipped once per completed order."""
    for case in observation.cases:
        detail = _case_material(case, ledger)
        if detail is not None:
            return False, detail
    return True, None


def _material_aggregate(observation, ledger) -> tuple[bool, str | None]:
    """Stock drawn = issued = shipped + WIP, and shipped = finished goods = completed quantity."""
    entities = [case.entity for case in observation.cases]
    by_state = {
        group: sum(quantity(e) for e in entities if e.state in states)
        for group, states in (("completed", {"completed"}), ("wip", WIP_STATES))
    }
    issued = sum(ledger.issued.values())
    balances = {
        "raw stock drawn": (RAW_MATERIAL_STOCK - ledger.levels[RAW_MATERIAL], issued),
        "finished goods": (ledger.levels[FINISHED_GOODS], sum(ledger.shipped.values())),
        "shipped = completed": (sum(ledger.shipped.values()), by_state["completed"]),
        "issued = completed + wip": (issued, by_state["completed"] + by_state["wip"]),
    }
    for name, (left, right) in balances.items():
        if not math.isclose(left, right, abs_tol=1e-6):
            return False, f"{name}: {left} != {right}"
    return True, None


def _resources(observation, ledger) -> tuple[bool, str | None]:
    """Capacity is never exceeded; terminal and material-waiting orders hold or await nothing."""
    for name, count in sorted(ledger.reserved.items()):
        if count > CAPACITY.get(name, 0):
            return False, f"{count} reservations of {name!r} exceed its capacity"
    for case in observation.cases:
        if case.entity.state not in TERMINAL_STATES | {"pending", "planned", "waiting_material"}:
            continue
        requests = {machine_request_id(case.case_id), operator_request_id(case.case_id)}
        if requests & ledger.held:
            return False, f"case {case.index} in {case.entity.state!r} still holds or awaits a resource"
    return True, None


CHECKS = (
    ("terminal_outcome", _terminal_outcome),
    ("material_per_case", _material_per_case),
    ("material_aggregate", _material_aggregate),
    ("resource_release", _resources),
)


def assess_observation(observation: WorkloadObservation, persistence) -> tuple[ConservationResult, ...]:
    ledger = _Ledger.read(persistence)
    results = []
    for name, check in CHECKS:
        passed, detail = check(observation, ledger)
        results.append(ConservationResult(name, passed, detail))
    return tuple(results)


def assess_conservation(job) -> tuple[ConservationResult, ...]:
    """Check one Manufacturing workload ``SimulationJob`` at its last completed tick."""
    state = job.state()
    if state is None or state.workload_json is None:
        raise ValueError(f"job {job.job_id} is not a workload job")
    config = job.definition.config_model.model_validate_json(state.config_json)
    observation = observe_workload(
        job.domain_persistence, owner_id=job.job_id, domain=job.definition.name,
        spec=WorkloadSpec.model_validate_json(state.workload_json), support=job.definition.workload,
        start_at=config.start_at, observed_until=state.logical_time,
    )
    return assess_observation(observation, job.domain_persistence)
