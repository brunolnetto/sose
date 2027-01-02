"""The example population of the digital service provider (#1079)."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from sose.examples.commerce_run.references import LastTick, load_entities
from sose.examples.digital_service import DigitalServiceProvider
from sose.sinks.canonical_export import export_job

STEP = timedelta(hours=6)
# Visitors arrive for three days; most convert, open or click the two nurture
# emails and are accepted, so accepted leads reach sales within the first week.
WORKLOAD = {
    "arrival": {"kind": "poisson", "rate": 8.0, "per": "P1D"},
    "horizon": {"until": "P3D"},
    "attributes": {"source": {"kind": "categorical", "weights": {"paid_search_spring": 3.0, "direct": 1.0}}},
    "decisions": {
        "conversion": {"convert_lead": 0.6, "convert_signup": 0.05, "leave": 0.35},
        "email_response": {"ignore_email": 0.2, "open_email": 0.4, "click_email": 0.4, "unsubscribe_email": 0.0,
                           "bounce_email": 0.0},
        "sales_review": {"accept_lead": 0.8, "reject_lead": 0.2},
    },
}
MARKETING = {"tick_step": "PT6H", "nurture_email_days": [1, 2], "nurture_days": 4,
             "email_responses": ["click", "open"]}
SALES = {"marketing_intake": {"decision_delay_min": "P1D", "decision_delay_max": "P3D"}}
SUBSCRIPTIONS = {"sales_intake": {"tenure_min": "P2D", "tenure_max": "P6D", "churn_probability": 0.5}}
PRODUCT = {"subscription_intake": {"usage_days": 7}}
TRIGGERS = 48  # the cut: twelve days of six-hour ticks
# A smaller, faster chain for the SQLite restart and crash comparisons: fewer
# visitors, quicker decisions and churns, so every contract is still consumed.
SHORT = {
    "marketing_config": {**MARKETING, "tick_step": "PT12H"},
    "marketing_workload": {**WORKLOAD, "arrival": {"kind": "poisson", "rate": 4.0, "per": "P1D"},
                           "horizon": {"until": "P2D"}},
    "sales_config": {"marketing_intake": {"decision_delay_min": "PT12H", "decision_delay_max": "P1D"}},
    "subscription_config": {"sales_intake": {"tenure_min": "P1D", "tenure_max": "P2D", "churn_probability": 0.9}},
    "product_config": {"subscription_intake": {"usage_days": 3}},
}
SHORT_TRIGGERS = 16  # eight days of twelve-hour ticks


def organization(store) -> DigitalServiceProvider:
    return DigitalServiceProvider(store)


def initialize(current: DigitalServiceProvider, profile: dict | None = None) -> DigitalServiceProvider:
    kwargs = {"marketing_config": MARKETING, "marketing_workload": WORKLOAD, "sales_config": SALES,
              "subscription_config": SUBSCRIPTIONS, "product_config": PRODUCT}
    current.initialize(**{**kwargs, **(profile or {})})
    return current


def run(store, *, triggers: int = TRIGGERS, restart_with=None, restart_every: int = 1,
        profile: dict | None = None) -> DigitalServiceProvider:
    """Run the organization to the cut; ``restart_with(store)`` reopens the store every ``restart_every`` triggers."""
    current = initialize(organization(store), profile)
    for index in range(triggers):
        if restart_with is not None and index % restart_every == 0:
            store = restart_with(store)
            current = organization(store)
        current.run_trigger(f"t{index}")
    return current


def export_rows(current: DigitalServiceProvider, output: Path) -> tuple[dict, LastTick]:
    """The exported entity rows of the four jobs at their common cut, and the cut's last tick."""
    partitions = [export_job(job, output).path for job in current.jobs]
    cut = current.product.state().logical_time
    return load_entities(partitions), LastTick(start=cut - STEP, cut=cut)


def seed_map_run():
    """The chain run of the seed map (``tests.support.seed_map.COMPOSED``)."""
    from sose.persistence.memory import MemoryPersistence

    store = MemoryPersistence()
    run(store)
    return store
