"""Runs of the three source domains of unit economics into one store (#741).

Sales Pipeline, Workforce and Recruiting and Marketing Funnel run as three jobs on
the same logical calendar (the Marketing funnel is moved to the sales origin and
ticks daily). ``WINDOW`` holds both canonical new-business signatures (account-a
on 19 January, account-c on 29 January), the expansion of account-a and the hire
of the canonical employee, who leaves after the window.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sose.backends.simpy import SimPyBackend
from sose.examples.catalog import metric_domain_catalog
from sose.examples.marketing_funnel.definition import definition as marketing_definition
from sose.examples.sales_pipeline.config import DEFAULT_CASES
from sose.jobs.runner import SimulationJob
from sose.unit_economics import Window

SALES, WORKFORCE, MARKETING = "ue-sales", "ue-workforce", "ue-marketing"
START = datetime(2026, 1, 5, 9, tzinfo=UTC)
WINDOW = Window(START, datetime(2026, 1, 30, 9, tzinfo=UTC))
TICKS = 25
MARKETING_CONFIG = {
    "start_at": START.isoformat(), "tick_step": "P1D",
    "campaigns": [
        {"key": "paid_search_spring", "channel": "paid_search", "daily_budget_minor": 40_000},
        {"key": "lifecycle_nurture", "channel": "email", "daily_budget_minor": 1_500,
         "end_day": 10},
        {"key": "summer_display", "channel": "display", "daily_budget_minor": 9_000,
         "launch_day": 60},
    ],
}


# The deterministic id of the one lead the Marketing funnel run above captures (on
# paid_search_spring, without a converting campaign), and a Sales Pipeline whose
# account-a lead stores it (#962); account-c stays without a marketing lead id.
MARKETING_LEAD = "05e60ceb-e7ad-53f4-9f53-e9a406511c6d"
BRIDGED_SALES_CONFIG = {"cases": [
    {**case.model_dump(mode="json"),
     **({"marketing_lead": {"marketing_lead_id": MARKETING_LEAD, "owner": MARKETING,
                            "provenance": "SQL handoff"}} if index == 0 else {})}
    for index, case in enumerate(DEFAULT_CASES)]}


def definitions(sales_config: dict | None = None) -> dict:
    catalog = metric_domain_catalog()
    return {SALES: (catalog.get("sales_pipeline"), sales_config or {}),
            WORKFORCE: (catalog.get("workforce_recruiting"), {}),
            MARKETING: (marketing_definition, MARKETING_CONFIG)}


def job(store, job_id: str) -> SimulationJob:
    definition, _ = definitions()[job_id]
    return SimulationJob(job_id=job_id, definition=definition, persistence=store,
                         backend_factory=lambda at: SimPyBackend(origin=at))


def run_all(open_store, *, restart_every: int | None = None,
            sales_config: dict | None = None) -> None:
    """Run each job ``TICKS`` ticks; reopen the store every ``restart_every`` ticks."""
    store = open_store()
    for job_id, (_, config) in definitions(sales_config).items():
        job(store, job_id).initialize(config)
    for index in range(TICKS):
        if restart_every and index and index % restart_every == 0:
            _close(store)
            store = open_store()
        for job_id in definitions():
            job(store, job_id).run_tick(trigger_id=f"{job_id}-{index}")
    _close(store)


def _close(store) -> None:
    close = getattr(store, "close", None)
    if close is not None:
        close()
