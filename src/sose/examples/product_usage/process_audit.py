"""Reviewed process evidence of the Product usage domain (#731).

The domain has no finite resource: a self-serve product serves every session
(``specification.md`` section 1 explains why none is invented), so the PC3
resource and contention evidence is absent and the derived maturity is PC2,
however much durable and observability evidence the domain also carries.
"""

from __future__ import annotations

from sose.examples.process_manifest import (
    PROCESS_MATURITY_REQUIREMENTS,
    ProcessEvidence,
    ProcessManifest,
    ProcessMaturity,
)

_SRC = "src/sose/examples/product_usage/"
_INTEGRATION = "tests/integration/sose/examples/product_usage/"
SPECIFICATION = "docs/examples/product-usage/specification.md"


def process_manifest() -> ProcessManifest:
    evidence: set[ProcessEvidence] = set()
    for level in (ProcessMaturity.PC0_REGISTERED, ProcessMaturity.PC1_BEHAVIORAL,
                  ProcessMaturity.PC2_PROCESS, ProcessMaturity.PC5_OBSERVABLE):
        evidence.update(PROCESS_MATURITY_REQUIREMENTS[level])
    evidence.update(PROCESS_MATURITY_REQUIREMENTS[ProcessMaturity.PC4_DURABLE])
    evidence.update({ProcessEvidence.SAD_PATHS, ProcessEvidence.TIME_SEMANTICS})

    journey, progress = _SRC + "journey.py", _SRC + "progress.py"
    happy = _INTEGRATION + "test_product_usage_happy_path.py"
    sad = _INTEGRATION + "test_product_usage_sad_paths.py"
    charts = _INTEGRATION + "test_product_usage_statecharts.py"
    restart = "tests/e2e/sose/examples/product_usage/test_product_usage_restart_equivalence.py"
    workload = "tests/integration/sose/workload/test_product_usage_workload.py"
    metrics_test = "tests/unit/sose/examples/product_usage/test_product_usage_metrics.py"
    metrics = (_SRC + "metrics.py", _SRC + "metric_catalog.py")
    sources = {
        ProcessEvidence.ENTITIES: (_SRC + "entities.py", charts),
        ProcessEvidence.STATECHARTS: (_SRC + "statecharts.py", charts),
        ProcessEvidence.COMMAND_EVENT_PATH: (journey, happy),
        ProcessEvidence.HAPPY_PATH: (happy,),
        ProcessEvidence.E2E_TERMINAL_OUTCOME: (happy,),
        ProcessEvidence.SAD_PATHS: (sad,),
        ProcessEvidence.TIME_SEMANTICS: (journey, progress, happy, SPECIFICATION),
        ProcessEvidence.DURABLE_STATE: (journey, restart, workload),
        ProcessEvidence.RESTART_EQUIVALENCE: (restart, workload),
        ProcessEvidence.REPLAY_IDEMPOTENCE: (journey, sad, workload),
        ProcessEvidence.RECURRING_RECONCILIATION: (_SRC + "definition.py", _SRC + "simulation.py", happy),
        ProcessEvidence.FAULT_RECOVERY: (restart, workload),
        ProcessEvidence.KPIS: (*metrics, metrics_test, SPECIFICATION),
        ProcessEvidence.ERD: (SPECIFICATION,),
        ProcessEvidence.STATECHART_DOCUMENTATION: (SPECIFICATION,),
        ProcessEvidence.PROCESS_DIAGRAM: (SPECIFICATION,),
        ProcessEvidence.PROJECTION_CONTRACT: (*metrics, metrics_test, SPECIFICATION),
        ProcessEvidence.CONFIGURATION_DOCUMENTATION: (_SRC + "config.py", SPECIFICATION),
    }
    return ProcessManifest(
        domain="product_usage",
        evidence=frozenset(evidence),
        trigger="user_signed_up",
        terminal_outcomes=frozenset({"converted", "upgraded", "expired", "activated", "missed",
                                     "completed", "lapsed", "closed"}),
        sad_paths=frozenset({"account_closed_mid_session", "account_closed_before_session",
                             "trial_expired_unpaid", "activation_missed", "onboarding_lapsed",
                             "feature_retired", "crash_recovery"}),
        kpis=frozenset({"activation_rate", "time_to_activation", "onboarding_completion_rate",
                        "trial_to_paid_rate", "free_to_paid_rate", "retention_d1", "retention_d7",
                        "retention_d30", "dau", "wau", "mau", "avg_session_duration"}),
        specification_path=SPECIFICATION,
        evidence_sources=sources,
        assessment_complete=True,
    )
