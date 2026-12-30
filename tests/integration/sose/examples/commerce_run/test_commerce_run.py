"""#1029: one organization, one seed, one cutoff and one coherent export across five domains.

The tiny run of ``tests.support.commerce_run``: storefront, Warehouse
Fulfillment, P2P, Warehouse Management and Logistics in workload mode under one
root seed, exported at a common cutoff.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from datetime import datetime, timedelta

import pytest

from sose.examples.commerce_organization import CommerceOrganization
from sose.examples.commerce_run import (
    COMMERCE_MANIFEST,
    COMPONENTS,
    DanglingReferenceError,
    generate_commerce_export,
    load_config,
    load_entities,
    verify_commerce_export,
    write_commerce_export,
)
from sose.examples.commerce_run import manifest as manifest_module
from sose.export import ExportContractError
from sose.persistence.memory import MemoryPersistence
from tests.support.commerce_run import TINY

COMMIT = "0" * 40


def _hashes(directory) -> dict[str, str]:
    return {path.relative_to(directory).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(directory.rglob("*")) if path.is_file()}


@pytest.fixture(scope="module")
def continuous(tmp_path_factory):
    output = tmp_path_factory.mktemp("continuous")
    result = generate_commerce_export(TINY, output, commit=COMMIT)
    return output, result


@pytest.fixture(scope="module")
def restarted(tmp_path_factory):
    """The same run stopped after four triggers, then resumed by new jobs on the same store."""
    store, output = MemoryPersistence(), tmp_path_factory.mktemp("restarted")
    first = generate_commerce_export(TINY, output, persistence=store, max_triggers=4, commit=COMMIT)
    assert (first.complete, first.triggers_run, first.next_tick) == (False, 4, 4)
    assert not (output / COMMERCE_MANIFEST).exists()
    with pytest.raises(ExportContractError, match="not all at the cutoff"):
        write_commerce_export(CommerceOrganization(store), load_config(TINY), output, commit=COMMIT)
    second = generate_commerce_export(TINY, output, persistence=store, commit=COMMIT)
    assert (second.complete, second.triggers_run, second.next_tick) == (True, 12, 16)
    return store, output, second


def test_the_five_jobs_are_exported_at_one_cut_under_one_root_seed(continuous):
    output, result = continuous
    manifest = result.manifest
    config = load_config(TINY)
    assert result.complete and manifest["cut"]["next_tick"] == config.triggers == 16
    assert sorted(COMPONENTS) == sorted(c["component_id"] for c in manifest["components"])
    for component in manifest["components"]:
        partition = json.loads((output / component["partition"] / "manifest.json").read_text())
        assert partition["cut"]["next_tick"] == 16
        assert partition["cut"]["logical_time"] == manifest["cut"]["logical_time"]
        assert partition["export_id"] == component["export_id"]
        assert component["seed"] == config.seed(component["component_id"])
    seeds = json.loads((output / "seed-manifest.json").read_text())
    assert seeds["root_seed"] == config.root_seed
    assert {c["component_id"]: (c["seed"], c["source"]) for c in seeds["children"]} == {
        c: (config.seed(c), "derived") for c in COMPONENTS}


def test_the_manifest_records_version_commit_config_seed_and_every_file_hash(continuous):
    output, result = continuous
    manifest = json.loads((output / COMMERCE_MANIFEST).read_text())
    assert manifest == result.manifest
    config = load_config(TINY)
    assert manifest["sose"]["commit"] == COMMIT and manifest["sose"]["version"]
    assert manifest["root_seed"] == config.root_seed
    assert manifest["config_sha256"] == hashlib.sha256(config.canonical_json().encode()).hexdigest()
    assert load_config(manifest["config"]) == config
    files = _hashes(output)
    assert files.pop(COMMERCE_MANIFEST)
    assert manifest["files"] == files
    assert any(name.startswith("contracts/logistics/") and name.endswith(".odcs.yaml") for name in files)
    assert {f"bindings/{c}.bindings.json" for c in COMPONENTS} <= set(files)


def test_a_restarted_run_writes_the_files_of_a_continuous_run(continuous, restarted):
    assert _hashes(restarted[1]) == _hashes(continuous[0])


def test_running_a_finished_run_again_changes_nothing(restarted):
    store, output, finished = restarted
    before = _hashes(output)
    again = generate_commerce_export(TINY, output, persistence=store, commit=COMMIT)
    assert (again.triggers_run, again.manifest) == (0, finished.manifest)
    assert _hashes(output) == before
    # Files this run did not write are never hashed, and stale contracts are removed.
    contracts = output / "contracts" / "logistics"
    (contracts / "notes.txt").write_text("kept, not hashed\n")
    (contracts / "entity.gone.odcs.yaml").write_text("stale\n")
    assert generate_commerce_export(TINY, output, persistence=store, commit=COMMIT).manifest == finished.manifest
    assert not (contracts / "entity.gone.odcs.yaml").exists()


def test_an_output_directory_holding_another_run_is_refused(restarted):
    with pytest.raises(ExportContractError, match="another run"):
        generate_commerce_export({**TINY, "root_seed": 99}, restarted[1], commit=COMMIT)


def test_another_seed_gives_other_data(continuous, tmp_path):
    other = generate_commerce_export({**TINY, "root_seed": TINY["root_seed"] + 1}, tmp_path, commit=COMMIT)
    files = continuous[1].manifest["files"]
    changed = {name for name, digest in other.manifest["files"].items() if files.get(name) != digest}
    for entity_type in ("storefront_order", "warehouse_shipment", "logistics_route_reading",
                        "warehouse_stock_movement"):
        assert any(name.endswith(f"/entity.{entity_type}.jsonl") for name in changed), entity_type


def test_every_cross_domain_reference_resolves_in_the_exported_files(continuous):
    output, result = continuous
    assert verify_commerce_export(output) == result.manifest
    report = json.loads((output / "references.json").read_text())
    assert report["dangling"] == 0 == result.manifest["references"]["dangling"]
    chain = ("warehouse_storefront_order.storefront_order_id", "warehouse_shipment.order_id",
             "logistics_delivery.warehouse_shipment_id", "warehouse_stock_pick.warehouse_shipment_id",
             "warehouse_stock_movement.cause_id", "p2p_purchase_order.replenishment_id",
             "received p2p_purchase_order booked by the network", "storefront_order_contact.order_id",
             "storefront_order_contact.contact_id", "storefront_return_line.line",
             "logistics_route_reading.delivery_id", "warehouse_storefront_order.shipment_ids",
             "warehouse_replenishment bought by p2p", "released storefront_order reached fulfillment")
    for rule in chain:
        assert report["rules"][rule]["checked"] > 0, rule
    assert set(report["known_limitations"]) == {
        "short_pick_not_fed_back", "storefront_delivered_before_carrier", "reordered_in_the_last_tick",
        "released_in_the_last_tick"}
    assert report["known_limitations"]["short_pick_not_fed_back"]["issue"] == 1054
    # A back-ordered shipment still waiting at the cut is exported with the order that names it.
    rows = load_entities(output / c["partition"] for c in result.manifest["components"])
    shipments = {row["entity_id"]: row for row in rows["warehouse_shipment"]}
    waiting = [shipments[sid] for row in rows["warehouse_storefront_order"]
               if row["state"] == "partially_shipped" for sid in row["shipment_ids"]]
    assert any(shipment["state"] == "planned" for shipment in waiting)
    # #1058: the tiny run's held-up legs export problems on the way, and none is dangling.
    exceptions = [row for row in rows["logistics_route_reading"] if row["kind"] == "exception"]
    assert exceptions and all(row["reason"] for row in exceptions)
    assert report["rules"]["logistics_route_reading.delivery_id"]["dangling"] == []
    # #1059: some problems reached another shipment; every cause resolves and is earlier.
    readings = {row["entity_id"]: row for row in rows["logistics_route_reading"]}
    assert any(readings[row["causation_id"]]["delivery_id"] != row["delivery_id"]
               for row in readings.values() if row["causation_id"] in readings)
    for rule in ("logistics_route_reading.causation_id", "logistics_route_reading.causation_id earlier"):
        assert report["rules"][rule]["checked"] == len(readings) and not report["rules"][rule]["dangling"]
    # #1060: some readings were recorded at least half an hour after they were observed.
    (partition,) = [c["partition"] for c in result.manifest["components"] if c["component_id"] == "logistics"]
    entries = (output / partition / "state_entry.logistics_route_reading.jsonl").read_text().splitlines()
    recorded = {row["entity_id"]: row["entered_at"] for row in map(json.loads, entries) if row["state"] == "recorded"}
    assert set(recorded) == set(readings)
    lags = [datetime.fromisoformat(recorded[rid]) - datetime.fromisoformat(row["observed_at"])
            for rid, row in readings.items()]
    assert min(lags) >= timedelta(0) and max(lags) >= timedelta(minutes=30)


def test_a_tampered_file_fails_the_verification(continuous, tmp_path):
    copy = tmp_path / "copy"
    shutil.copytree(continuous[0], copy)
    (copy / "references.json").write_text("{}\n")
    with pytest.raises(ExportContractError, match="does not match"):
        verify_commerce_export(copy)
    (copy / COMMERCE_MANIFEST).write_text(json.dumps({"kind": "other"}))
    with pytest.raises(ExportContractError, match="not a commerce export"):
        verify_commerce_export(copy)


def test_a_dangling_reference_writes_the_report_but_no_manifest(restarted, tmp_path, monkeypatch):
    store = restarted[0]
    real = manifest_module.check_references

    def dangling(rows, **kwargs):
        return {**real(rows, **kwargs), "dangling": 1}

    monkeypatch.setattr(manifest_module, "check_references", dangling)
    with pytest.raises(DanglingReferenceError, match="1 cross-domain references"):
        write_commerce_export(CommerceOrganization(store), load_config(TINY), tmp_path, commit=COMMIT)
    assert (tmp_path / "references.json").is_file()
    assert not (tmp_path / COMMERCE_MANIFEST).exists()


def test_a_store_of_another_run_is_refused(restarted, tmp_path):
    store = restarted[0]
    with pytest.raises(ValueError, match="another seed"):
        generate_commerce_export({**TINY, "root_seed": 1}, tmp_path, persistence=store)
    with pytest.raises(ValueError, match="past the cutoff"):
        generate_commerce_export({**TINY, "cutoff": "PT5H"}, tmp_path, persistence=store)
    with pytest.raises(ValueError, match="must not be negative"):
        generate_commerce_export(TINY, tmp_path, persistence=store, max_triggers=-1)
