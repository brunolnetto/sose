from __future__ import annotations

from sose.examples.process_manifest import (
    PROCESS_MATURITY_REQUIREMENTS,
    ProcessEvidence,
    ProcessManifest,
    ProcessMaturity,
)

_SRC = "src/sose/examples/workforce_recruiting/"
_UNIT = "tests/unit/sose/examples/workforce_recruiting/"
_INTEGRATION = "tests/integration/sose/examples/workforce_recruiting/"


def process_manifest() -> ProcessManifest:
    """Return the reviewed process-canonical evidence for workforce recruiting (#734)."""

    evidence: set[ProcessEvidence] = set()
    for level in (
        ProcessMaturity.PC0_REGISTERED,
        ProcessMaturity.PC1_BEHAVIORAL,
        ProcessMaturity.PC2_PROCESS,
        ProcessMaturity.PC3_OPERATIONAL,
        ProcessMaturity.PC4_DURABLE,
        ProcessMaturity.PC5_OBSERVABLE,
    ):
        evidence.update(PROCESS_MATURITY_REQUIREMENTS[level])

    entities = _SRC + "entities.py"
    statecharts = _SRC + "statecharts.py"
    recruiting = _SRC + "recruiting.py"
    employment = _SRC + "employment.py"
    definition = _SRC + "definition.py"
    config = _SRC + "config.py"
    metrics = _SRC + "metrics.py"
    observability = _SRC + "observability.py"
    specification = "docs/examples/workforce-recruiting/specification.md"
    chart_tests = _UNIT + "test_workforce_statecharts.py"
    metric_tests = _UNIT + "test_workforce_metrics.py"
    happy_path = _INTEGRATION + "test_workforce_happy_path.py"
    sad_paths = _INTEGRATION + "test_workforce_sad_paths.py"
    durable = _INTEGRATION + "test_workforce_durable_backends.py"
    recovery = _UNIT + "test_workforce_recovery.py"
    restart = "tests/e2e/sose/examples/workforce_recruiting/test_workforce_restart_equivalence.py"

    evidence_sources: dict[ProcessEvidence, tuple[str, ...]] = {
        ProcessEvidence.ENTITIES: (entities, happy_path),
        ProcessEvidence.STATECHARTS: (statecharts, chart_tests, specification),
        ProcessEvidence.COMMAND_EVENT_PATH: (recruiting, employment, happy_path),
        ProcessEvidence.HAPPY_PATH: (happy_path,),
        ProcessEvidence.E2E_TERMINAL_OUTCOME: (happy_path,),
        ProcessEvidence.SAD_PATHS: (sad_paths,),
        ProcessEvidence.FINITE_RESOURCES: (recruiting, sad_paths, specification),
        ProcessEvidence.CAPACITY_CONTENTION: (happy_path, sad_paths, specification),
        ProcessEvidence.TIME_SEMANTICS: (recruiting, employment, happy_path, restart),
        ProcessEvidence.DURABLE_STATE: (durable, restart),
        ProcessEvidence.RESTART_EQUIVALENCE: (durable, restart),
        ProcessEvidence.REPLAY_IDEMPOTENCE: (durable,),
        ProcessEvidence.RECURRING_RECONCILIATION: (definition, happy_path, durable),
        ProcessEvidence.FAULT_RECOVERY: (durable, recovery, restart),
        ProcessEvidence.KPIS: (metrics, observability, metric_tests, specification),
        ProcessEvidence.ERD: (specification,),
        ProcessEvidence.STATECHART_DOCUMENTATION: (statecharts, chart_tests, specification),
        ProcessEvidence.PROCESS_DIAGRAM: (specification,),
        ProcessEvidence.PROJECTION_CONTRACT: (observability, metrics, metric_tests,
                                              specification),
        ProcessEvidence.CONFIGURATION_DOCUMENTATION: (config, definition, specification),
    }

    return ProcessManifest(
        domain="workforce_recruiting",
        evidence=frozenset(evidence),
        trigger="application_arrival",
        terminal_outcomes=frozenset({"filled", "cancelled", "exited"}),
        resources=frozenset({"recruiter", "interviewer"}),
        sad_paths=frozenset({
            "screening_rejection", "withdrawal", "interview_no_show", "offer_declined",
            "offer_expired", "candidate_pool_exhausted", "dismissal",
            "recruiter_contention", "interviewer_contention",
        }),
        kpis=frozenset({
            "hr.headcount", "hr.headcount_growth_rate", "hr.retention_rate",
            "hr.voluntary_turnover_rate", "hr.involuntary_turnover_rate",
            "hr.absenteeism_rate", "hr.offer_acceptance_rate", "hr.time_to_fill",
            "hr.time_to_hire",
        }),
        specification_path=specification,
        evidence_sources=evidence_sources,
        assessment_complete=True,
    )
