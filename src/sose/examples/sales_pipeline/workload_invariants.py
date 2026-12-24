"""Per-deal and aggregate invariants of a Sales Pipeline workload run (#732).

Each check reads the authoritative store and returns ``(holds, detail)``; the
detail names the first violation. They are the workload counterparts of the
canonical hard invariants (specification section 7) and complement the
domain-neutral invariants of ``sose.workload.invariants``. ``tick_checks`` must
hold after every completed tick; ``check_job`` checks a whole workload job.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime

from sose.core.entity_reads import entity_reads_of
from sose.workload.observation import TRANSITION, WorkloadObservation, observe_workload
from sose.workload.spec import WorkloadSpec

from . import identity
from . import vocabulary as v
from .config import SalesPipelineConfig
from .workload_chart import CASE_TYPE, OPEN_STAGES, TERMINAL_STATES

Result = tuple[bool, str | None]
# The delay that must pass in a state before the deal leaves it.
_DELAYS = {"new": "work", "working": "qualify", "qualification": "propose",
           "proposal": "negotiate"}


def _rep_requests(persistence) -> set[str]:
    requests = {r.request_id for r in persistence.resource_reservations()}
    return requests | {d.request_id for d in persistence.resource_demands()}


def capacity_respected(persistence) -> Result:
    """Reservations of a rep's portfolio never exceed its capacity."""
    held = Counter(r.resource_name for r in persistence.resource_reservations())
    for definition in persistence.resource_definitions():
        if definition.name.startswith(v.REP_RESOURCE_PREFIX) and (
                held[definition.name] > definition.capacity):
            return False, (f"{held[definition.name]} reservations of {definition.name} exceed "
                           f"capacity {definition.capacity}")
    return True, None


def open_deals_hold_their_rep(persistence) -> Result:
    """A deal with an open opportunity holds one unit of its rep's capacity."""
    persistence = entity_reads_of(persistence)
    held = {r.request_id for r in persistence.resource_reservations()}
    for case in persistence.entities():
        if case.entity_type == CASE_TYPE and case.state in OPEN_STAGES and (
                identity.rep_request_id(case.attributes["rep"], case.id) not in held):
            return False, f"deal {case.id} is open in {case.state} without its rep's capacity"
    return True, None


def tick_checks(persistence) -> dict[str, Result]:
    """Checks that must hold after every completed tick."""
    return {"capacity_respected": capacity_respected(persistence),
            "open_deals_hold_their_rep": open_deals_hold_their_rep(persistence)}


def single_terminal(observation: WorkloadObservation) -> Result:
    """Every deal reaches at most one terminal state, and is stored in it."""
    for case in observation.cases:
        ends = [e for e in case.transitions if e.payload.get("to_state") in TERMINAL_STATES]
        stored = case.entity is not None and case.entity.state in TERMINAL_STATES
        if len(ends) > 1 or stored != (len(ends) == 1):
            return False, f"deal {case.index} has {len(ends)} terminal transitions"
    return True, None


def _contract_log(persistence) -> dict[str, dict[str, datetime]]:
    """Contract id -> trigger -> time of that contract transition."""
    log: dict[str, dict[str, datetime]] = defaultdict(dict)
    for event in persistence.events():
        if event.name == TRANSITION and event.entity_type == v.CONTRACT:
            log[event.entity_id][event.payload["trigger"]] = event.occurred_at
    return log


def _outcome_violation(case, contract, log) -> str | None:
    won = case.entity.state == "closed_won"
    signed = contract is not None and contract.state == "signed"
    if won != signed:
        return f"deal {case.index} won={won} but contract signed={signed}"
    if won:
        return _win_violation(case, contract, log)
    if contract is not None and contract.state != "withdrawn":
        return f"deal {case.index} is {case.entity.state} with a {contract.state} contract"
    return None


def _win_violation(case, contract, log) -> str | None:
    win = next(e.occurred_at for e in case.transitions if e.payload["trigger"] == "win")
    if log[contract.id]["sign"] > win or case.entity.attributes["contract_id"] != contract.id:
        return f"deal {case.index} was won before or without its contract"
    return None


def _terms_violation(case, contract) -> str | None:
    deal, terms = case.entity.attributes, contract.attributes
    expected = deal["amount_minor"] * (10_000 - deal["discount_bp"]) // 10_000
    if (terms["opportunity_id"], terms["list_amount_minor"], terms["contract_amount_minor"]) != (
            case.case_id, deal["amount_minor"], expected):
        return f"deal {case.index} has a contract with other terms"
    return None


def outcomes_follow_contracts(persistence, observation: WorkloadObservation) -> Result:
    """Won iff the contract is signed, at or before the win; a lost deal's contract is withdrawn.

    A contract is the deal's amount less its discount, never more than the list amount.
    """
    persistence = entity_reads_of(persistence)
    log = _contract_log(persistence)
    for case in observation.cases:
        if case.entity is None or case.entity.state not in TERMINAL_STATES:
            continue
        contract = persistence.entity(v.CONTRACT, identity.contract_id(case.case_id))
        violation = _outcome_violation(case, contract, log) or (
            None if contract is None else _terms_violation(case, contract))
        if violation is not None:
            return False, violation
    return True, None


def released_when_terminal(persistence, observation: WorkloadObservation) -> Result:
    """A closed or disqualified deal holds and requests no rep capacity."""
    requests = _rep_requests(persistence)
    for case in observation.cases:
        entity = case.entity
        if entity is not None and entity.state in TERMINAL_STATES and "rep" in entity.attributes \
                and identity.rep_request_id(entity.attributes["rep"], case.case_id) in requests:
            return False, f"deal {case.index} is {entity.state} but still holds rep capacity"
    return True, None


def delays_respected(observation: WorkloadObservation, config: SalesPipelineConfig) -> Result:
    """A deal leaves a timed state no earlier than its configured delay after entering it."""
    for case in observation.cases:
        for entered, left in zip(case.transitions, case.transitions[1:], strict=False):
            delay = _DELAYS.get(left.payload["from_state"])
            if delay is not None and left.occurred_at - entered.occurred_at < getattr(
                    config.delays, delay):
                return False, (f"deal {case.index} left {left.payload['from_state']} before "
                               f"its {delay} delay")
    return True, None


def check_observation(persistence, observation: WorkloadObservation,
                      config: SalesPipelineConfig) -> dict[str, Result]:
    return {
        **tick_checks(persistence),
        "single_terminal": single_terminal(observation),
        "outcomes_follow_contracts": outcomes_follow_contracts(persistence, observation),
        "released_when_terminal": released_when_terminal(persistence, observation),
        "delays_respected": delays_respected(observation, config),
    }


def check_job(job) -> dict[str, Result]:
    """Every Sales Pipeline workload invariant of one job at its last completed tick."""
    state = job.state()
    config = job.definition.config_model.model_validate_json(state.config_json)
    observation = observe_workload(
        job.domain_persistence, owner_id=job.job_id, domain=job.definition.name,
        spec=WorkloadSpec.model_validate_json(state.workload_json),
        support=job.definition.workload, start_at=config.start_at,
        observed_until=state.logical_time,
    )
    return check_observation(job.domain_persistence, observation, config)
