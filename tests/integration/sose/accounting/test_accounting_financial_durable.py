"""Financial statements from durable postings after a restart (#740).

Runs on SQLite incremental and PostgreSQL. Postings and Record to Report periods are
written, the adapter is reopened, and the report built from the replayed ledger and
the periods read back is identical to the in-memory one. Building it writes nothing.
"""

from __future__ import annotations

import os
from fractions import Fraction
from uuid import uuid4

import pytest

from sose.accounting import (
    DurablePostingLedger,
    FigureStatus,
    OpeningCash,
    StatementKey,
    ValueStatus,
    financial_report,
    post,
    read_period_states,
)
from sose.examples.record_to_report.entities import AccountingPeriod
from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence
from tests.support.financial_books import (
    BOOKS_CHART,
    BOOKS_MAPPING,
    ledger_of,
    october,
    september,
)

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
NEEDS_POSTGRES = pytest.mark.skipif(not DSN, reason="SOSE_TEST_POSTGRES_DSN required")
EFFECTS = [*september(), *october()]
PERIODS = {"2026-09": "period-2026-09", "2026-10": "period-2026-10"}
OPENINGS = [
    OpeningCash(owner_id="org-1", period="2026-09", currency="USD", amount_minor=100_000,
                source="bank statement"),
    OpeningCash(owner_id="org-1", period="2026-10", currency="USD", amount_minor=145_000,
                source="bank statement"),
]


@pytest.fixture(params=["sqlite-incremental", pytest.param("postgres", marks=NEEDS_POSTGRES)])
def opener(request, tmp_path):
    opened = []
    if request.param == "postgres":
        from sose.persistence.postgres import PostgresPersistence

        namespace = f"fin_{uuid4().hex[:12]}"

        def open_store():
            opened.append(PostgresPersistence(DSN, namespace=namespace))
            return opened[-1]
    else:
        path = tmp_path / "financials.sqlite3"

        def open_store():
            opened.append(SQLiteIncrementalPersistence(path))
            return opened[-1]

    yield open_store
    for store in opened:
        store.close()


def write_books(store, october_state: str) -> None:
    with store.transaction() as uow:
        for label, period_id in PERIODS.items():
            state = "closed" if label == "2026-09" else october_state
            uow.save_entity(AccountingPeriod(id=period_id, state=state,
                                             attributes={"period": label}))
    DurablePostingLedger(store, BOOKS_CHART).record_all(post(e, BOOKS_CHART) for e in EFFECTS)


def durable_report(store):
    ledger = DurablePostingLedger(store, BOOKS_CHART).replay()
    states = read_period_states(store, PERIODS)
    return financial_report(ledger, EFFECTS, BOOKS_MAPPING, states, OPENINGS)


def test_report_after_restart_equals_the_in_memory_report(opener) -> None:
    writer = opener()
    write_books(writer, "closed")
    writer.close()

    store = opener()
    before = store.posting_entries()
    report = durable_report(store)
    assert store.posting_entries() == before
    expected = financial_report(
        ledger_of(EFFECTS), EFFECTS, BOOKS_MAPPING,
        {"2026-09": "closed", "2026-10": "closed"}, OPENINGS,
    )
    assert report == expected
    october_key = StatementKey("org-1", "2026-10", "USD", ValueStatus.OBSERVED, None)
    assert report.value("finance.runway", october_key).value == Fraction(25, 4)
    september_key = StatementKey("org-1", "2026-09", "USD", ValueStatus.OBSERVED, None)
    assert report.value("finance.net_margin", september_key).value == Fraction(27, 100)


def test_an_open_r2r_period_is_withheld_after_restart(opener) -> None:
    writer = opener()
    write_books(writer, "reopened")
    writer.close()

    report = durable_report(opener())
    statuses = {v.status for v in report.values if v.key.period == "2026-10"}
    assert statuses == {FigureStatus.WITHHELD}
    assert all(v.value is None for v in report.values if v.key.period == "2026-10")
    assert any(v.key.period == "2026-09" for v in report.published())
