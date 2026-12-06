"""Reviewed process-canonical evidence of the Audit, CAPA and complaints domain (#738).

Every claim names the repository files that support it. The domain has no
boundary contract with another domain yet, so it stops at PC5. Workload mode
(ADR-0012) is not a process-maturity claim; its evidence is
``tests/integration/sose/workload/test_audit_capa_complaints_workload.py``.
"""

from __future__ import annotations

from sose.examples.process_manifest import (
    PROCESS_MATURITY_REQUIREMENTS,
    ProcessEvidence,
    ProcessManifest,
    ProcessMaturity,
)

from .vocabulary import DOMAIN_NAME, ENGINEER_RESOURCE

_SRC = "src/sose/examples/audit_capa_complaints/"
_UNIT = "tests/unit/sose/examples/audit_capa_complaints/"
_INTEGRATION = "tests/integration/sose/examples/audit_capa_complaints/"
SPECIFICATION = "docs/examples/audit-capa-complaints/specification.md"


def process_manifest() -> ProcessManifest:
    """Return the reviewed process-canonical evidence for Audit, CAPA and complaints."""

    evidence: set[ProcessEvidence] = set()
    for level in ProcessMaturity:
        if level <= ProcessMaturity.PC5_OBSERVABLE:
            evidence.update(PROCESS_MATURITY_REQUIREMENTS[level])

    definition, config = _SRC + "definition.py", _SRC + "config.py"
    entities, statecharts = _SRC + "entities.py", _SRC + "statecharts.py"
    lifecycle, reconcile = _SRC + "lifecycle.py", _SRC + "reconcile.py"
    audits, capa, complaints = _SRC + "audits.py", _SRC + "capa.py", _SRC + "complaints.py"
    history, metrics, catalog = _SRC + "history.py", _SRC + "metrics.py", _SRC + "metric_catalog.py"
    entity_test = _UNIT + "test_acc_entities.py"
    chart_test = _UNIT + "test_acc_statecharts.py"
    metric_test = _UNIT + "test_acc_metrics.py"
    spec_test = _UNIT + "test_acc_specification.py"
    job = _INTEGRATION + "test_acc_job.py"
    dispatch = _INTEGRATION + "test_acc_lifecycle_dispatch.py"

    evidence_sources: dict[ProcessEvidence, tuple[str, ...]] = {
        ProcessEvidence.ENTITIES: (entities, entity_test),
        ProcessEvidence.STATECHARTS: (statecharts, chart_test, SPECIFICATION),
        ProcessEvidence.COMMAND_EVENT_PATH: (lifecycle, dispatch),
        ProcessEvidence.HAPPY_PATH: (reconcile, audits, capa, complaints, job),
        ProcessEvidence.E2E_TERMINAL_OUTCOME: (job,),
        ProcessEvidence.SAD_PATHS: (audits, capa, complaints, dispatch, job),
        ProcessEvidence.FINITE_RESOURCES: (lifecycle, complaints, job, SPECIFICATION),
        ProcessEvidence.CAPACITY_CONTENTION: (job, SPECIFICATION),
        ProcessEvidence.TIME_SEMANTICS: (capa, complaints, config, history, job),
        ProcessEvidence.DURABLE_STATE: (lifecycle, job, dispatch),
        ProcessEvidence.RESTART_EQUIVALENCE: (job,),
        ProcessEvidence.REPLAY_IDEMPOTENCE: (lifecycle, job, dispatch),
        ProcessEvidence.RECURRING_RECONCILIATION: (definition, reconcile, job),
        ProcessEvidence.FAULT_RECOVERY: (audits, job),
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
        trigger="audit_scheduled_or_complaint_received",
        terminal_outcomes=frozenset({"closed", "cancelled", "observation", "withdrawn",
                                     "merged"}),
        resources=frozenset({ENGINEER_RESOURCE}),
        sad_paths=frozenset({
            "audit_cancelled", "finding_disputed_and_withdrawn", "capa_cancelled",
            "capa_effectiveness_check_failed", "capa_closed_late", "complaint_duplicate_merged",
            "complaint_rejected", "engineer_capacity_contention", "guard_refused_transition",
            "interrupted_withdrawal_recovered",
        }),
        kpis=frozenset({"quality.audit_nonconformity_rate",
                        "quality.corrective_action_on_time_rate"}),
        specification_path=SPECIFICATION,
        evidence_sources=evidence_sources,
        assessment_complete=True,
    )
