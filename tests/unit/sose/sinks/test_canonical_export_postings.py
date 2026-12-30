"""#1033: the ``posting_entry`` dataset kind (ADR-0017 postings, ADR-0023, contract 1.3).

Every committed posting entry of the run's owner has one row per line; another
owner's entries never appear and a source event of another owner is refused; a
reversal is its own rows, never netted; a consumer rebuilds the account
balances of the ledger from the rows alone; a run without postings exports the
bytes it exported before; restart exports the same bytes; and the committed
example (partition, bindings, ODCS contract) is what the producer writes.
"""
from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import replace

import pytest
import yaml

from sose.accounting import DurablePostingLedger, PostingRecord, ValueStatus, post
from sose.core.events import DomainEvent
from sose.export import ExportContractError, Manifest, parse_manifest, validate_dataset_file
from sose.export import identity as ids
from sose.export.bindings import build_bindings
from sose.export.contracts import _money, build_contracts, check_contracts, contract_file
from sose.export.manifest import (
    KIND_CONTRACT_VERSIONS,
    contract_version_of,
    in_contract,
    kind_contract_version,
)
from sose.export.schema import KINDS
from sose.persistence.memory import MemoryPersistence
from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence
from sose.sinks.canonical_export import DATASET_BUILDERS, export_run
from sose.sinks.canonical_export.posting_datasets import COLUMNS, KIND, posting_entry_datasets
from tests.support.canonical_export import OWNER, T0, Store, state
from tests.support.posting_export import (
    CHART,
    EFFECTS,
    EXAMPLE,
    FOREIGN,
    effect,
    example_files,
    record_postings,
)
from tests.unit.sose.export.test_odcs_contracts import assert_valid_odcs

WITHOUT_POSTINGS = tuple(b for b in DATASET_BUILDERS if b is not posting_entry_datasets)


def _export(store, root, *, builders=DATASET_BUILDERS, charts=(CHART,)):
    result = export_run(store, store, job_id=OWNER, root=root, builders=builders, charts=charts)
    manifest = parse_manifest(json.loads((result.path / "manifest.json").read_text("utf-8")))
    rows = {entry.schema.name: validate_dataset_file(
        entry, (result.path / entry.path).read_bytes(), run=manifest.run.run_id,
    ) for entry in manifest.datasets}
    files = {p.name: p.read_bytes() for p in sorted(result.path.iterdir())}
    return manifest, rows, files


def _net_debits(rows):
    """What a consumer computes from the rows: net debit per balance unit and account."""
    nets: dict[tuple, int] = defaultdict(int)
    for row in rows:
        unit = (row["owner_id"], row["component_id"], row["period"], row["currency"],
                row["value_status"], row["account"])
        nets[unit] += row["amount_minor"] if row["side"] == "debit" else -row["amount_minor"]
    return dict(nets)


def test_every_entry_of_the_owner_has_one_row_per_line_and_a_reversal_is_not_netted(tmp_path):
    store = record_postings(MemoryPersistence())
    manifest, rows, _ = _export(store, tmp_path)
    lines = rows[KIND]
    owned = [post(item, CHART) for item in EFFECTS]
    assert manifest.contract_version == "1.3"
    assert sorted((r["entry_id"], r["line"]) for r in lines) == sorted(
        (entry.entry_id, line.line) for entry in owned for line in entry.lines)
    assert {r["owner_id"] for r in lines} == {OWNER}
    refund = [r for r in lines if r["event"] == "refund"]
    assert sorted((r["account"], r["side"], r["amount_minor"]) for r in refund) == [
        ("cash", "credit", 5_000), ("sales_revenue", "debit", 5_000)]
    revenue = [r["amount_minor"] for r in lines if r["account"] == "sales_revenue"]
    assert sorted(revenue) == [5_000, 25_000]
    entry = owned[0]
    first = next(r for r in lines if (r["entry_id"], r["line"]) == (entry.entry_id, 1))
    assert first["posting_id"] == entry.posting_id(entry.lines[0])
    assert first["effect_id"] == entry.source.effect_id
    assert first["content_hash"] == entry.content_hash
    assert (first["occurred_at"], first["currency"], first["currency_exponent"]) == (
        T0.isoformat(), "USD", 2)


def test_a_consumer_rebuilds_the_ledger_balances_from_the_rows_alone(tmp_path):
    effects = (*EFFECTS,
               effect("sales_order", "order-2", "invoice", 1_200, currency="JPY"),
               effect("sales_order", "order-3", "invoice", 900, period="2026-02"),
               effect("sales_order", "order-4", "invoice", 300,
                      value_status=ValueStatus.ASSUMED))
    store = record_postings(MemoryPersistence(), effects + FOREIGN)
    _, rows, _ = _export(store, tmp_path)
    ledger = DurablePostingLedger(store, CHART).replay()
    expected = {(key.owner_id, key.component_id, key.period, key.currency,
                 key.value_status.value, account): balance.net_debit_minor
                for key, accounts in ledger.balances().items() if key.owner_id == OWNER
                for account, balance in accounts.items()}
    assert _net_debits(rows[KIND]) == expected
    assert len({unit[:5] for unit in expected}) == 4


def test_a_run_without_postings_exports_the_bytes_it_exported_before(tmp_path):
    foreign_only = record_postings(MemoryPersistence(), FOREIGN)
    incapable = Store(states=[state()])
    for index, store in enumerate((foreign_only, incapable)):
        manifest, _, files = _export(store, tmp_path / f"now{index}")
        before = _export(store, tmp_path / f"before{index}", builders=WITHOUT_POSTINGS)[2]
        assert files == before and manifest.contract_version == "1.2"
        assert KIND not in manifest.schemas()


def test_a_restart_exports_the_same_bytes_as_memory(tmp_path):
    path = tmp_path / "postings.sqlite3"
    store = record_postings(SQLiteIncrementalPersistence(path))
    first = _export(store, tmp_path / "first")[2]
    store.close()
    reopened = SQLiteIncrementalPersistence(path)
    DurablePostingLedger(reopened, CHART).record_all(post(item, CHART) for item in EFFECTS)
    try:
        assert _export(reopened, tmp_path / "again")[2] == first
    finally:
        reopened.close()
    assert _export(record_postings(MemoryPersistence()), tmp_path / "memory")[2] == first


def _store_with(events, effects=EFFECTS):
    records = tuple(sorted((PostingRecord.of(post(item, CHART)) for item in effects),
                           key=lambda record: record.entry_id))
    return Store(states=[state()], events=events, posting_entries=lambda: records,
                 posting_entry=lambda entry_id: None)


def test_a_source_event_written_by_another_owner_is_refused(tmp_path):
    claimed = DomainEvent(event_id=EFFECTS[0].source_event_id, name="o2c.invoiced",
                          entity_type="sales_order", entity_id="order-1", occurred_at=T0,
                          tick=0, payload={}, owner_id="job-b")
    with pytest.raises(ExportContractError, match="cannot be attributed to run owner"):
        _export(_store_with([claimed]), tmp_path)
    own = replace(claimed, owner_id=OWNER)
    assert len(_export(_store_with([own]), tmp_path / "own")[1][KIND]) == 6


def test_a_kind_needs_the_contract_minor_that_added_it():
    assert contract_version_of(["entity", "job_trigger"]) == "1.2"
    assert contract_version_of(["job_trigger", KIND]) == "1.3"
    assert in_contract("resource_preemption", "1.2") and not in_contract(KIND, "1.2")
    manifest = parse_manifest(json.loads((EXAMPLE / "manifest.json").read_bytes()))
    with pytest.raises(ExportContractError, match="needs contract 1.3, not 1.2"):
        Manifest(**{**manifest.__dict__, "contract_version": "1.2"})


@pytest.mark.parametrize(("kind", "version"), [
    ("resource_occupancy", "1.0"), ("resource_preemption", "1.1"), (KIND, "1.2")])
def test_a_manifest_older_than_a_kind_it_carries_is_refused(kind, version):
    assert not in_contract(kind, version)
    assert in_contract(kind, kind_contract_version(kind))
    assert set(KIND_CONTRACT_VERSIONS) == KINDS
    manifest = parse_manifest(json.loads((EXAMPLE / "manifest.json").read_bytes()))
    entry = manifest.datasets[1]
    schema = replace(entry.schema, kind=kind, name=f"{kind}.dock", entity_type="dock") \
        if kind != KIND else entry.schema
    dataset = ids.dataset_id(manifest.run.run_id, schema.name, schema.major)
    moved = replace(entry, schema=schema, dataset_id=dataset,
                    batch_id=ids.batch_id(dataset, manifest.cut.next_tick),
                    path=f"{schema.name}.jsonl")
    with pytest.raises(ExportContractError, match=f"needs contract .*, not {version}"):
        Manifest(**{**manifest.__dict__, "contract_version": version, "datasets": (moved,)})
    with pytest.raises(ExportContractError, match="unknown dataset kind"):
        kind_contract_version("event")


def test_the_exponent_is_the_charts_not_iso_4217(tmp_path):
    """A chart may declare any exponent; the rows carry the chart's, here USD 3."""
    chart = CHART.model_copy(update={"currencies": {"USD": 3, "JPY": 0}})
    store = MemoryPersistence()
    with store.transaction() as uow:
        uow.save_job_state(state(OWNER))
    DurablePostingLedger(store, chart).record_all(post(item, chart) for item in EFFECTS)
    rows = _export(store, tmp_path, charts=(chart,))[1][KIND]
    assert {row["currency_exponent"] for row in rows} == {3}


@pytest.mark.parametrize("charts", [
    (), (CHART.model_copy(update={"chart_id": "other.chart"}),),
    (CHART.model_copy(update={"currencies": {"JPY": 0}}),)])
def test_a_posting_without_its_chart_or_currency_is_refused(tmp_path, charts):
    with pytest.raises(ExportContractError, match="pass it in charts"):
        _export(record_postings(MemoryPersistence()), tmp_path, charts=charts)


def test_charts_that_disagree_on_an_exponent_are_refused(tmp_path):
    other = CHART.model_copy(update={"version": "1.1", "currencies": {"USD": 3}})
    with pytest.raises(ExportContractError, match="disagree on a currency exponent"):
        _export(record_postings(MemoryPersistence()), tmp_path, charts=(CHART, other))
    same = CHART.model_copy(update={"version": "1.1", "currencies": {"USD": 2, "EUR": 2}})
    assert _export(record_postings(MemoryPersistence()), tmp_path / "ok",
                   charts=(CHART, same))[1][KIND]


def test_a_money_column_without_its_currency_columns_is_refused():
    amount = next(c for c in COLUMNS if c.name == "amount_minor")
    with pytest.raises(ExportContractError, match="money columns .*currency_exponent"):
        _money(KIND, amount, {"amount_minor", "currency"})
    assert _money("job_trigger", amount, set()) == {}


def test_a_12_export_lists_no_posting_dataset_as_absent(tmp_path):
    manifest = _export(Store(states=[state()]), tmp_path)[0]
    absent = build_bindings(manifest, manifest_sha256="0" * 64)["absent_datasets"]
    assert KIND not in {item["kind"] for item in absent} and absent


def test_the_example_is_what_the_producer_writes():
    files = example_files()
    assert sorted(p.name for p in EXAMPLE.iterdir()) == sorted(files)
    for name, content in files.items():
        assert (EXAMPLE / name).read_bytes() == content, f"regenerate {name}: write()"
    raw = files["manifest.json"]
    manifest = parse_manifest(json.loads(raw))
    partition = {entry.path: files[entry.path] for entry in manifest.datasets}
    bindings = json.loads(files["bindings.json"])
    contract = yaml.safe_load(files[contract_file(KIND)])
    assert_valid_odcs(contract)
    others = {name: doc for name, doc in build_contracts(manifest, bindings).items()
              if name != KIND}
    assert check_contracts({KIND: contract, **others}, bindings, raw, partition) == manifest
    properties = {p["name"]: p for p in contract["schema"][0]["properties"]}
    assert [properties[k].get("primaryKeyPosition") for k in ("run_id", "entry_id", "line")] == [
        1, 2, 3]
    money = {c["property"]: c["value"] for c in properties["amount_minor"]["customProperties"]}
    assert (money["valueKind"], money["fidelity"], properties["amount_minor"]["logicalType"]) == (
        "money_minor", "exact", "integer")
    assert (money["currencyColumn"], money["exponentColumn"]) == ("currency", "currency_exponent")
    assert money["scale"] == "amount_minor / 10 ** currency_exponent of the same row"
    assert "minorUnitExponent" not in money
    assert "currencyColumn" not in {c["property"] for p in properties.values()
                                    if p["name"] != "amount_minor"
                                    for c in p["customProperties"]}
