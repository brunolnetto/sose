"""#1031: one ODCS v3 contract per exported dataset, derived from manifest + bindings.

The committed example is rebuilt byte for byte from the v1 export fixtures and
their bindings; every contract validates offline against the vendored official
ODCS JSON Schema; schema, nullability and keys come from the manifest and
semantics from the bindings; and a contract that drifts from either is refused.
"""
from __future__ import annotations

import copy
import functools
import hashlib
import json
from pathlib import Path

import jsonschema
import pytest
import yaml

from sose.export import (
    ODCS_API_VERSION,
    Column,
    ExportContractError,
    build_contracts,
    check_contracts,
    parse_manifest,
)
from sose.export.bindings import build_bindings
from sose.export.contracts import _logical, contract_file, to_yaml
from tests.unit.sose.export.test_dataset_bindings import DECLARED

ROOT = Path(__file__).parents[4]
DOCS = ROOT / "docs/architecture/examples"
EXPORT = DOCS / "canonical-export/v1"
BINDINGS = DOCS / "dataset-bindings/v1/bindings.json"
EXAMPLE = DOCS / "odcs-contracts/v1"
ODCS = ROOT / "tests/fixtures/odcs/v3.2.0"
ODCS_SCHEMA = ODCS / "odcs-json-schema-v3.2.0.json"
ODCS_SHA256 = "edb41f33ec46e84780e99872ab2bd67f074959d2bf3e9c9fc54e61f8982b0d93"


def _published():
    raw = (EXPORT / "manifest.json").read_bytes()
    manifest = parse_manifest(json.loads(raw))
    return raw, manifest, {entry.path: (EXPORT / entry.path).read_bytes()
                           for entry in manifest.datasets}


def _bindings():
    return json.loads(BINDINGS.read_text("utf-8"))


def _contracts():
    return build_contracts(_published()[1], _bindings())


@functools.cache
def _validator():
    schema = json.loads(ODCS_SCHEMA.read_text("utf-8"))
    jsonschema.Draft201909Validator.check_schema(schema)
    return jsonschema.Draft201909Validator(schema)


def assert_valid_odcs(contract):
    errors = sorted(_validator().iter_errors(contract), key=lambda error: list(error.path))
    assert not errors, [f"{list(e.path)}: {e.message}" for e in errors]


def test_the_example_is_rebuilt_byte_for_byte_from_the_export_fixtures():
    contracts = _contracts()
    assert sorted(p.name for p in EXAMPLE.iterdir()) == sorted(map(contract_file, contracts))
    for name, contract in contracts.items():
        assert to_yaml(contract) == (EXAMPLE / contract_file(name)).read_bytes()
    committed = {name: yaml.safe_load((EXAMPLE / contract_file(name)).read_text("utf-8"))
                 for name in contracts}
    raw, manifest, files = _published()
    assert check_contracts(committed, _bindings(), raw, files) == manifest


def test_the_vendored_odcs_schema_is_the_pinned_official_file():
    assert hashlib.sha256(ODCS_SCHEMA.read_bytes()).hexdigest() == ODCS_SHA256
    assert "Apache License" in (ODCS / "LICENSE").read_text("utf-8")
    schema = json.loads(ODCS_SCHEMA.read_text("utf-8"))
    assert ODCS_API_VERSION == schema["properties"]["apiVersion"]["default"]


def test_every_fixture_contract_validates_against_the_odcs_schema():
    contracts = _contracts()
    assert list(contracts) == [entry.schema.name for entry in _published()[1].datasets]
    for contract in contracts.values():
        assert (contract["apiVersion"], contract["kind"]) == (ODCS_API_VERSION, "DataContract")
        assert_valid_odcs(contract)


@pytest.mark.parametrize("change", [
    lambda c: c.pop("id"),
    lambda c: c.update(unknown=True),
    lambda c: c["schema"][0]["properties"][0].update(logicalType="uuid"),
    lambda c: c["schema"][0]["properties"][0]["customProperties"][0].pop("value"),
])
def test_the_odcs_schema_check_is_not_vacuous(change):
    contract = copy.deepcopy(_contracts()["job_trigger"])
    change(contract)
    assert list(_validator().iter_errors(contract))


def _custom(item):
    return {custom["property"]: custom["value"] for custom in item["customProperties"]}


def test_schema_comes_from_the_manifest_and_meaning_from_the_bindings():
    _, manifest, _ = _published()
    contracts = _contracts()
    bindings = {dataset["name"]: dataset for dataset in _bindings()["datasets"]}
    for entry in manifest.datasets:
        contract = contracts[entry.schema.name]
        (obj,) = contract["schema"]
        assert (contract["id"], contract["version"]) == (entry.dataset_id,
                                                         entry.schema.schema_version)
        assert (obj["physicalName"], _custom(obj)["rowKey"]) == (entry.path,
                                                                 list(entry.schema.row_key))
        keys = {p["name"]: p["primaryKeyPosition"] for p in obj["properties"] if "primaryKey" in p}
        assert keys == {name: index + 1 for index, name in enumerate(entry.schema.row_key)}
        for prop, column, binding in zip(obj["properties"], entry.schema.columns,
                                         bindings[entry.schema.name]["bindings"], strict=True):
            custom = _custom(prop)
            assert (prop["name"], prop["physicalType"], prop["required"]) == (
                column.name, column.type, not column.nullable)
            assert (custom["semanticId"], custom["valueKind"], custom["fidelity"]) == (
                binding["semantic_id"], binding["value_kind"], binding["fidelity"])
            assert custom["consumable"] is (binding["fidelity"] != "missing")
            assert prop["tags"] == [f"fidelity:{binding['fidelity']}"]
            assert custom.get("attribute") == binding["attribute"]
            assert prop["description"] == binding["meaning"]
    top = _custom(contracts["job_trigger"])
    assert (top["exportId"], top["manifestSha256"]) == (
        manifest.export_id, _bindings()["export"]["manifest_sha256"])


def test_assumed_attributes_carry_their_note():
    entity = _contracts()["entity.tutorial_workload_job"]["schema"][0]["properties"]
    notes = {p["name"]: _custom(p).get("fidelityNote") for p in entity}
    fidelities = {p["name"]: _custom(p)["fidelity"] for p in entity}
    assert all((fidelities[name] == "exact") == (note is None) for name, note in notes.items())


def test_logical_types():
    def logical(kind):
        return _logical(Column("c", kind, True, "authoritative", "entity.attributes"))
    assert logical("timestamp") == {"logicalType": "timestamp",
                                    "logicalTypeOptions": {"timezone": True}}
    assert logical("integer") == {"logicalType": "integer"}
    # ``json`` holds an object or an array: ODCS has no union, so no logical type.
    assert logical("json") == {}


# Drift: the check rebuilds every contract and refuses any disagreement.


def _republished(change_manifest):
    """The fixture export with a changed manifest, and its regenerated bindings."""
    raw, _, files = _published()
    data = json.loads(raw)
    change_manifest(data)
    raw = (json.dumps(data, indent=2) + "\n").encode("utf-8")
    manifest = parse_manifest(data)
    bindings = build_bindings(manifest, manifest_sha256=hashlib.sha256(raw).hexdigest(),
                              declared=DECLARED)
    return raw, files, json.loads(json.dumps(bindings)), manifest


def _set_source(data):
    data["datasets"][2]["columns"][2]["source"] = "job.trigger_history"


def test_a_manifest_column_changed_without_regenerating_the_contracts_fails_the_check():
    stale = _contracts()
    raw, files, bindings, manifest = _republished(_set_source)
    with pytest.raises(ExportContractError, match="disagrees with the export"):
        check_contracts(stale, bindings, raw, files)
    fresh = build_contracts(manifest, bindings)
    assert check_contracts(fresh, bindings, raw, files) == manifest
    for name, contract in stale.items():
        contract["customProperties"] = fresh[name]["customProperties"]
    stale["job_trigger"]["schema"][0]["customProperties"] = \
        fresh["job_trigger"]["schema"][0]["customProperties"]
    with pytest.raises(ExportContractError, match=r"properties\[2\]\.customProperties"):
        check_contracts(stale, bindings, raw, files)


@pytest.mark.parametrize(("change", "where"), [
    (lambda c: c["job_trigger"]["schema"][0]["properties"][3].update(required=False),
     r"job_trigger .*properties\[3\]\.required"),
    (lambda c: c["job_trigger"].update(apiVersion="v3.0.2"), r"\$\.apiVersion"),
    (lambda c: c.pop("job_trigger"), "do not match the datasets"),
    (lambda c: c.update(extra={}), "do not match the datasets"),
])
def test_a_tampered_contract_set_is_refused(change, where):
    raw, _, files = _published()
    contracts = _contracts()
    change(contracts)
    with pytest.raises(ExportContractError, match=where):
        check_contracts(contracts, _bindings(), raw, files)


def test_the_bindings_are_checked_against_the_export_first():
    raw, _, files = _published()
    bindings = _bindings()
    bindings["datasets"][0]["bindings"][2]["fidelity"] = "assumed"
    with pytest.raises(ExportContractError, match="bindings disagree"):
        check_contracts(_contracts(), bindings, raw, files)


def _rename_dataset(bindings):
    bindings["datasets"][0]["dataset_id"] = "another"


def _retype_column(bindings):
    bindings["datasets"][2]["bindings"][2]["type"] = "number"


@pytest.mark.parametrize(("change", "message"), [
    (lambda b: b["export"].update(export_id="another"), "another export"),
    (lambda b: b["datasets"].pop(), "different datasets"),
    (_rename_dataset, "another dataset"),
    (_retype_column, "disagree with the manifest columns"),
    (lambda b: b.pop("time_basis"), "malformed bindings"),
    (lambda b: b["datasets"][0]["bindings"][0].pop("meaning"), "malformed bindings"),
])
def test_bindings_that_do_not_describe_the_manifest_are_refused(change, message):
    bindings = _bindings()
    change(bindings)
    with pytest.raises(ExportContractError, match=message):
        build_contracts(_published()[1], bindings)


@pytest.mark.parametrize(("change", "where"), [
    # ``1 == True`` in Python, but ODCS wants a boolean: the check is type-strict.
    (lambda c: c["schema"][0]["properties"][3].update(required=1),
     r"properties\[3\]\.required"),
    (lambda c: c.update(foo="bar"), r"\$\.foo"),
    # An extra key is refused even when its value is null.
    (lambda c: c.update(foo=None), r"\$\.foo"),
    (lambda c: c["schema"][0]["properties"][0].update(unique=None),
     r"properties\[0\]\.unique"),
])
def test_the_check_is_exact_and_type_strict(change, where):
    raw, _, files = _published()
    contracts = json.loads(json.dumps(_contracts()))
    change(contracts["job_trigger"])
    with pytest.raises(ExportContractError, match=where):
        check_contracts(contracts, _bindings(), raw, files)
