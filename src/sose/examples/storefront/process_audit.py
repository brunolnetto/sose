"""Reviewed process evidence of the Storefront domain (#737).

The domain owns one finite resource: the sellable allocation of each SKU,
reserved at checkout (``stock.py``). It binds: a checkout that cannot reserve a
line is refused, and a released reservation frees its units for a later
checkout (tested). With durable, restart and observability evidence, the
derived maturity is PC5. PC6 composition with ``order_to_cash`` is declared as
a bridge in the specification but not executed, so it is not claimed.
"""

from __future__ import annotations

from sose.examples.process_manifest import (
    PROCESS_MATURITY_REQUIREMENTS,
    ProcessEvidence,
    ProcessManifest,
    ProcessMaturity,
)

_SRC = "src/sose/examples/storefront/"
_INTEGRATION = "tests/integration/sose/examples/storefront/"
SPECIFICATION = "docs/examples/storefront/specification.md"


def process_manifest() -> ProcessManifest:
    evidence: set[ProcessEvidence] = set()
    for level in (ProcessMaturity.PC0_REGISTERED, ProcessMaturity.PC1_BEHAVIORAL, ProcessMaturity.PC2_PROCESS,
                  ProcessMaturity.PC3_OPERATIONAL, ProcessMaturity.PC4_DURABLE, ProcessMaturity.PC5_OBSERVABLE):
        evidence.update(PROCESS_MATURITY_REQUIREMENTS[level])

    shopping, checkout, orders = _SRC + "shopping.py", _SRC + "checkout.py", _SRC + "orders.py"
    stock = _SRC + "stock.py"
    happy = _INTEGRATION + "test_storefront_happy_path.py"
    sad = _INTEGRATION + "test_storefront_sad_paths.py"
    charts = "tests/unit/sose/examples/storefront/test_storefront_statecharts.py"
    restart = "tests/e2e/sose/examples/storefront/test_storefront_restart_equivalence.py"
    workload = "tests/integration/sose/workload/test_storefront_workload.py"
    metrics_test = "tests/unit/sose/examples/storefront/test_storefront_metrics.py"
    metrics = (_SRC + "metrics.py", _SRC + "metric_catalog.py")
    sources = {
        ProcessEvidence.ENTITIES: (_SRC + "entities.py", charts),
        ProcessEvidence.STATECHARTS: (_SRC + "statecharts.py", charts),
        ProcessEvidence.COMMAND_EVENT_PATH: (shopping, checkout, orders, happy),
        ProcessEvidence.HAPPY_PATH: (happy,),
        ProcessEvidence.E2E_TERMINAL_OUTCOME: (happy,),
        ProcessEvidence.SAD_PATHS: (sad,),
        ProcessEvidence.FINITE_RESOURCES: (stock, sad, SPECIFICATION),
        ProcessEvidence.CAPACITY_CONTENTION: (stock, happy, sad, workload),
        ProcessEvidence.TIME_SEMANTICS: (shopping, orders, happy, SPECIFICATION),
        ProcessEvidence.DURABLE_STATE: (shopping, checkout, restart, workload),
        ProcessEvidence.RESTART_EQUIVALENCE: (restart, workload),
        ProcessEvidence.REPLAY_IDEMPOTENCE: (_SRC + "foundation.py", restart, workload),
        ProcessEvidence.RECURRING_RECONCILIATION: (_SRC + "definition.py", _SRC + "simulation.py", happy),
        ProcessEvidence.FAULT_RECOVERY: (restart, workload),
        ProcessEvidence.KPIS: (*metrics, metrics_test, SPECIFICATION),
        ProcessEvidence.ERD: (SPECIFICATION,),
        ProcessEvidence.STATECHART_DOCUMENTATION: (SPECIFICATION,),
        ProcessEvidence.PROCESS_DIAGRAM: (SPECIFICATION,),
        ProcessEvidence.PROJECTION_CONTRACT: (*metrics, metrics_test, SPECIFICATION),
        ProcessEvidence.CONFIGURATION_DOCUMENTATION: (_SRC + "config.py", _SRC + "script.py", SPECIFICATION),
    }
    return ProcessManifest(
        domain="storefront",
        evidence=frozenset(evidence),
        trigger="session_started",
        terminal_outcomes=frozenset({"ended", "converted", "abandoned", "completed", "declined",
                                     "unavailable", "cancelled", "returned", "closed"}),
        resources=frozenset({"sku_allocation"}),
        sad_paths=frozenset({"browse_only", "cart_abandoned", "checkout_abandoned", "payment_declined",
                             "out_of_stock", "sku_delisted", "order_cancelled", "order_returned",
                             "cancel_after_release_refused", "session_timeout", "crash_recovery"}),
        kpis=frozenset({"ecommerce.conversion_rate", "ecommerce.cart_add_rate",
                        "ecommerce.cart_abandonment_rate", "ecommerce.checkout_completion_rate",
                        "ecommerce.average_order_value", "ecommerce.return_rate",
                        "storefront.order_cancellation_rate", "storefront.payment_authorization_rate",
                        "storefront.stock_refusal_rate"}),
        specification_path=SPECIFICATION,
        evidence_sources=sources,
        assessment_complete=True,
    )
