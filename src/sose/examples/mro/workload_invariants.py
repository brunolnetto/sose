"""Per-case and aggregate invariants of an MRO workload run (#743).

Each check reads the authoritative store and returns ``(holds, detail)``; the
detail names the first violation. They complement the domain-neutral workload
invariants of ``sose.workload.invariants`` and are asserted by the MRO workload
tests at every tick and at the end of a run.
"""

from __future__ import annotations

from collections import Counter
from datetime import timedelta

from sose.core.entity_reads import entity_reads_of
from sose.workload.observation import WorkloadObservation, observe_workload
from sose.workload.spec import WorkloadSpec

from .workload import initial_stock
from .workload_flow import (
    BAY,
    CASE_TYPE,
    TECHNICIAN,
    TERMINAL,
    bay_request_id,
    is_aog,
    repair_time,
    technician_request_id,
    work_intervals,
)
from .workload_parts import (
    PART_CONTAINER,
    PART_DEMAND_TYPE,
    issue_request_id,
    part_demand_id,
    part_quantity,
    restock_request_id,
)

# Durations are stored to the microsecond; allow one per interval boundary.
_EPSILON = timedelta(milliseconds=1)


def capacity_respected(persistence) -> tuple[bool, str | None]:
    """Reservations never exceed a resource's capacity."""
    held = Counter(r.resource_name for r in persistence.resource_reservations())
    held.update(r.resource_name for r in persistence.preemptive_resource_reservations())
    capacity = {d.name: d.capacity for d in persistence.resource_definitions()}
    capacity.update({d.name: d.capacity for d in persistence.preemptive_resource_definitions()})
    for name in (TECHNICIAN, BAY):
        if held[name] > capacity[name]:
            return False, f"{held[name]} reservations of {name} exceed capacity {capacity[name]}"
    return True, None


def in_progress_holds_capacity(persistence) -> tuple[bool, str | None]:
    """A work order in progress holds a technician and a bay."""
    persistence = entity_reads_of(persistence)
    technicians = {r.request_id for r in persistence.resource_reservations()}
    bays = {r.request_id for r in persistence.preemptive_resource_reservations()}
    for case in persistence.entities():
        if case.entity_type != CASE_TYPE or case.state != "in_progress":
            continue
        if technician_request_id(case.id) not in technicians or bay_request_id(case.id) not in bays:
            return False, f"work order {case.id} is in progress without its technician and bay"
    return True, None


def tick_checks(persistence) -> dict[str, tuple[bool, str | None]]:
    """Checks that must hold after every tick."""
    return {"capacity_respected": capacity_respected(persistence),
            "in_progress_holds_capacity": in_progress_holds_capacity(persistence)}


def _triggers(case) -> Counter:
    return Counter(e.payload.get("trigger") for e in case.transitions)


def single_terminal(observation: WorkloadObservation) -> tuple[bool, str | None]:
    """Every opened order reaches at most one terminal state, by one path."""
    for case in observation.cases:
        ends = [e for e in case.transitions if e.payload.get("to_state") in TERMINAL]
        stored_terminal = case.entity is not None and case.entity.state in TERMINAL
        if len(ends) > 1 or stored_terminal != (len(ends) == 1):
            return False, f"case {case.index} has {len(ends)} terminal transitions"
        triggers = _triggers(case)
        if triggers["close"] and not (triggers["start"] == triggers["complete"] == 1):
            return False, f"case {case.index} closed without exactly one start and completion"
    return True, None


def work_conservation(observation: WorkloadObservation) -> tuple[bool, str | None]:
    """A completed order was in progress for exactly its repair time, across interruptions."""
    for case in observation.cases:
        if not _triggers(case)["complete"]:
            continue
        worked, since = work_intervals(case.transitions, case.case_id)
        interruptions = _triggers(case)["interrupt"]
        if since is not None or abs(worked - repair_time(case.entity)) > _EPSILON * (1 + interruptions):
            return False, f"case {case.index} worked {worked}, its repair time is {repair_time(case.entity)}"
    return True, None


def _amounts(persistence) -> dict[str, tuple[str, float]]:
    return {r.request_id: (r.operation, r.amount) for r in persistence.container_operation_results()
            if r.container_name == PART_CONTAINER}


def _issue_violation(persistence, case, amounts) -> str | None:
    persistence = entity_reads_of(persistence)
    issued = amounts.get(issue_request_id(case.case_id))
    triggers = _triggers(case)
    if triggers["start"] and issued != ("get", part_quantity(case.entity)):
        return f"case {case.index} started without issuing its {part_quantity(case.entity)} parts"
    if triggers["cancel"] and issued is not None:
        return f"case {case.index} was cancelled after parts were issued"
    demand = persistence.entity(PART_DEMAND_TYPE, part_demand_id(case.case_id))
    if triggers["start"] and (demand is None or demand.state != "consumed"):
        return f"case {case.index} started without consuming its part demand"
    return None


def _restock_violation(persistence, case, amounts) -> str | None:
    persistence = entity_reads_of(persistence)
    restocked = amounts.get(restock_request_id(case.case_id))
    if restocked is None:
        return None
    demand = persistence.entity(PART_DEMAND_TYPE, part_demand_id(case.case_id))
    procured = demand is not None and "procurement_due_at" in demand.attributes
    if not procured or restocked != ("put", demand.attributes["quantity"]):
        return f"case {case.index} received parts it did not procure"
    return None


def _stock_violation(persistence, amounts, initial: float) -> str | None:
    received = sum(a for op, a in amounts.values() if op == "put")
    issued = sum(a for op, a in amounts.values() if op == "get")
    level = next(s.level for s in persistence.container_states() if s.name == PART_CONTAINER)
    if abs(level - (initial + received - issued)) > 1e-9:
        return f"stock {level} != initial {initial} + received {received} - issued {issued}"
    return None


def part_conservation(persistence, observation: WorkloadObservation, initial: float):
    """Parts issued equal the demand of kitted orders; stock = initial + received - issued."""
    amounts = _amounts(persistence)
    for case in observation.cases:
        if case.entity is None:
            continue
        violation = _issue_violation(persistence, case, amounts) or _restock_violation(persistence, case, amounts)
        if violation is not None:
            return False, violation
    violation = _stock_violation(persistence, amounts, initial)
    return violation is None, violation


def released_when_terminal(persistence, observation: WorkloadObservation):
    """A closed or cancelled order holds and requests no technician or bay."""
    requests = {r.request_id for r in persistence.resource_reservations()}
    requests |= {d.request_id for d in persistence.resource_demands()}
    requests |= {r.request_id for r in persistence.preemptive_resource_reservations()}
    requests |= {d.request_id for d in persistence.preemptive_resource_demands()}
    for case in observation.cases:
        if case.entity is not None and case.entity.state in TERMINAL and (
            technician_request_id(case.case_id) in requests or bay_request_id(case.case_id) in requests
        ):
            return False, f"case {case.index} is {case.entity.state} but still holds capacity"
    return True, None


def _aog_displacements(persistence, observation: WorkloadObservation) -> Counter:
    """(displaced request, time) of every bay preemption by an AOG order."""
    aog_bays = {bay_request_id(c.case_id) for c in observation.cases if c.entity and is_aog(c.entity)}
    return Counter(
        (r.displaced_request_id, r.preempted_at) for r in persistence.resource_preemption_results()
        if r.preempting_request_id in aog_bays
    )


def interruptions_are_preemptions(persistence, observation: WorkloadObservation):
    """Every interruption is an AOG order preempting the interrupted order's bay."""
    displaced = _aog_displacements(persistence, observation)
    for case in observation.cases:
        interrupts = [e for e in case.transitions if e.payload.get("trigger") == "interrupt"]
        for event in interrupts:
            if is_aog(case.entity) or not displaced[(bay_request_id(case.case_id), event.occurred_at)]:
                return False, f"case {case.index} was interrupted at {event.occurred_at} without a preemption"
    return True, None


def check_observation(persistence, observation: WorkloadObservation, *, initial_stock: float):
    return {
        **tick_checks(persistence),
        "single_terminal": single_terminal(observation),
        "work_conservation": work_conservation(observation),
        "part_conservation": part_conservation(persistence, observation, initial_stock),
        "released_when_terminal": released_when_terminal(persistence, observation),
        "interruptions_are_preemptions": interruptions_are_preemptions(persistence, observation),
    }


def check_job(job) -> dict[str, tuple[bool, str | None]]:
    """All MRO workload invariants of one workload job at its last completed tick."""
    state = job.state()
    config = job.definition.config_model.model_validate_json(state.config_json)
    observation = observe_workload(
        job.domain_persistence, owner_id=job.job_id, domain=job.definition.name,
        spec=WorkloadSpec.model_validate_json(state.workload_json), support=job.definition.workload,
        start_at=config.start_at, observed_until=state.logical_time,
    )
    return check_observation(job.domain_persistence, observation, initial_stock=initial_stock(config))
