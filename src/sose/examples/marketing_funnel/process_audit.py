"""Reviewed process evidence of the Marketing funnel domain (#733).

The domain owns no finite resource: a website serves every session, an email
platform sends every nurture email, and a campaign's budget is money paced over
time, not a capacity any transition waits for (``specification.md`` section 1
explains why no resource is invented). The PC3 resource and contention evidence
is therefore absent and the derived maturity is PC2, however much durable and
observability evidence the domain also carries.
"""

from __future__ import annotations

from sose.examples.process_manifest import (
    PROCESS_MATURITY_REQUIREMENTS,
    ProcessEvidence,
    ProcessManifest,
    ProcessMaturity,
)

_SRC = "src/sose/examples/marketing_funnel/"
_INTEGRATION = "tests/integration/sose/examples/marketing_funnel/"
SPECIFICATION = "docs/examples/marketing-funnel/specification.md"


def process_manifest() -> ProcessManifest:
    evidence: set[ProcessEvidence] = set()
    for level in (ProcessMaturity.PC0_REGISTERED, ProcessMaturity.PC1_BEHAVIORAL,
                  ProcessMaturity.PC2_PROCESS, ProcessMaturity.PC4_DURABLE,
                  ProcessMaturity.PC5_OBSERVABLE):
        evidence.update(PROCESS_MATURITY_REQUIREMENTS[level])
    evidence.update({ProcessEvidence.SAD_PATHS, ProcessEvidence.TIME_SEMANTICS})

    journey, nurture = _SRC + "journey.py", _SRC + "nurture.py"
    happy = _INTEGRATION + "test_marketing_funnel_happy_path.py"
    sad = _INTEGRATION + "test_marketing_funnel_sad_paths.py"
    charts = _INTEGRATION + "test_marketing_funnel_statecharts.py"
    restart = "tests/e2e/sose/examples/marketing_funnel/test_marketing_funnel_restart_equivalence.py"
    workload = "tests/integration/sose/workload/test_marketing_funnel_workload.py"
    metrics_test = "tests/unit/sose/examples/marketing_funnel/test_marketing_funnel_metrics.py"
    metrics = (_SRC + "metrics.py", _SRC + "metric_catalog.py")
    sources = {
        ProcessEvidence.ENTITIES: (_SRC + "entities.py", charts),
        ProcessEvidence.STATECHARTS: (_SRC + "statecharts.py", charts),
        ProcessEvidence.COMMAND_EVENT_PATH: (journey, happy),
        ProcessEvidence.HAPPY_PATH: (happy,),
        ProcessEvidence.E2E_TERMINAL_OUTCOME: (happy,),
        ProcessEvidence.SAD_PATHS: (sad,),
        ProcessEvidence.TIME_SEMANTICS: (journey, nurture, happy, SPECIFICATION),
        ProcessEvidence.DURABLE_STATE: (journey, restart, workload),
        ProcessEvidence.RESTART_EQUIVALENCE: (restart, workload),
        ProcessEvidence.REPLAY_IDEMPOTENCE: (journey, nurture, workload),
        ProcessEvidence.RECURRING_RECONCILIATION: (_SRC + "progress.py", _SRC + "simulation.py", happy),
        ProcessEvidence.FAULT_RECOVERY: (restart, workload),
        ProcessEvidence.KPIS: (*metrics, metrics_test, SPECIFICATION),
        ProcessEvidence.ERD: (SPECIFICATION,),
        ProcessEvidence.STATECHART_DOCUMENTATION: (SPECIFICATION,),
        ProcessEvidence.PROCESS_DIAGRAM: (SPECIFICATION,),
        ProcessEvidence.PROJECTION_CONTRACT: (*metrics, metrics_test, SPECIFICATION),
        ProcessEvidence.CONFIGURATION_DOCUMENTATION: (_SRC + "config.py", SPECIFICATION),
    }
    return ProcessManifest(
        domain="marketing_funnel",
        evidence=frozenset(evidence),
        trigger="visitor_arrived",
        terminal_outcomes=frozenset({"sql", "rejected", "recycled", "signup", "clicked",
                                     "unsubscribed", "bounced", "ended"}),
        sad_paths=frozenset({"email_bounced", "email_unsubscribed", "lead_recycled",
                             "sales_rejected", "campaign_stopped_early", "crash_recovery"}),
        kpis=frozenset({"website_sessions", "website_conversion_rate", "leads_generated",
                        "mql_volume", "sql_volume", "mql_to_sql_rate", "email_open_rate",
                        "email_click_rate", "unsubscribe_rate", "cost_per_lead",
                        "cost_per_mql", "cost_per_sql"}),
        specification_path=SPECIFICATION,
        evidence_sources=sources,
        assessment_complete=True,
    )
