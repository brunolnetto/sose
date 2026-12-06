"""#751: declared attribute columns and the manifest's own serialization."""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from sose.examples.catalog import builtin_catalog
from sose.export import (
    AttributeColumn,
    ExportContractError,
    check_attribute_columns,
    parse_manifest,
)

MANIFEST = Path(__file__).parents[4] / "docs/architecture/examples/canonical-export/v1/manifest.json"


def test_the_fixture_manifest_serializes_back_to_its_exact_bytes():
    manifest = parse_manifest(json.loads(MANIFEST.read_text(encoding="utf-8")))
    assert manifest.to_json() == MANIFEST.read_bytes()
    assert parse_manifest(manifest.to_dict()) == manifest


@pytest.mark.parametrize(("kwargs", "match"), [
    ({"entity_type": ""}, "invalid entity type"),
    ({"entity_type": "sose.workload_cursor"}, "invalid entity type"),
    ({"name": "state"}, "reserved"),
    ({"name": ""}, "reserved or empty"),
    ({"type": "date"}, "unknown type"),
    ({"nullable": "yes"}, "must be a bool"),
])
def test_an_invalid_attribute_column_is_refused(kwargs, match):
    with pytest.raises(ExportContractError, match=match):
        AttributeColumn(**{"entity_type": "case", "name": "size", "type": "integer", **kwargs})


def test_a_declaration_is_a_tuple_of_unique_columns():
    column = AttributeColumn("case", "size", "integer")
    check_attribute_columns((column, AttributeColumn("other", "size", "string")))
    with pytest.raises(ExportContractError, match="twice"):
        check_attribute_columns((column, AttributeColumn("case", "size", "number")))
    with pytest.raises(ExportContractError, match="tuple of AttributeColumn"):
        check_attribute_columns([column])


def test_a_domain_definition_validates_its_declaration():
    definition = builtin_catalog().get("tutorial_job")
    assert {c.name for c in definition.export_attributes} == {"job_key", "workload_index",
                                                             "arrived_at"}
    assert builtin_catalog().get("telecom").export_attributes == ()
    column = definition.export_attributes[0]
    with pytest.raises(ExportContractError, match="twice"):
        replace(definition, export_attributes=(column, column))
