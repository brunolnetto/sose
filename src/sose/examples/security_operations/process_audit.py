"""Reviewed process-canonical evidence of the Security Operations domain (#736).

Every claim names the repository files that support it. The domain has no
boundary contract with another domain yet, so it stops at PC5. Workload mode
(ADR-0012) is not a process-maturity claim; its evidence is
``tests/integration/sose/workload/test_security_operations_workload.py``.
"""

from __future__ import annotations

from sose.examples.process_manifest import (
    PROCESS_MATURITY_REQUIREMENTS,
    ProcessEvidence,
    ProcessManifest,
    ProcessMaturity,
)

from .vocabulary import ANALYST_RESOURCE, DOMAIN_NAME

_SRC = "src/sose/examples/security_operations/"
_UNIT = "tests/unit/sose/examples/security_operations/"
_INTEGRATION = "tests/integration/sose/examples/security_operations/"
SPECIFICATION = "docs/examples/security-operations/specification.md"


def process_manifest() -> ProcessManifest:
    """Return the reviewed process-canonical evidence for Security Operations."""

    evidence: set[ProcessEvidence] = set()
    for level in ProcessMaturity:
        if level <= ProcessMaturity.PC5_OBSERVABLE:
            evidence.update(PROCESS_MATURITY_REQUIREMENTS[level])

    definition, config = _SRC + "definition.py", _SRC + "config.py"
    entities, statecharts = _SRC + "entities.py", _SRC + "statecharts.py"
    lifecycle, response = _SRC + "lifecycle.py", _SRC + "response.py"
    reconcile, history = _SRC + "reconcile.py", _SRC + "history.py"
    metrics, catalog = _SRC + "metrics.py", _SRC + "metric_catalog.py"
    entity_test = _UNIT + "test_secops_entities.py"
    chart_test = _UNIT + "test_secops_statecharts.py"
    metric_test = _UNIT + "test_secops_metrics.py"
    spec_test = _UNIT + "test_secops_specification.py"
    job = _INTEGRATION + "test_secops_job.py"
    dispatch = _INTEGRATION + "test_secops_lifecycle_dispatch.py"

    evidence_sources: dict[ProcessEvidence, tuple[str, ...]] = {
        ProcessEvidence.ENTITIES: (entities, entity_test),
        ProcessEvidence.STATECHARTS: (statecharts, chart_test, SPECIFICATION),
        ProcessEvidence.COMMAND_EVENT_PATH: (lifecycle, dispatch),
        ProcessEvidence.HAPPY_PATH: (reconcile, response, job),
        ProcessEvidence.E2E_TERMINAL_OUTCOME: (job,),
        ProcessEvidence.SAD_PATHS: (reconcile, response, dispatch, job),
        ProcessEvidence.FINITE_RESOURCES: (lifecycle, response, job, SPECIFICATION),
        ProcessEvidence.CAPACITY_CONTENTION: (job, SPECIFICATION),
        ProcessEvidence.TIME_SEMANTICS: (response, reconcile, config, history, job),
        ProcessEvidence.DURABLE_STATE: (lifecycle, job, dispatch),
        ProcessEvidence.RESTART_EQUIVALENCE: (job,),
        ProcessEvidence.REPLAY_IDEMPOTENCE: (lifecycle, job, dispatch),
        ProcessEvidence.RECURRING_RECONCILIATION: (definition, reconcile, job),
        ProcessEvidence.FAULT_RECOVERY: (response, job),
        ProcessEvidence.KPIS: (catalog, metrics, metric_test, SPECIFICATION),
        ProcessEvidence.ERD: (SPECIFICATION, spec_test),
        ProcessEvidence.STATECHART_DOCUMENTATION: (statecharts, SPECIFICATION, spec_test),
        ProcessEvidence.PROCESS_DIAGRAM: (SPECIFICATION, spec_test),
        ProcessEvidence.PROJECTION_CONTRACT: (history, metrics, metric_test),
        ProcessEvidence.CONFIGURATION_DOCUMENTATION: (config, definition, SPECIFICATION),
    }
    return ProcessManifest(
        domain=DOMAIN_NAME,
        evidence=frozenset(evidence),
        trigger="threat_onset",
        terminal_outcomes=frozenset({"closed", "dismissed", "remediated", "risk_accepted",
                                     "passed", "failed"}),
        resources=frozenset({ANALYST_RESOURCE}),
        sad_paths=frozenset({
            "benign_alert_dismissed", "true_threat_dismissed_then_found_by_hunt",
            "threat_undetected", "analyst_capacity_contention", "vulnerability_sla_missed",
            "vulnerability_risk_accepted", "vulnerability_left_open", "control_test_failed",
            "guard_refused_transition", "interrupted_containment_recovered",
        }),
        kpis=frozenset({
            "security.critical_vulnerability_count", "security.mean_time_to_contain",
            "security.mean_time_to_detect", "security.mean_time_to_remediate",
            "security.security_control_compliance", "security.security_incident_count",
            "security.vulnerability_remediation_sla_rate",
        }),
        specification_path=SPECIFICATION,
        evidence_sources=evidence_sources,
        assessment_complete=True,
    )
