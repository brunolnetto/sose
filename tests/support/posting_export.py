"""Posting entries of a run, and the ``posting_entry`` example export they give (#1033).

``record_postings`` stores the entries of :data:`EFFECTS` (an invoice, its
collection and a refund that reverses part of the revenue) for the run owner and
one entry of another owner through ``DurablePostingLedger``. ``example_files`` exports
the run and returns the files of ``docs/architecture/examples/canonical-export/
posting_entry/``: the partition, its bindings and the ODCS contract of the posting
dataset. ``write()`` regenerates them; a test keeps them in sync.

:data:`CHART` is an example chart, not the reference chart: the refund rule is
illustrative (no reference domain persists a refund amount yet, ADR-0017).
"""
from __future__ import annotations

import hashlib
import json
from datetime import timedelta
from pathlib import Path
from unittest import mock

from sose.accounting import (
    ChartOfAccounts,
    DurablePostingLedger,
    PostingRule,
    SourceEffect,
    ValueStatus,
    post,
)
from sose.accounting.reference import REFERENCE_CHART
from sose.export.bindings import build_bindings
from sose.export.bindings import to_json as bindings_json
from sose.export.contracts import build_contracts, contract_file, to_yaml
from sose.persistence.memory import MemoryPersistence
from sose.sinks.canonical_export import producer
from sose.sinks.canonical_export.posting_datasets import KIND
from tests.support.canonical_export import OWNER, T0, state

EXAMPLE = Path(__file__).parents[2] / "docs/architecture/examples/canonical-export/posting_entry"
OTHER_OWNER = "job-b"
PRODUCER = {"name": "sose", "version": "0.0.0-example"}

CHART = ChartOfAccounts(
    chart_id="example.commerce", version="1.0", currencies={"USD": 2, "JPY": 0},
    accounts=REFERENCE_CHART.accounts,
    rules=(*REFERENCE_CHART.rules[:2], PostingRule(
        rule_id="o2c.receivable.refund", domain="order_to_cash", entity_type="receivable",
        event="refund", debit="sales_revenue", credit="cash",
        description="Example only: a refund reverses revenue as its own entry.")),
)


def effect(entity_type: str, entity_id: str, event: str, amount: int | None, *,
           owner: str = OWNER, currency: str = "USD", period: str = "2026-01",
           value_status: ValueStatus = ValueStatus.OBSERVED, minutes: int = 0) -> SourceEffect:
    return SourceEffect(
        owner_id=owner, component_id="order_to_cash", domain="order_to_cash",
        entity_type=entity_type, entity_id=entity_id, event=event,
        source_event_id=f"{owner}:{entity_id}:{event}", occurred_at=T0 + timedelta(minutes=minutes),
        period=period, currency=currency, amount_minor=amount, value_status=value_status)


EFFECTS = (
    effect("sales_order", "order-1", "invoice", 25_000),
    effect("receivable", "receivable-1", "collect", 25_000, minutes=30),
    effect("receivable", "receivable-1", "refund", 5_000, minutes=60),
)
FOREIGN = (effect("sales_order", "order-9", "invoice", 7_000, owner=OTHER_OWNER),)


def record_postings(store, effects=EFFECTS + FOREIGN, *, owners=(OWNER, OTHER_OWNER)):
    """Save the owners' job states, then record one entry per effect."""
    with store.transaction() as uow:
        for owner in owners:
            uow.save_job_state(state(owner))
    ledger = DurablePostingLedger(store, CHART)
    ledger.record_all(post(item, CHART) for item in effects)
    return store


def example_files() -> dict[str, bytes]:
    """The example's files by name, exported from a memory store with a pinned producer."""
    store = record_postings(MemoryPersistence())
    with mock.patch.object(producer, "PRODUCER", PRODUCER):
        manifest, files = producer.build_export(producer.ExportSource(
            persistence=store, state=store.job_state(OWNER),
            records=producer.select_run(store.events(), store, owner_id=OWNER),
            charts=(CHART,)), namespace="sose")
    raw = manifest.to_json()
    bindings = build_bindings(manifest, manifest_sha256=hashlib.sha256(raw).hexdigest())
    contract = build_contracts(manifest, json.loads(bindings_json(bindings)))[KIND]
    return {"manifest.json": raw, **files, "bindings.json": bindings_json(bindings),
            contract_file(KIND): to_yaml(contract)}


def write(directory: Path = EXAMPLE) -> None:
    """Regenerate the example; ``python -c 'from tests.support.posting_export import write; write()'``."""
    directory.mkdir(parents=True, exist_ok=True)
    for name, content in example_files().items():
        (directory / name).write_bytes(content)
