"""#1032: the semantic registry is declarative data checked by its JSON Schema.

Every kind file and the gaps file of ``sose/export/registry`` validate against
their schema, whose enumerations are the module's ``VALUE_KINDS`` and
``FIDELITIES``. An unknown value kind or fidelity, an unexplained fidelity or an
unknown key fails here, in the tests, not at import. The loader reads the same
files the wheel ships.
"""
from __future__ import annotations

import copy
import json
import shutil
from importlib.resources import files
from pathlib import Path

import jsonschema
import pytest

from sose.export import ExportContractError
from sose.export.semantics import (
    FIDELITIES,
    GAPS,
    MONEY_COLUMNS,
    SEMANTICS,
    TRACKING,
    VALUE_KINDS,
    load_registry,
)

REGISTRY = Path(str(files("sose.export").joinpath("registry")))
KIND_FILES = sorted(REGISTRY.glob("*.v*.json"))


def _validator(name: str) -> jsonschema.Draft202012Validator:
    schema = json.loads((REGISTRY / name).read_text("utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    return jsonschema.Draft202012Validator(schema)


def _errors(name: str, document: dict) -> list[str]:
    return [error.message for error in _validator(name).iter_errors(document)]


def _load(path: Path) -> dict:
    return json.loads(path.read_text("utf-8"))


def test_one_file_per_kind_and_major_and_each_validates():
    assert {(path.name.split(".")[0], int(path.name.split(".")[1][1:])) for path in KIND_FILES} \
        == set(SEMANTICS)
    for path in KIND_FILES:
        assert _errors("kind.schema.json", _load(path)) == [], path.name
    assert _errors("gaps.schema.json", _load(REGISTRY / "gaps.json")) == []


def test_the_schema_enumerations_are_the_module_vocabulary():
    column = _load(REGISTRY / "kind.schema.json")["$defs"]["column"]["properties"]
    assert set(column["value_kind"]["enum"]) == set(VALUE_KINDS)
    assert set(column["fidelity"]["enum"]) == FIDELITIES


@pytest.mark.parametrize(("field", "value"), [
    ("value_kind", "money"), ("fidelity", "approximate"), ("unit", "EUR")])
def test_an_unknown_value_kind_fidelity_or_key_fails_the_schema(field, value):
    document = _load(REGISTRY / "job_trigger.v1.json")
    document["columns"]["run_id"][field] = value
    assert _errors("kind.schema.json", document)


def test_a_non_exact_binding_without_a_note_fails_the_schema():
    document = _load(REGISTRY / "resource_interval.v1.json")
    del document["columns"]["interval_end"]["note"]
    assert _errors("kind.schema.json", document)


def test_a_proxy_column_without_its_note_fails_the_gaps_schema():
    document = _load(REGISTRY / "gaps.json")
    broken = copy.deepcopy(document)
    del broken["gaps"][0]["proxy_note"]
    assert _errors("gaps.schema.json", broken)
    broken = copy.deepcopy(document)
    broken["gaps"][0]["fidelity"] = "proxy"
    assert _errors("gaps.schema.json", broken)


def test_a_semantic_id_keeps_one_value_kind_across_kinds():
    kinds: dict[str, set[str]] = {}
    for semantics in SEMANTICS.values():
        for column in semantics.columns.values():
            kinds.setdefault(column.semantic_id, set()).add(column.value_kind)
    assert {name: found for name, found in kinds.items() if len(found) > 1} == {}


def test_money_columns_and_gaps_come_from_the_files():
    assert MONEY_COLUMNS == {("posting_entry", "amount_minor"): ("currency", "currency_exponent")}
    assert [gap.semantic_id for gap in GAPS] == [
        gap["semantic_id"] for gap in _load(REGISTRY / "gaps.json")["gaps"]]
    assert TRACKING == "#838"


def test_a_registry_directory_loads_and_a_misnamed_file_is_refused(tmp_path):
    shutil.copytree(REGISTRY, tmp_path, dirs_exist_ok=True)
    assert load_registry(tmp_path) == (SEMANTICS, MONEY_COLUMNS, GAPS, TRACKING)
    (tmp_path / "entity.v1.json").rename(tmp_path / "entity.v2.json")
    with pytest.raises(ExportContractError, match=r"entity.v2.json: holds entity v1"):
        load_registry(tmp_path)


def test_an_unknown_value_kind_reaching_the_loader_is_still_refused(tmp_path):
    shutil.copytree(REGISTRY, tmp_path, dirs_exist_ok=True)
    document = _load(tmp_path / "job_trigger.v1.json")
    document["columns"]["run_id"]["value_kind"] = "money"
    (tmp_path / "job_trigger.v1.json").write_text(json.dumps(document), "utf-8")
    with pytest.raises(ExportContractError, match="unknown value kind"):
        load_registry(tmp_path)
