"""#1028: storefront orders deplete a warehouse network whose supplier reorders P2P buys.

The example population (``tests.support.procured_network``): ``tee`` has two
suppliers at once and ``mug`` changes supplier during the run.
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime
from itertools import pairwise

import pytest

from sose.examples.p2p.population_chart import CONTRACT_TYPE, PURCHASE_TYPE
from sose.examples.warehouse_management.network_chart import MOVEMENT_TYPE, REPLENISHMENT_TYPE
from sose.persistence.memory import MemoryPersistence
from sose.sinks.canonical_export import export_job
from tests.support.procured_network import SWITCH, run


@pytest.fixture(scope="module")
def exported(tmp_path_factory):
    """The exported files of the P2P and network jobs at the cut: the export alone."""
    current = run(MemoryPersistence())
    rows: dict[str, list[dict]] = {}
    for job in (current.p2p, current.management):
        result = export_job(job, tmp_path_factory.mktemp(job.job_id))
        for entry in result.manifest.datasets:
            rows[entry.schema.name] = [json.loads(line)
                                       for line in (result.path / entry.path).read_text().splitlines()]
    return rows


def _at(text: str | None) -> datetime | None:
    return None if text is None else datetime.fromisoformat(text)


def test_contracts_start_before_they_end_and_never_overlap_for_one_supplier_and_sku(exported):
    contracts = defaultdict(list)
    assert len(exported[f"entity.{CONTRACT_TYPE}"]) == 6
    for contract in exported[f"entity.{CONTRACT_TYPE}"]:
        start, end = _at(contract["valid_from"]), _at(contract["valid_to"])
        assert start is None or end is None or start < end
        contracts[(contract["supplier"], contract["sku"])].append((start, end))
    for periods in contracts.values():
        periods.sort(key=lambda period: (period[0] is not None, period[0]))
        for (_, end), (start, _) in pairwise(periods):
            assert end is not None and start is not None and end <= start


def test_every_purchase_is_made_under_a_contract_in_force_at_its_instant(exported):
    contracts = {c["entity_id"]: c for c in exported[f"entity.{CONTRACT_TYPE}"]}
    orders = exported[f"entity.{PURCHASE_TYPE}"]
    assert orders and all(o["state"] in {"placed", "received"} for o in orders)  # no gap in the example
    for order in orders:
        contract = contracts[order["contract_id"]]
        ordered_at = _at(order["ordered_at"])
        assert (contract["supplier"], contract["sku"]) == (order["supplier"], order["sku"])
        assert contract["valid_from"] is None or _at(contract["valid_from"]) <= ordered_at
        assert contract["valid_to"] is None or ordered_at < _at(contract["valid_to"])
        assert order["amount_minor"] == contract["unit_price_minor"] * order["quantity"]


def test_the_example_has_a_sku_with_two_suppliers_at_once_and_a_sku_that_changed_supplier(exported):
    orders = exported[f"entity.{PURCHASE_TYPE}"]
    assert {o["supplier"] for o in orders if o["sku"] == "tee"} == {"acme", "globex"}
    mugs = sorted((o for o in orders if o["sku"] == "mug"), key=lambda o: o["ordered_at"])
    assert {o["supplier"] for o in mugs if _at(o["ordered_at"]) < SWITCH} == {"acme"}
    assert {o["supplier"] for o in mugs if _at(o["ordered_at"]) >= SWITCH} == {"initech"}


def test_every_purchase_order_buys_a_reorder_and_every_receipt_is_a_network_receipt_movement(exported):
    reorders = {r["entity_id"]: r for r in exported[f"entity.{REPLENISHMENT_TYPE}"]}
    orders = exported[f"entity.{PURCHASE_TYPE}"]
    assert {o["replenishment_id"] for o in orders} <= set(reorders)
    receipts = {m["cause_id"]: m for m in exported[f"entity.{MOVEMENT_TYPE}"] if m["kind"] == "receipt"}
    received = [o for o in orders if o["state"] == "received"]
    assert received
    assert sorted(receipts) == sorted(o["replenishment_id"] for o in received)
    for order in received:
        movement, reorder = receipts[order["replenishment_id"]], reorders[order["replenishment_id"]]
        assert (movement["warehouse"], movement["sku"], movement["quantity"]) == (
            order["warehouse"], order["sku"], order["quantity"])
        assert movement["moved_at"] == reorder["received_at"] and order["due_at"] == reorder["due_at"]
        assert _at(movement["moved_at"]) >= _at(order["due_at"])
    for order in orders:
        if order["state"] != "received":
            assert reorders[order["replenishment_id"]]["received_at"] is None
        if order["state"] == "unsourced":
            assert reorders[order["replenishment_id"]]["state"] == "cancelled"
