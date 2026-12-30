"""#1029: the commerce run's configuration, referential check, commit and command line."""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

import sose
from sose.cli import run_cli
from sose.examples.commerce_run import (
    PROFILES,
    SMALL_PROFILE,
    CommerceRunConfig,
    DanglingReferenceError,
    LastTick,
    check_references,
    load_config,
    source_commit,
)
from sose.examples.commerce_run import manifest as manifest_module
from sose.examples.commerce_run.manifest import claim_output
from sose.export import ExportContractError
from tests.support.commerce_run import SMALL, TINY


def test_the_small_profile_is_a_day_of_hourly_ticks():
    config = load_config(SMALL_PROFILE)
    assert PROFILES["small"] == SMALL_PROFILE
    assert config.triggers == 24 and config == load_config(SMALL)


def test_every_component_seed_is_derived_from_the_root_seed():
    config = load_config(TINY)
    kwargs = config.initialize_kwargs()
    seeds = {name: kwargs[name]["random_seed"] for name in
             ("storefront_config", "fulfillment_config", "p2p_config", "management_config", "logistics_config")}
    assert len(set(seeds.values())) == 5
    assert kwargs["storefront_config"]["random_seed"] == config.seed("storefront")
    assert config.seed("p2p") != load_config({**TINY, "root_seed": 1}).seed("p2p")


@pytest.mark.parametrize(("change", "message"), [
    ({"logistics": {"random_seed": 3}}, "logistics.random_seed is derived"),
    ({"p2p": {"tick_step": "PT1H"}}, "takes the storefront's tick grid"),
    ({"workload": {**TINY["workload"], "seed": 3}}, "workload.seed"),
    ({"cutoff": "PT95M"}, "not a whole number of storefront ticks"),
])
def test_a_configuration_with_a_second_seed_grid_or_partial_tick_is_refused(change, message):
    with pytest.raises(ValueError, match=message):
        CommerceRunConfig.model_validate({**TINY, **change})


def test_a_configuration_loads_from_toml_or_json_only(tmp_path):
    path = tmp_path / "commerce.json"
    path.write_text(json.dumps(TINY))
    assert load_config(path) == load_config(TINY) == load_config(load_config(TINY))
    with pytest.raises(ValueError, match="is a .toml or .json file"):
        load_config(tmp_path / "commerce.yaml")


def _rows():
    order = {"entity_id": "o1", "state": "delivered", "units": 2, "account_id": None,
             "lines": [["tee", 2, 2500]]}
    shipment = {"entity_id": "s1", "order_id": "w1", "storefront_order_id": "o1", "state": "shipped",
                "items": [{"line": 0, "sku": "tee", "quantity": 2}]}
    return {
        "storefront_order": [order],
        "warehouse_storefront_order": [{"entity_id": "w1", "storefront_order_id": "o1",
                                        "shipment_ids": ["s1"]}],
        "warehouse_shipment": [shipment],
        "logistics_delivery": [{"entity_id": "d1", "warehouse_shipment_id": "s1", "storefront_order_id": "o1",
                                "state": "in_transit", "units": 2, "items": shipment["items"],
                                "message_id": "hand-over-s1"}],
        "logistics_route_reading": [
            {"entity_id": "r1", "delivery_id": "d1", "sequence": 1, "causation_id": "hand-over-s1",
             "kind": "picked_up", "observed_at": "2027-06-07T09:00:00+00:00"},
            {"entity_id": "r2", "delivery_id": "d1", "sequence": 2, "causation_id": "r1",
             "kind": "hub_arrival", "observed_at": "2027-06-07T10:00:00+00:00"}],
        "warehouse_stock_pick": [{"entity_id": "p1", "warehouse_shipment_id": "s1", "storefront_order_id": "o1",
                                  "units_short": 1, "lines": shipment["items"]}],
        "warehouse_stock_movement": [{"entity_id": "m1", "position_id": "x1", "kind": "adjustment",
                                      "cause_type": None, "cause_id": None}],
        "warehouse_stock_position": [{"entity_id": "x1"}],
    }


def test_known_limitations_are_counted_and_never_fail_the_check():
    rows = _rows()
    rows["warehouse_shipment"].append({**rows["warehouse_shipment"][0], "entity_id": "s3", "state": "planned"})
    rows["warehouse_storefront_order"][0]["shipment_ids"].append("s3")
    rows["logistics_delivery"].append({**rows["logistics_delivery"][0], "entity_id": "d0", "state": "delivered",
                                       "units": 1})
    rows["logistics_route_reading"].append({**rows["logistics_route_reading"][0], "entity_id": "r0",
                                            "delivery_id": "d0", "kind": "delivered"})
    report = check_references(rows)
    assert report["dangling"] == 0 and report["checked"] > 0
    limits = report["known_limitations"]
    assert limits["short_pick_not_fed_back"] == {"issue": 1054, "count": 1, "ids": ["p1"]}
    assert limits["storefront_delivered_before_carrier"]["ids"] == ["o1"]
    assert limits["released_in_the_last_tick"] == {"count": 0, "ids": [], "window": None}


LAST = LastTick(start=datetime(2027, 6, 7, 16, tzinfo=UTC), cut=datetime(2027, 6, 7, 17, tzinfo=UTC))


@pytest.mark.parametrize(("instant", "waits"), [
    ("2027-06-07T17:00:00+00:00", True), ("2027-06-07T16:30:00+00:00", True),
    ("2027-06-07T16:00:00+00:00", False), ("2027-06-07T09:00:00+00:00", False)])
def test_only_a_reorder_or_release_of_the_last_tick_may_wait_for_its_consumer(instant, waits):
    rows = _rows()
    rows["storefront_order"].append({"entity_id": "o9", "state": "released", "updated_at": instant, "units": 1,
                                     "account_id": None, "lines": [["mug", 1, 1200]]})
    rows["warehouse_replenishment"] = [{"entity_id": "r1", "position_id": "x1", "ordered_at": instant}]
    report = check_references(rows, last_tick=LAST, strict=False)
    limits = report["known_limitations"]
    assert (limits["reordered_in_the_last_tick"]["ids"] == ["r1"]) is waits
    assert (limits["released_in_the_last_tick"]["ids"] == ["o9"]) is waits
    assert limits["released_in_the_last_tick"]["window"] == [LAST.start.isoformat(), LAST.cut.isoformat()]
    assert report["dangling"] == (0 if waits else 2)
    if not waits:
        assert report["rules"]["warehouse_replenishment bought by p2p"]["dangling"] == ["r1"]
        assert report["rules"]["released storefront_order reached fulfillment"]["dangling"] == ["o9"]
    # Without the cut's last tick nothing may wait.
    assert check_references(rows, strict=False)["dangling"] == 2


@pytest.mark.parametrize(("reading", "change", "rule"), [
    (1, {"causation_id": "r9"}, "logistics_route_reading.causation_id"),
    (1, {"observed_at": "2027-06-07T09:00:00+00:00"}, "logistics_route_reading.causation_id earlier"),
    (0, {"sequence": 2}, "logistics_route_reading.causation_id earlier"),
])
def test_a_reading_cause_that_is_missing_or_not_earlier_fails_the_check(reading, change, rule):
    rows = _rows()
    rows["logistics_route_reading"][reading].update(change)
    report = check_references(rows, strict=False)
    assert report["rules"][rule]["dangling"] == [rows["logistics_route_reading"][reading]["entity_id"]]


@pytest.mark.parametrize(("entity_type", "change", "rule"), [
    ("logistics_delivery", {"warehouse_shipment_id": "missing"}, "logistics_delivery.warehouse_shipment_id"),
    ("warehouse_shipment", {"items": [{"line": 1, "sku": "tee", "quantity": 1}]}, "warehouse_shipment.items"),
    ("warehouse_stock_pick", {"storefront_order_id": "o2"}, "warehouse_stock_pick.storefront_order_id"),
    ("warehouse_stock_movement", {"cause_id": "x"}, "warehouse_stock_movement.cause_id"),
    ("warehouse_shipment", {"state": "shipped", "entity_id": "s9"}, "shipped warehouse_shipment reached"),
    ("warehouse_storefront_order", {"shipment_ids": ["s1", "s2"]}, "warehouse_storefront_order.shipment_ids"),
    ("logistics_delivery", {"state": "delivered"}, "delivered logistics_delivery has its delivered reading"),
])
def test_a_dangling_reference_fails_the_check(entity_type, change, rule):
    rows = _rows()
    rows[entity_type] = [{**rows[entity_type][0], **change}]
    with pytest.raises(DanglingReferenceError, match=rule.split(" ")[0]):
        check_references(rows)
    report = check_references(rows, strict=False)
    assert report["dangling"] >= 1
    assert any(rule in name and entry["dangling"] for name, entry in report["rules"].items())


def test_the_commit_is_read_from_the_sose_checkout_only(monkeypatch):
    package = Path(sose.__file__).resolve().parent
    commit = source_commit()
    assert commit is None or len(commit.removesuffix("+dirty")) == 40

    def fake(top: str, status: str = "", error: Exception | None = None):
        def run(args, **_kwargs):
            if error is not None:
                raise error
            stdout = status if args[1] == "status" else f"{top}\n{'a' * 40}\n"
            return subprocess.CompletedProcess(args, 0, stdout=stdout)
        return run

    checkout = str(package.parent.parent)
    monkeypatch.setattr(manifest_module.subprocess, "run", fake(checkout))
    assert source_commit() == "a" * 40
    monkeypatch.setattr(manifest_module.subprocess, "run", fake(checkout, " M src/sose/api.py\n"))
    assert source_commit() == "a" * 40 + "+dirty"
    monkeypatch.setattr(manifest_module.subprocess, "run", fake("/elsewhere"))
    assert source_commit() is None
    monkeypatch.setattr(manifest_module.subprocess, "run", fake(checkout, error=OSError("no git")))
    assert source_commit() is None


def test_an_output_directory_of_another_run_is_refused(tmp_path):
    config = load_config(TINY)
    marker = claim_output(tmp_path / "out", config)
    assert claim_output(tmp_path / "out", config) == marker
    with pytest.raises(ExportContractError, match="another run"):
        claim_output(tmp_path / "out", load_config({**TINY, "root_seed": 7}))
    with pytest.raises(ExportContractError, match="another run"):
        claim_output(tmp_path / "out", load_config({**TINY, "cutoff": "PT4H"}))
    (tmp_path / "other").mkdir()
    (tmp_path / "other" / "stray.txt").write_text("x")
    with pytest.raises(ExportContractError, match="another run"):
        claim_output(tmp_path / "other", config)


def test_the_command_runs_part_of_a_durable_run(tmp_path, capsys):
    config = tmp_path / "commerce.json"
    config.write_text(json.dumps(TINY))
    argv = ["commerce-export", "--config", str(config), "--output", str(tmp_path / "out"),
            "--state", str(tmp_path / "run.sqlite3"), "--max-triggers", "1"]
    assert run_cli(argv) == 0
    printed = json.loads(capsys.readouterr().out)
    assert (printed["complete"], printed["triggers_run"], printed["next_tick"]) == (False, 1, 1)
    assert run_cli(argv) == 0
    assert json.loads(capsys.readouterr().out)["next_tick"] == 2


def test_the_command_initializes_a_bundled_profile_in_memory(tmp_path, capsys):
    argv = ["commerce-export", "--profile", "small", "--output", str(tmp_path), "--max-triggers", "0"]
    assert run_cli(argv) == 0
    printed = json.loads(capsys.readouterr().out)
    assert (printed["complete"], printed["triggers_run"], printed["cut"]) == (False, 0, None)
