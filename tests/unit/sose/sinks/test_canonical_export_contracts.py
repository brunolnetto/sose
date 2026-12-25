"""#1031: ODCS contracts over real export output, their files and their CLI.

A missing-fidelity column is marked so a consumer can refuse it; the contract
files are written outside the partition, read back and checked; a stale,
extra or tampered contract file is refused, by the API and by the CLI.
"""
from __future__ import annotations

import json

import pytest
import yaml

from sose.cli import run_cli
from sose.export import ExportContractError
from sose.sinks.canonical_export import (
    check_published_contracts,
    partition_bindings,
    partition_contracts,
    write_bindings,
    write_contracts,
)
from tests.unit.sose.export.test_odcs_contracts import assert_valid_odcs
from tests.unit.sose.sinks.test_canonical_export_bindings import _export


def _custom(item):
    return {custom["property"]: custom["value"] for custom in item["customProperties"]}


def test_a_missing_column_is_marked_so_a_consumer_can_refuse_it(tmp_path):
    path = _export(tmp_path)
    contracts = partition_contracts(path, partition_bindings(path))
    (interval,) = [c for c in contracts.values()
                   if _custom(c["schema"][0])["kind"] == "resource_interval"]
    assert_valid_odcs(interval)
    properties = {p["name"]: p for p in interval["schema"][0]["properties"]}
    end = properties["interval_end"]
    assert (_custom(end)["fidelity"], _custom(end)["consumable"]) == ("missing", False)
    assert end["tags"] == ["fidelity:missing"] and end["required"] is False
    assert _custom(end)["fidelityNote"]
    assert "interval_end" in interval["description"]["limitations"]
    start = properties["interval_start"]
    assert (_custom(start)["fidelity"], _custom(start)["consumable"]) == ("assumed", True)
    assert all(_custom(p)["consumable"] for c in contracts.values()
               for p in c["schema"][0]["properties"] if p["name"] != "interval_end")


def _published(tmp_path):
    path = _export(tmp_path)
    bindings = tmp_path / "bindings.json"
    write_bindings(path, bindings)
    return path, bindings, tmp_path / "contracts"


def test_contract_files_round_trip_and_leave_the_partition_unchanged(tmp_path):
    path, bindings, output = _published(tmp_path)
    before = {p.name: p.read_bytes() for p in path.iterdir()}
    contracts = write_contracts(path, output, bindings)
    assert {p.name: p.read_bytes() for p in path.iterdir()} == before
    assert sorted(p.name for p in output.iterdir()) == sorted(f"{n}.odcs.yaml" for n in contracts)
    manifest = check_published_contracts(output, bindings, path)
    assert manifest.export_id == _custom(contracts["job_trigger"])["exportId"]
    for contract in contracts.values():
        assert_valid_odcs(contract)


def test_a_stale_or_extra_contract_file_is_refused(tmp_path):
    path, bindings, output = _published(tmp_path)
    write_contracts(path, output, bindings)
    target = output / "job_trigger.odcs.yaml"
    contract = yaml.safe_load(target.read_text("utf-8"))
    contract["version"] = "1.1"
    target.write_text(yaml.safe_dump(contract), "utf-8")
    with pytest.raises(ExportContractError, match=r"job_trigger .*\$\.version"):
        check_published_contracts(output, bindings, path)
    write_contracts(path, output, bindings)
    (output / "job_trigger.odcs.yaml").rename(output / "old.odcs.yaml")
    with pytest.raises(ExportContractError, match="do not match the datasets"):
        check_published_contracts(output, bindings, path)


def test_rewriting_removes_stale_contract_files_only(tmp_path):
    path, bindings, output = _published(tmp_path)
    output.mkdir()
    (output / "entity.renamed.odcs.yaml").write_text("stale", "utf-8")
    (output / "notes.yaml").write_text("kept", "utf-8")
    contracts = write_contracts(path, output, bindings)
    assert sorted(p.name for p in output.iterdir()) == sorted(
        [*(f"{name}.odcs.yaml" for name in contracts), "notes.yaml"])
    assert check_published_contracts(output, bindings, path)


def test_a_missing_contract_directory_is_refused(tmp_path):
    path, bindings, output = _published(tmp_path)
    with pytest.raises(ExportContractError, match="not a directory of contracts"):
        check_published_contracts(output, bindings, path)


def test_cli_writes_and_checks_contracts(tmp_path, capsys):
    path, bindings, output = _published(tmp_path)
    assert run_cli(["write-contracts", "--bindings", str(bindings), "--export", str(path),
                    "--output", str(output)]) == 0
    written = json.loads(capsys.readouterr().out)
    assert sorted(written["datasets"]) == sorted(p.name.removesuffix(".odcs.yaml")
                                                 for p in output.iterdir())
    arguments = ["check-contracts", "--contracts", str(output), "--bindings", str(bindings),
                 "--export", str(path)]
    assert run_cli(arguments) == 0
    assert json.loads(capsys.readouterr().out)["valid"] is True
    (output / "job_trigger.odcs.yaml").unlink()
    assert run_cli(arguments) == 2
