"""Reviewed process-canonical evidence of the Sales Pipeline domain (#732).

Every claim names the repository files that support it. The domain has no
boundary contract with another domain yet, so it stops at PC5. Workload mode
(ADR-0012) is not a process-maturity claim; its evidence is
``tests/integration/sose/workload/test_sales_pipeline_workload.py``.
"""

from __future__ import annotations

from sose.examples.process_manifest import (
    PROCESS_MATURITY_REQUIREMENTS,
    ProcessEvidence,
    ProcessManifest,
    ProcessMaturity,
)

from .vocabulary import DOMAIN_NAME

_SRC = "src/sose/examples/sales_pipeline/"
_UNIT = "tests/unit/sose/examples/sales_pipeline/"
_INTEGRATION = "tests/integration/sose/examples/sales_pipeline/"


def process_manifest() -> ProcessManifest:
    """Return the reviewed process-canonical evidence for the Sales Pipeline."""

    evidence: set[ProcessEvidence] = set()
    for level in ProcessMaturity:
        if level <= ProcessMaturity.PC5_OBSERVABLE:
            evidence.update(PROCESS_MATURITY_REQUIREMENTS[level])

    definition, config = _SRC + "definition.py", _SRC + "config.py"
    entities, statecharts = _SRC + "entities.py", _SRC + "statecharts.py"
    lifecycle, reconcile = _SRC + "lifecycle.py", _SRC + "reconcile.py"
    history, metrics = _SRC + "history.py", _SRC + "metrics.py"
    catalog = _SRC + "metric_catalog.py"
    specification = "docs/examples/sales-pipeline/specification.md"
    entity_test = _UNIT + "test_sales_entities.py"
    chart_test = _UNIT + "test_sales_statecharts.py"
    metric_test = _UNIT + "test_sales_metrics.py"
    history_test = _UNIT + "test_sales_history.py"
    spec_test = _UNIT + "test_sales_specification.py"
    job = _INTEGRATION + "test_sales_pipeline_job.py"
    dispatch = _INTEGRATION + "test_sales_pipeline_lifecycle_dispatch.py"

    evidence_sources: dict[ProcessEvidence, tuple[str, ...]] = {
        ProcessEvidence.ENTITIES: (entities, entity_test),
        ProcessEvidence.STATECHARTS: (statecharts, chart_test, specification),
        ProcessEvidence.COMMAND_EVENT_PATH: (lifecycle, dispatch),
        ProcessEvidence.HAPPY_PATH: (reconcile, job),
        ProcessEvidence.E2E_TERMINAL_OUTCOME: (job,),
        ProcessEvidence.SAD_PATHS: (reconcile, lifecycle, dispatch, job),
        ProcessEvidence.FINITE_RESOURCES: (reconcile, lifecycle, job, specification),
        ProcessEvidence.CAPACITY_CONTENTION: (job, specification),
        ProcessEvidence.TIME_SEMANTICS: (reconcile, config, history, job, history_test),
        ProcessEvidence.DURABLE_STATE: (lifecycle, job, dispatch),
        ProcessEvidence.RESTART_EQUIVALENCE: (job,),
        ProcessEvidence.REPLAY_IDEMPOTENCE: (lifecycle, job, dispatch),
        ProcessEvidence.RECURRING_RECONCILIATION: (definition, reconcile, job),
        ProcessEvidence.FAULT_RECOVERY: (lifecycle, dispatch),
        ProcessEvidence.KPIS: (catalog, metrics, metric_test, specification),
        ProcessEvidence.ERD: (specification, spec_test),
        ProcessEvidence.STATECHART_DOCUMENTATION: (statecharts, specification, spec_test),
        ProcessEvidence.PROCESS_DIAGRAM: (specification, spec_test),
        ProcessEvidence.PROJECTION_CONTRACT: (history, metrics, history_test, metric_test),
        ProcessEvidence.CONFIGURATION_DOCUMENTATION: (config, definition, specification),
    }
    return ProcessManifest(
        domain=DOMAIN_NAME,
        evidence=frozenset(evidence),
        trigger="lead_arrived",
        terminal_outcomes=frozenset({"closed_won", "closed_lost", "disqualified"}),
        resources=frozenset({"sales_rep"}),
        sad_paths=frozenset({
            "lead_disqualified", "lost_at_qualification", "lost_at_proposal",
            "lost_in_negotiation_contract_withdrawn", "rep_capacity_contention",
            "expansion_waits_for_customer", "win_without_signed_contract_refused",
            "stage_regression", "interrupted_win_recovered",
        }),
        kpis=frozenset({
            "sales.average_days_to_close_won", "sales.average_deal_size", "sales.bookings",
            "sales.discount_rate", "sales.lead_to_opportunity_rate", "sales.lost_rate",
            "sales.opportunities_created", "sales.opportunity_to_customer_rate",
            "sales.pipeline_value", "sales.sales_cycle_length", "sales.sales_velocity",
            "sales.win_rate",
        }),
        specification_path=specification,
        evidence_sources=evidence_sources,
        assessment_complete=True,
    )
