"""#753: the dataset bindings manifest, its semantic registry and its check.

The committed example is rebuilt from the v1 export fixtures, and every
tampering of the document (a rebinding, a fidelity upgrade, a dropped dataset,
binding or gap, a stale manifest hash, a false domain declaration) is refused.
"""
from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import replace
from pathlib import Path

import pytest

from sose.examples.catalog import builtin_catalog
from sose.export import AttributeColumn, ExportContractError, parse_manifest
from sose.export.bindings import (
    _first_difference,
    build_bindings,
    check_bindings,
    schema_sha256,
    to_json,
)
from sose.export.semantics import (
    GAPS,
    SEMANTICS,
    VALUE_KINDS,
    ColumnSemantics,
    compatible,
    kind_semantics,
)

DOCS = Path(__file__).parents[4] / "docs/architecture/examples"
EXPORT = DOCS / "canonical-export/v1"
EXAMPLE = DOCS / "dataset-bindings/v1/bindings.json"
DECLARED = builtin_catalog().get("tutorial_job").export_attributes


def _published():
    raw = (EXPORT / "manifest.json").read_bytes()
    manifest = parse_manifest(json.loads(raw))
    return raw, manifest, {entry.path: (EXPORT / entry.path).read_bytes()
                           for entry in manifest.datasets}


def _document():
    return json.loads(EXAMPLE.read_text("utf-8"))


def test_the_example_is_rebuilt_byte_for_byte_from_the_export_fixtures():
    raw, manifest, files = _published()
    document = build_bindings(manifest, manifest_sha256=hashlib.sha256(raw).hexdigest(),
                              declared=DECLARED)
    assert to_json(document) == EXAMPLE.read_bytes()
    assert check_bindings(_document(), raw, files) == manifest


def _binding(document, dataset, column):
    found = next(d for d in document["datasets"] if d["name"] == dataset)
    return next(b for b in found["bindings"] if b["column"] == column)


def _set(dataset, column, key, value):
    def change(document):
        _binding(document, dataset, column)[key] = value
    return change


def _set_attribute(column, key, value):
    def change(document):
        _binding(document, "entity.tutorial_workload_job", column)["attribute"][key] = value
    return change


def _drop_binding(document):
    document["datasets"][1]["bindings"].pop(4)


def _drop_dataset(document):
    document["datasets"].pop()


def _drop_gap(document):
    document["gaps"].pop(0)


def _drop_absence(document):
    document["absent_datasets"].clear()


def _stale_manifest(document):
    document["export"]["manifest_sha256"] = "0" * 64


def _schema_hash(document):
    document["datasets"][0]["schema_sha256"] = "f" * 64


def _rename_semantic(document):
    _binding(document, "state_entry.tutorial_workload_job", "entered_at")["semantic_id"] = \
        "sose.state_entry.exited_at"


def _attribute_changed(document):
    del _binding(document, "entity.tutorial_workload_job", "job_key")["attribute"]["name"]


SEP = "state_entry.tutorial_workload_job"


@pytest.mark.parametrize("change", [
    _set(SEP, "entered_at", "fidelity", "proxy"),
    _set(SEP, "entry_ordinal", "value_kind", "count"),
    _set(SEP, "entered_at", "type", "string"),
    _set(SEP, "entered_at", "meaning", "Time the case was resolved."),
    _set("entity.tutorial_workload_job", "priority", "fidelity", "exact"),
    _set_attribute("priority", "meaning_declared", True),
    _set_attribute("arrived_at", "meaning_declared", False),
    _rename_semantic, _drop_binding, _drop_dataset, _drop_gap, _drop_absence,
    _stale_manifest, _schema_hash,
], ids=lambda change: getattr(change, "__qualname__", str(change)))
def test_a_tampered_document_is_refused(change):
    raw, _, files = _published()
    document = _document()
    change(document)
    with pytest.raises(ExportContractError, match="bindings disagree"):
        check_bindings(document, raw, files)


def test_a_false_type_declaration_is_refused():
    raw, _, files = _published()
    document = _document()
    _set_attribute("priority", "type_declared", True)(document)
    with pytest.raises(ExportContractError, match="bindings disagree"):
        check_bindings(document, raw, files)  # rebuilt as exact, the document says assumed


@pytest.mark.parametrize("document", [
    [], {"contract": "sose.other", "contract_version": "1.0"},
    {"contract": "sose.dataset_bindings", "contract_version": "2.0"},
])
def test_only_a_v1_bindings_document_is_checked(document):
    raw, _, files = _published()
    with pytest.raises(ExportContractError):
        check_bindings(document, raw, files)


def test_a_malformed_attribute_is_refused():
    raw, _, files = _published()
    document = _document()
    _attribute_changed(document)
    with pytest.raises(ExportContractError, match="malformed"):
        check_bindings(document, raw, files)


def test_a_dataset_file_missing_from_the_export_is_refused():
    raw, _, files = _published()
    files.pop("job_trigger.jsonl")
    with pytest.raises(ExportContractError, match="is missing"):
        check_bindings(_document(), raw, files)


def test_a_declaration_that_disagrees_with_the_export_is_refused():
    raw, manifest, _ = _published()
    wrong = (AttributeColumn("tutorial_workload_job", "priority", "integer"),)
    with pytest.raises(ExportContractError, match="declaration disagrees"):
        build_bindings(manifest, manifest_sha256=hashlib.sha256(raw).hexdigest(), declared=wrong)


def test_the_schema_hash_follows_the_schema_only():
    _, manifest, _ = _published()
    entry = manifest.datasets[2]
    assert schema_sha256(entry) == schema_sha256(replace(entry, row_count=99, batch_id="x"))
    renamed = replace(entry.schema, columns=tuple(
        replace(c, name="ticks") if c.name == "requested_ticks" else c
        for c in entry.schema.columns))
    assert schema_sha256(replace(entry, schema=renamed)) != schema_sha256(entry)


def test_compatibility_rules():
    exact = ColumnSemantics("x", "timestamp", "m")
    missing = ColumnSemantics("x", "timestamp", "m", fidelity="missing", note="n")
    assert compatible("timestamp", "derived", False, exact) is None
    assert "never a string" in compatible("string", "derived", False, exact)
    assert "projected" in compatible("timestamp", "projected", True, exact)
    assert "nullable" in compatible("timestamp", "projected", False, missing)
    assert compatible("timestamp", "projected", True, missing) is None


@pytest.mark.parametrize(("arguments", "message"), [
    (("x", "money", "m"), "unknown value kind"),
    (("x", "timestamp", "m", "approximate"), "unknown value kind or fidelity"),
    (("x", "timestamp", "m", "proxy"), "needs a note"),
])
def test_column_semantics_refuse_unknown_kinds_and_unexplained_fidelity(arguments, message):
    with pytest.raises(ExportContractError, match=message):
        ColumnSemantics(*arguments)


def test_an_unknown_kind_or_major_has_no_semantics():
    with pytest.raises(ExportContractError, match="schema major 2"):
        kind_semantics("entity", 2)


def test_the_registry_states_every_non_exact_value_and_every_gap_proxy_exists():
    for (kind, _), semantics in SEMANTICS.items():
        assert semantics.describes and semantics.grain
        assert kind == "job_trigger" or semantics.absent_when
        for column in semantics.columns.values():
            assert column.value_kind in VALUE_KINDS
            assert column.fidelity == "exact" or column.note
    kinds = {kind for kind, _ in SEMANTICS}
    for gap in GAPS:
        assert gap.kind in kinds and gap.to_dict()["fidelity"] == "missing"
        if gap.proxy_column is not None:
            kind, column = gap.proxy_column.split(".")
            assert column in kind_semantics(kind, 1).columns
            assert gap.proxy_note


@pytest.mark.parametrize(("changes", "message"), [
    ({"meaning": ""}, "meaning must be text"),
    ({"value_kind": "ordinal"}, "does not fit a string column"),
    ({"value_kind": "money"}, "does not fit"),
])
def test_attribute_meaning_and_value_kind_are_checked(changes, message):
    with pytest.raises(ExportContractError, match=message):
        AttributeColumn("case", "key", "string", **changes)


def test_first_difference_names_the_path():
    assert _first_difference({"a": [1, 2]}, {"a": [1, 3]}) == "$.a[1]"
    assert _first_difference({"a": [1]}, {"a": [1, 2]}) == "$.a"
    assert _first_difference({"a": 1}, {"a": 1}) is None
    assert _first_difference(copy.deepcopy(_document()), _document()) is None


@pytest.mark.parametrize(("change", "where"), [
    (lambda d: d["datasets"][0]["bindings"][0].update(nullable=0), r"bindings\[0\]\.nullable"),
    (lambda d: d["datasets"][0].update(row_count=2.0), r"\.row_count"),
    (lambda d: d.update(extra=None), r"\$\.extra"),
    (lambda d: d["export"].update(extra="x"), r"\$\.export\.extra"),
])
def test_the_check_is_exact_and_type_strict(change, where):
    raw, _, files = _published()
    document = _document()
    change(document)
    with pytest.raises(ExportContractError, match=where):
        check_bindings(document, raw, files)


def test_first_difference_tells_json_types_and_absent_keys_apart():
    assert _first_difference({"a": True}, {"a": 1}) == "$.a"
    assert _first_difference({"a": 1}, {"a": 1.0}) == "$.a"
    assert _first_difference({}, {"a": None}) == "$.a"
    assert _first_difference({"a": None}, {}) == "$.a"
