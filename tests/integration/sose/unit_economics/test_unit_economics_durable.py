"""#741: unit economics are identical after restarts on SQLite and PostgreSQL.

The three source jobs run into one durable store that is closed and reopened every
few ticks; every result read back equals the result of one uninterrupted in-memory
run, and computing them writes nothing. PostgreSQL runs with
``SOSE_TEST_POSTGRES_DSN``.
"""

from __future__ import annotations

import os
from uuid import uuid4

import pytest

from sose.persistence.memory import MemoryPersistence
from sose.unit_economics import measure_unit_economics
from sose.unit_economics.sources import (
    bookings_revenue,
    marketing_costs,
    sales_customers,
    workforce_employees,
)
from tests.support.unit_economics import MARKETING, SALES, WINDOW, WORKFORCE, run_all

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
