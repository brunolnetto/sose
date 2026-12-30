"""#1041: attribute columns declared ``emit="when_observed"``.

Such a column is emitted only when an exported entity of its type carries the
attribute, so a run without the opt-in feature exports exactly what it exported
before the feature was declared. When it is emitted, the bindings and the ODCS
contracts give it the declared semantics.
"""
from __future__ import annotations

import pytest

from sose.examples.catalog import metric_domain_catalog
from sose.examples.storefront.foundation import ORDER, SESSION
from sose.examples.warehouse_management.definition import definition as warehouse
from sose.examples.warehouse_management.network_chart import REPLENISHMENT_TYPE
from sose.export import AttributeColumn, ExportContractError
from sose.export.attributes import WHEN_OBSERVED
from sose.export.semantics import ATTRIBUTE_SEMANTIC_ID
from sose.sinks.canonical_export import export_run
from sose.sinks.canonical_export.bindings import partition_bindings
from sose.sinks.canonical_export.contracts import partition_contracts
from sose.sinks.canonical_export.writer import MANIFEST
from tests.support.canonical_export import OWNER, Store, entity, state, transition

SIZE = AttributeColumn("case", "size", "integer")
ACCOUNT = AttributeColumn("case", "account_id", "string", nullable=True, value_kind="identifier",
                          meaning="Account the case signed in to", emit=WHEN_OBSERVED)


def _tree(root) -> dict[str, bytes]:
    return {str(path.relative_to(root)): path.read_bytes() for path in sorted(root.rglob("*"))
            if path.is_file()}


def _export(root, *entities, columns):
    events = tuple(transition(item.id, "a", "b") for item in entities)
    store = Store(states=[state()], events=events, entities=list(entities))
    return export_run(store, store, job_id=OWNER, root=root, attribute_columns=columns)


@pytest.mark.parametrize(("kwargs", "match"), [
    ({"emit": "sometimes"}, "emit must be one of"),
    ({"emit": WHEN_OBSERVED}, "needs nullable=True"),
])
def test_an_invalid_emit_mode_is_refused(kwargs, match):
    with pytest.raises(ExportContractError, match=match):
        AttributeColumn("case", "account_id", "string", **kwargs)


def test_an_unobserved_column_leaves_the_export_byte_identical(tmp_path):
    entities = (entity("c1", size=1), entity("c2", size=2))
    declared = _export(tmp_path / "declared", *entities, columns=(SIZE, ACCOUNT))
    before = _export(tmp_path / "before", *entities, columns=(SIZE,))
    assert "account_id" not in declared.manifest.schemas()["entity.case"].by_name()
    assert _tree(tmp_path / "declared") == _tree(tmp_path / "before")
    assert partition_bindings(declared.path, (SIZE, ACCOUNT)) == partition_bindings(before.path, (SIZE,))


def test_an_observed_column_is_emitted_where_declared_and_null_where_absent(tmp_path):
    entities = (entity("c1", size=1, account_id="a-1"), entity("c2", size=2))
    result = _export(tmp_path, *entities, columns=(ACCOUNT, SIZE))
    schema = result.manifest.schemas()["entity.case"]
    assert [c.name for c in schema.columns][6:8] == ["account_id", "size"]
    assert schema.by_name()["account_id"].nullable
    rows = (result.path / "entity.case.jsonl").read_text("utf-8").splitlines()
    assert '"account_id":"a-1"' in rows[0] and '"account_id":null' in rows[1]


def test_an_attribute_written_as_null_is_observed(tmp_path):
    result = _export(tmp_path, entity("c1", size=1, account_id=None), columns=(SIZE, ACCOUNT))
    assert "account_id" in result.manifest.schemas()["entity.case"].by_name()


def test_an_observed_column_gets_its_declared_semantics_in_bindings_and_contracts(tmp_path):
    result = _export(tmp_path, entity("c1", size=1, account_id="a-1"), columns=(SIZE, ACCOUNT))
    bindings = partition_bindings(result.path, (SIZE, ACCOUNT))
    dataset = next(d for d in bindings["datasets"] if d["name"] == "entity.case")
    binding = next(b for b in dataset["bindings"] if b["column"] == "account_id")
    assert (binding["semantic_id"], binding["value_kind"], binding["fidelity"]) == (
        ATTRIBUTE_SEMANTIC_ID, "identifier", "exact")
    assert binding["attribute"]["type_declared"] and binding["meaning"] == ACCOUNT.meaning
    contract = partition_contracts(result.path, bindings)["entity.case"]
    prop = next(p for p in contract["schema"][0]["properties"] if p["name"] == "account_id")
    custom = {c["property"]: c["value"] for c in prop["customProperties"]}
    assert prop["required"] is False
    assert (custom["semanticId"], custom["valueKind"]) == (ATTRIBUTE_SEMANTIC_ID, "identifier")
    assert (result.path / MANIFEST).is_file()


def _when_observed(definition) -> set[tuple[str, str]]:
    return {(c.entity_type, c.name) for c in definition.export_attributes if c.emit == WHEN_OBSERVED}


def test_the_opt_in_columns_are_declared_when_observed():
    storefront = metric_domain_catalog().get("storefront")
    assert {(ORDER, "account_id"), (SESSION, "account_id"),
            (ORDER, "promised_delivery_at")} <= _when_observed(storefront)
    assert {(REPLENISHMENT_TYPE, "cancelled_at"),
            (REPLENISHMENT_TYPE, "retry_at")} == _when_observed(warehouse)
    accounts = {c.entity_type: c for c in storefront.export_attributes if c.name == "account_id"}
    assert accounts[ORDER].value_kind == accounts[SESSION].value_kind == "identifier"
