"""Hard invariants of the Software delivery domain (#735), read from the store.

Each check returns ``(holds, detail)``; the detail names the first violation.
They hold after every completed tick, in canonical and in workload mode
(specification section 8); ``check_all`` runs them together.
"""

from __future__ import annotations

from collections import Counter

from sose.core.entity_reads import entity_reads_of

from .identity import (
    CHANGE,
    CI_RUNNER,
    DEPLOY_LOCK,
    DEPLOYMENT,
    INCIDENT,
    PIPELINE_RUN,
    RESPONDER,
    request_id,
    run_id,
)

Result = tuple[bool, str | None]
# Entity type -> (states that must hold the resource, resource).
HOLDERS = {PIPELINE_RUN: ({"running"}, CI_RUNNER),
           DEPLOYMENT: ({"rolling_out", "baking"}, DEPLOY_LOCK),
           INCIDENT: ({"mitigating"}, RESPONDER)}
_SHIPPED = frozenset({"merged", "deployed", "reverted", "withdrawn"})


def capacity_respected(persistence) -> Result:
    """No resource has more reservations than its capacity."""
    held = Counter(r.resource_name for r in persistence.resource_reservations())
    for definition in persistence.resource_definitions():
        if held[definition.name] > definition.capacity:
            return False, f"{held[definition.name]} reservations of {definition.name} exceed {definition.capacity}"
    return True, None


def work_holds_its_resource(persistence) -> Result:
    """Running CI, an active deployment and a mitigated incident each hold their resource,
    and nothing else holds one."""
    persistence = entity_reads_of(persistence)
    held = {r.request_id for r in persistence.resource_reservations()}
    holding = set()
    for entity in persistence.entities():
        states, resource = HOLDERS.get(entity.entity_type, ((), None))
        if entity.state in states:
            holding.add(request_id(resource, entity.id))
            if request_id(resource, entity.id) not in held:
                return False, f"{entity.entity_type} {entity.id} is {entity.state} without {resource}"
    extra = sorted(held - holding)
    return (not extra), (f"reservation held by finished work: {extra[0]}" if extra else None)


def shipped_changes_passed_ci(persistence) -> Result:
    """A merged change has a passed CI run for its last build."""
    persistence = entity_reads_of(persistence)
    for change in persistence.entities():
        if change.entity_type == CHANGE and change.state in _SHIPPED:
            last = persistence.entity(PIPELINE_RUN, run_id(change.id, int(change.attributes["builds"]) - 1))
            if last is None or last.state != "passed":
                return False, f"change {change.id} is {change.state} without a passed build"
    return True, None


def incidents_follow_failures(persistence) -> Result:
    """Every incident was opened by a failed deployment, after it failed."""
    persistence = entity_reads_of(persistence)
    for incident in persistence.entities():
        if incident.entity_type != INCIDENT:
            continue
        cause = persistence.entity(DEPLOYMENT, incident.attributes["deployment_id"])
        if cause is None or cause.state != "failed" or incident.created_at < cause.updated_at:
            return False, f"incident {incident.id} has no earlier failed deployment"
    return True, None


CHECKS = {
    "capacity_respected": capacity_respected,
    "work_holds_its_resource": work_holds_its_resource,
    "shipped_changes_passed_ci": shipped_changes_passed_ci,
    "incidents_follow_failures": incidents_follow_failures,
}


def check_all(persistence) -> dict[str, Result]:
    return {name: check(persistence) for name, check in CHECKS.items()}
