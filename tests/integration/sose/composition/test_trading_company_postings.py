"""Trading Company posts O2C revenue atomically through the R2R period gate (#869).

The opt-in path posts the invoice in the unit of work of the O2C transition, in the
period of the R2R journal that the order's settlement binding names. The default
path writes no posting, and the opted-in path changes no domain record.
"""

from __future__ import annotations

import os
from dataclasses import replace
from uuid import uuid4

import pytest

from sose.accounting import (
    REFERENCE_CHART,
    DurablePostingLedger,
    PeriodNotPostable,
    reconcile,
)
from sose.composition import trading_company_customer_stages as stages
from sose.composition.trading_company_customer import run_customer_demand_path
from sose.composition.trading_company_postings import (
    customer_source_effects,
    posting_persistence,
    run_customer_demand_path_with_postings,
)
from sose.persistence.memory import MemoryPersistence
from sose.persistence.records import state_to_records
from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
ORGANIZATION = "trading-customer-postings"


@pytest.fixture(params=[
    "memory",
    "sqlite-incremental",
    pytest.param("postgres", marks=pytest.mark.skipif(
        not DSN, reason="SOSE_TEST_POSTGRES_DSN required",
    )),
])
def opener(request, tmp_path):
    """Opens a new adapter instance on one shared store (the same object for memory)."""
    opened = []
    if request.param == "memory":
        store = MemoryPersistence()

        def open_store():
            return store
    elif request.param == "postgres":
        from sose.persistence.postgres import PostgresPersistence

        namespace = f"tcpost_{uuid4().hex[:12]}"

        def open_store():
            opened.append(PostgresPersistence(DSN, namespace=namespace))
            return opened[-1]
    else:
        path = tmp_path / "trading.sqlite3"

        def open_store():
            opened.append(SQLiteIncrementalPersistence(path))
            return opened[-1]

    yield open_store
    for store in opened:
        store.close()


def _bound_period_label(store, result) -> str:
    journal = store.entity("journal_entry", result.journal_id)
    return store.entity("accounting_period", journal.attributes["period_id"]).attributes[
        "period"
    ]


def test_opted_in_path_posts_the_invoice_in_the_bound_r2r_period(opener) -> None:
    store = opener()
    result = run_customer_demand_path_with_postings(
        organization_id=ORGANIZATION, persistence=store, instance_key="customer-1",
    )
    assert result.persistence is store

    restarted = opener()
    entries = DurablePostingLedger(restarted, REFERENCE_CHART).entries()
    assert len(entries) == 1
    source = entries[0].source
    assert (source.domain, source.entity_type, source.event) == (
        "order_to_cash", "sales_order", "invoice",
    )
    assert source.entity_id == result.o2c_order_id
    assert source.owner_id == ORGANIZATION
    assert source.amount_minor == 25_000 and source.currency == "USD"
    assert source.period == _bound_period_label(restarted, result)
    effects = customer_source_effects(restarted)
    assert [effect.effect_id for effect in effects] == [source.effect_id]
    assert reconcile(effects, DurablePostingLedger(restarted, REFERENCE_CHART).replay()).ok


def test_postings_are_opt_in_and_leave_domain_history_unchanged() -> None:
    plain, posted = MemoryPersistence(), MemoryPersistence()
    run_customer_demand_path(
        organization_id=ORGANIZATION, persistence=plain, instance_key="customer-1",
    )
    run_customer_demand_path_with_postings(
        organization_id=ORGANIZATION, persistence=posted, instance_key="customer-1",
    )
    assert plain.posting_entries() == ()
    default = run_customer_demand_path(organization_id=ORGANIZATION).persistence
    assert default.posting_entries() == ()
    # Every durable record but the posting is byte-identical to the default path.
    posted_records = state_to_records(posted._snapshot_state())
    postings = {key for key in posted_records if key[0] == "posting_entries"}
    assert len(postings) == 1
    assert {
        key: record for key, record in posted_records.items() if key not in postings
    } == state_to_records(plain._snapshot_state())


def test_a_closed_r2r_period_refuses_the_invoice_and_its_posting(monkeypatch) -> None:
    seed = stages.r2r.seed_reference

    def seed_closed(persistence, **arguments):
        entities = seed(persistence, **arguments)
        period = persistence.entity("accounting_period", entities.period_id)
        with persistence.transaction() as uow:
            uow.save_entity(replace(period, state="closed"))
        return entities

    monkeypatch.setattr(stages.r2r, "seed_reference", seed_closed)
    store = MemoryPersistence()
    with pytest.raises(PeriodNotPostable, match="closed"):
        run_customer_demand_path_with_postings(
            organization_id=ORGANIZATION, persistence=store, instance_key="customer-1",
        )
    orders = [entity for entity in store.entities() if entity.entity_type == "sales_order"]
    assert [order.state for order in orders] == ["shipped"]
    assert store.posting_entries() == ()


def test_posting_persistence_uses_the_reference_chart_by_default() -> None:
    store = MemoryPersistence()
    wrapped = posting_persistence(store)
    assert wrapped.wrapped is store
    assert wrapped._chart is REFERENCE_CHART
