"""#741: unit economics are identical after restarts on SQLite and PostgreSQL.

The three source jobs run into one durable store that is closed and reopened every
few ticks; every result read back equals the result of one uninterrupted in-memory
run, and computing them writes nothing. PostgreSQL runs with
``SOSE_TEST_POSTGRES_DSN``. Cohort attribution through the #962 lead bridge is checked
the same way on SQLite.
"""

from __future__ import annotations

import os
from uuid import uuid4

import pytest

from sose.persistence.memory import MemoryPersistence
from sose.unit_economics import Derivability, Status, measure_unit_economics
from sose.unit_economics.attribution import UNBRIDGED, AttributionInputs, attribute_cohorts
from sose.unit_economics.bridge import lead_bridge, marketing_leads
from sose.unit_economics.sources import (
    bookings_revenue,
    marketing_costs,
    sales_customers,
    workforce_employees,
)
from tests.support.unit_economics import (
    BRIDGED_SALES_CONFIG,
    MARKETING,
    MARKETING_LEAD,
    SALES,
    WINDOW,
    WORKFORCE,
    run_all,
)

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")


def _sqlite(tmp_path):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    path = tmp_path / "unit-economics.sqlite"
    return lambda: SQLiteIncrementalPersistence(path)


def _postgres(_tmp_path):
    from sose.persistence.postgres import PostgresPersistence

    namespace = f"unit_economics_{uuid4().hex[:12]}"
    return lambda: PostgresPersistence(DSN, namespace=namespace)


def _results(store):
    customers = sales_customers(store, SALES)
    return measure_unit_economics(
        WINDOW, costs=marketing_costs(store, WINDOW, currency="USD", job_id=MARKETING),
        customers=customers, workforce=workforce_employees(store, WORKFORCE),
        revenue=bookings_revenue(customers, WINDOW, currency="USD"))


def _snapshot(store):
    return (len(store.entities()), len(store.events()))


@pytest.mark.parametrize("factory", [
    pytest.param(_sqlite, id="sqlite"),
    pytest.param(_postgres, id="postgres",
                 marks=pytest.mark.skipif(not DSN, reason="SOSE_TEST_POSTGRES_DSN required")),
])
def test_results_survive_restarts_and_reading_writes_nothing(factory, tmp_path) -> None:
    memory = MemoryPersistence()
    run_all(lambda: memory)
    expected = _results(memory)

    open_store = factory(tmp_path)
    run_all(open_store, restart_every=4)
    store = open_store()
    try:
        before = _snapshot(store)
        assert _results(store) == expected
        assert _results(store) == expected
        assert _snapshot(store) == before
    finally:
        store.close()


def _attribution(store):
    return attribute_cohorts(AttributionInputs(
        sales_customers(store, SALES), lead_bridge(store, SALES), marketing_leads(store, MARKETING),
        marketing_costs(store, WINDOW, currency="USD", job_id=MARKETING), touch="first_touch"),
        WINDOW)


def test_the_unbridged_canonical_run_records_no_bridge() -> None:
    memory = MemoryPersistence()
    run_all(lambda: memory)
    assert lead_bridge(memory, SALES).bridges == ()
    report = _attribution(memory)
    assert len(report.cohort(UNBRIDGED).accounts) == 2
    assert report.coverage["attributed"] == 0
    assert report.attribution is Derivability.PROXY


def test_cohort_attribution_through_the_bridge_survives_restarts(tmp_path) -> None:
    memory = MemoryPersistence()
    run_all(lambda: memory, sales_config=BRIDGED_SALES_CONFIG)
    expected = _attribution(memory)
    (bridge,) = lead_bridge(memory, SALES).bridges
    assert (bridge.marketing_lead_id, bridge.owner, bridge.provenance) == (
        MARKETING_LEAD, MARKETING, "SQL handoff")
    (lead,) = marketing_leads(memory, MARKETING).leads
    assert lead.lead_id == MARKETING_LEAD and lead.converting_campaign_id is None
    campaign = expected.cohort(lead.first_touch_campaign_id)
    assert len(campaign.accounts) == 1 and campaign.cac.status is Status.VALUE
    # The whole paid_search_spring spend over its one bridged acquisition.
    cost = next(item for item in marketing_costs(memory, WINDOW, currency="USD", job_id=MARKETING)
                if item.cost_id == f"marketing_funnel:{lead.first_touch_campaign_id}")
    assert campaign.cac.value == cost.amount_minor
    assert len(expected.cohort(UNBRIDGED).accounts) == 1
    # The converting touch: this lead has no converting campaign, so it is unresolved.
    converting = attribute_cohorts(AttributionInputs(
        sales_customers(memory, SALES), lead_bridge(memory, SALES),
        marketing_leads(memory, MARKETING)), WINDOW)
    assert converting.coverage["unresolved"] == 1

    open_store = _sqlite(tmp_path)
    run_all(open_store, restart_every=4, sales_config=BRIDGED_SALES_CONFIG)
    store = open_store()
    try:
        before = _snapshot(store)
        assert _attribution(store) == expected
        assert _snapshot(store) == before
    finally:
        store.close()
