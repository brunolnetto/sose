"""Reviewed process evidence of the Software delivery domain (#735).

Every claim names the repository files that support it. The domain owns three
finite resources (``ci_runner``, ``production_deploy_lock``,
``on_call_responder``) that real work waits for, so it carries the PC3
resource and contention evidence. It has no boundary contract with another
domain yet, so it stops at PC5. Workload mode (ADR-0012) is not a
process-maturity claim; its evidence is
``tests/integration/sose/workload/test_software_delivery_workload.py``.
"""

from __future__ import annotations

from sose.examples.process_manifest import (
    PROCESS_MATURITY_REQUIREMENTS,
    ProcessEvidence,
    ProcessManifest,
    ProcessMaturity,
)

from .identity import CI_RUNNER, DEPLOY_LOCK, DOMAIN, RESPONDER

_SRC = "src/sose/examples/software_delivery/"
_INTEGRATION = "tests/integration/sose/examples/software_delivery/"
_UNIT = "tests/unit/sose/examples/software_delivery/"
SPECIFICATION = "docs/examples/software-delivery/specification.md"


def process_manifest() -> ProcessManifest:
    evidence: set[ProcessEvidence] = set()
    for level in ProcessMaturity:
        if level <= ProcessMaturity.PC5_OBSERVABLE:
            evidence.update(PROCESS_MATURITY_REQUIREMENTS[level])

    delivery, deployment = _SRC + "delivery.py", _SRC + "deployment.py"
    incidents, progress = _SRC + "incidents.py", _SRC + "progress.py"
    happy = _INTEGRATION + "test_software_delivery_happy_path.py"
    sad = _INTEGRATION + "test_software_delivery_sad_paths.py"
    resources = _INTEGRATION + "test_software_delivery_resources.py"
    charts = _UNIT + "test_software_delivery_statecharts.py"
    restart = "tests/e2e/sose/examples/software_delivery/test_software_delivery_restart_equivalence.py"
    workload = "tests/integration/sose/workload/test_software_delivery_workload.py"
    metrics_test = _UNIT + "test_software_delivery_metrics.py"
    metrics = (_SRC + "metrics.py", _SRC + "metric_catalog.py")
    sources = {
        ProcessEvidence.ENTITIES: (_SRC + "entities.py", charts),
        ProcessEvidence.STATECHARTS: (_SRC + "statecharts.py", charts, SPECIFICATION),
        ProcessEvidence.COMMAND_EVENT_PATH: (_SRC + "foundation.py", delivery, happy),
        ProcessEvidence.HAPPY_PATH: (_SRC + "simulation.py", happy),
        ProcessEvidence.E2E_TERMINAL_OUTCOME: (happy, sad),
        ProcessEvidence.SAD_PATHS: (deployment, incidents, sad),
        ProcessEvidence.FINITE_RESOURCES: (_SRC + "foundation.py", resources, SPECIFICATION),
        ProcessEvidence.CAPACITY_CONTENTION: (resources, happy, SPECIFICATION),
        ProcessEvidence.TIME_SEMANTICS: (delivery, deployment, happy, SPECIFICATION),
        ProcessEvidence.DURABLE_STATE: (_SRC + "foundation.py", restart, workload),
        ProcessEvidence.RESTART_EQUIVALENCE: (restart, workload),
        ProcessEvidence.REPLAY_IDEMPOTENCE: (_SRC + "foundation.py", restart, workload),
        ProcessEvidence.RECURRING_RECONCILIATION: (progress, _SRC + "simulation.py", happy),
        ProcessEvidence.FAULT_RECOVERY: (incidents, sad, restart, workload),
        ProcessEvidence.KPIS: (*metrics, metrics_test, SPECIFICATION),
        ProcessEvidence.ERD: (SPECIFICATION,),
        ProcessEvidence.STATECHART_DOCUMENTATION: (SPECIFICATION,),
        ProcessEvidence.PROCESS_DIAGRAM: (SPECIFICATION,),
        ProcessEvidence.PROJECTION_CONTRACT: (*metrics, metrics_test, SPECIFICATION),
        ProcessEvidence.CONFIGURATION_DOCUMENTATION: (_SRC + "config.py", SPECIFICATION),
    }
    return ProcessManifest(
        domain=DOMAIN,
        evidence=frozenset(evidence),
        trigger="change_submitted",
        terminal_outcomes=frozenset({"stable", "patched", "rolled_back", "withdrawn", "abandoned"}),
        resources=frozenset({CI_RUNNER, DEPLOY_LOCK, RESPONDER}),
        sad_paths=frozenset({
            "changes_requested", "change_abandoned", "build_failed", "rollout_aborted_and_retried",
            "release_withdrawn", "deployment_failed_rolled_back", "deployment_failed_hotfixed",
            "hotfix_build_failed_fell_back", "hotfix_withdrawn_fell_back",
            "hotfix_deployment_failed_fell_back", "crash_recovery",
        }),
        kpis=frozenset({
            "engineering.change_fail_rate", "engineering.change_lead_time",
            "engineering.change_volume", "engineering.deployment_frequency",
            "engineering.deployment_rework_rate", "engineering.failed_deployment_recovery_time",
            "engineering.release_success_rate", "engineering.service_availability",
        }),
        specification_path=SPECIFICATION,
        evidence_sources=sources,
        assessment_complete=True,
    )
