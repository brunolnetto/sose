"""Dataset bindings manifest for downstream catalogs (#753, ``sose.dataset_bindings`` v1).

``build_bindings`` derives the document from an export ``Manifest``: every
dataset with its identity, versions, schema hash and provenance, and every
column bound to a semantic identifier (``semantics.py``). Types, roles and
nullability are copied from the export manifest, never declared twice.
``check_bindings`` rebuilds the document from the published export, checks
every dataset file, and fails on any disagreement. Nothing here reads files,
connects to a catalog or writes to one.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping

from .attributes import AttributeColumn
from .manifest import (
    BASE_CONTRACT_VERSION,
    CONTRACT,
    DatasetEntry,
    Manifest,
    encode_row,
    in_contract,
    minor,
    parse_manifest,
    validate_dataset_file,
)
from .schema import Column, ExportContractError, major
from .semantics import (
    ATTRIBUTE_SEMANTIC_ID,
    ATTRIBUTE_VALUE_KINDS,
    GAPS,
    SEMANTICS,
    TIME_BASIS,
    ColumnSemantics,
    compatible,
    kind_semantics,
)

BINDINGS_CONTRACT = "sose.dataset_bindings"
BINDINGS_VERSION = "1.0"
_ATTRIBUTE_SOURCE = "entity.attributes"
_INFERRED_NOTE = "column type inferred from the values at this cut; the domain declares no type"


def schema_sha256(entry: DatasetEntry) -> str:
    """SHA-256 of the dataset's schema: name, kind, entity type, version, row key, columns."""
    data = entry.to_dict()
    schema = {key: data[key] for key in
              ("name", "kind", "entity_type", "schema_version", "row_key", "columns")}
    return hashlib.sha256(encode_row(schema).encode("utf-8")).hexdigest()


def _semantic_fields(semantics: ColumnSemantics) -> dict:
    return {"semantic_id": semantics.semantic_id, "value_kind": semantics.value_kind,
            "fidelity": semantics.fidelity, "meaning": semantics.meaning, "note": semantics.note}


def _attribute(column: Column, entity_type: str, domain: str,
               declared: Mapping[tuple[str, str], AttributeColumn]) -> tuple[ColumnSemantics, dict]:
    declaration = declared.get((entity_type, column.name))
    if declaration is None:
        declaration = AttributeColumn(entity_type, column.name, column.type, column.nullable)
        type_declared = False
    elif (declaration.type, declaration.nullable) != (column.type, column.nullable):
        raise ExportContractError(
            f"{entity_type}.{column.name}: the domain declaration disagrees with the export")
    else:
        type_declared = True
    semantics = ColumnSemantics(
        ATTRIBUTE_SEMANTIC_ID, declaration.value_kind or ATTRIBUTE_VALUE_KINDS[column.type],
        declaration.meaning
        or f"Attribute {column.name!r} of {entity_type}; meaning not declared by the domain",
        fidelity="exact" if type_declared else "assumed",
        note=None if type_declared else _INFERRED_NOTE)
    attribute = {"domain": domain, "entity_type": entity_type, "name": column.name,
                 "type_declared": type_declared,
                 "meaning_declared": declaration.meaning is not None,
                 "value_kind_declared": declaration.value_kind is not None}
    return semantics, attribute


def _semantics_of(column: Column, entry: DatasetEntry, domain: str, declared):
    kind = kind_semantics(entry.schema.kind, entry.schema.major)
    if column.name in kind.columns:
        return kind.columns[column.name], None
    if kind.attribute_columns and column.source == _ATTRIBUTE_SOURCE:
        return _attribute(column, entry.schema.entity_type, domain, declared)
    raise ExportContractError(f"{entry.schema.name}.{column.name}: no semantic binding")


def _binding(column: Column, entry: DatasetEntry, domain: str, declared) -> dict:
    semantics, attribute = _semantics_of(column, entry, domain, declared)
    reason = compatible(column.type, column.role, column.nullable, semantics)
    if reason is not None:
        raise ExportContractError(f"{entry.schema.name}.{column.name}: {reason}")
    exported = column.to_dict()
    return {"column": exported.pop("name"), **exported, **_semantic_fields(semantics),
            "attribute": attribute}


def _dataset(entry: DatasetEntry, domain: str, declared) -> dict:
    schema = entry.schema
    kind = kind_semantics(schema.kind, schema.major)
    absent = sorted(set(kind.columns) - set(schema.by_name()))
    if absent:
        raise ExportContractError(f"{schema.name}: bound columns {absent} are not exported")
    return {
        "dataset_id": entry.dataset_id, "name": schema.name, "family": f"{schema.name}@{schema.major}",
        "kind": schema.kind, "entity_type": schema.entity_type, "domain": domain,
        "describes": kind.describes, "grain": kind.grain,
        "schema_version": schema.schema_version, "schema_sha256": schema_sha256(entry),
        "row_key": list(schema.row_key), "batch_id": entry.batch_id, "path": entry.path,
        "row_count": entry.row_count, "content_sha256": entry.content_sha256,
        "bindings": [_binding(column, entry, domain, declared) for column in schema.columns],
    }


def _absent_datasets(manifest: Manifest) -> list[dict]:
    """Kinds this release produces that the export does not carry.

    A kind newer than the export's minor (posting_entry in a 1.2 export) is not
    absent. Kinds up to BASE_CONTRACT_VERSION are always listed, as they were
    before the per-export minor, so older bindings keep their bytes.
    """
    present = {entry.schema.kind for entry in manifest.datasets}
    version = max(manifest.contract_version, BASE_CONTRACT_VERSION, key=minor)
    return [{"kind": kind, "schema_major": schema_major, "reason": semantics.absent_when}
            for (kind, schema_major), semantics in sorted(SEMANTICS.items())
            if kind not in present and in_contract(kind, version)]


def build_bindings(manifest: Manifest, *, manifest_sha256: str,
                   declared: Iterable[AttributeColumn] = ()) -> dict:
    """The bindings document of one published export.

    ``manifest_sha256`` is the SHA-256 of the published ``manifest.json`` bytes;
    ``declared`` is the domain's ``export_attributes``.
    """
    by_key = {(column.entity_type, column.name): column for column in declared}
    domain = manifest.run.domain_name
    return {
        "contract": BINDINGS_CONTRACT, "contract_version": BINDINGS_VERSION,
        "export": {"contract": CONTRACT, "contract_version": manifest.contract_version,
                   "export_id": manifest.export_id, "manifest_sha256": manifest_sha256,
                   "producer": dict(manifest.producer)},
        "run": manifest.to_dict()["run"],
        "cut": {"next_tick": manifest.cut.next_tick, "logical_time": manifest.cut.logical_time},
        "time_basis": TIME_BASIS,
        "datasets": [_dataset(entry, domain, by_key) for entry in manifest.datasets],
        "absent_datasets": _absent_datasets(manifest),
        "gaps": [gap.to_dict() for gap in GAPS],
    }


def to_json(document: Mapping) -> bytes:
    """Bindings document bytes: two-space indent, UTF-8, a final newline."""
    return (json.dumps(document, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def _declared_in(document: Mapping) -> list[AttributeColumn]:
    """The domain declarations a document claims, to rebuild it from the export."""
    declared = []
    for dataset in document.get("datasets", ()):
        for binding in dataset.get("bindings", ()):
            attribute = binding.get("attribute")
            if attribute and attribute.get("type_declared"):
                declared.append(AttributeColumn(
                    attribute["entity_type"], attribute["name"], binding["type"],
                    binding["nullable"],
                    binding["meaning"] if attribute.get("meaning_declared") else None,
                    binding["value_kind"] if attribute.get("value_kind_declared") else None))
    return declared


_ABSENT = object()


def _children(expected: object, actual: object, path: str) -> list[tuple] | None:
    """Pairs to compare one level down, or ``None`` when the values compare as leaves.

    A key present on one side only pairs with ``_ABSENT``, so an extra key fails
    even when its value is null.
    """
    if isinstance(expected, dict) and isinstance(actual, dict):
        return [(expected.get(key, _ABSENT), actual.get(key, _ABSENT), f"{path}.{key}")
                for key in sorted(set(expected) | set(actual))]
    if isinstance(expected, list) and isinstance(actual, list) and len(expected) == len(actual):
        return [(left, right, f"{path}[{index}]")
                for index, (left, right) in enumerate(zip(expected, actual, strict=True))]
    return None


def _first_difference(expected: object, actual: object, path: str = "$") -> str | None:
    """The path of the first difference; leaves must agree in JSON type, not only by ``==``."""
    pairs = _children(expected, actual, path)
    if pairs is None:
        return None if type(expected) is type(actual) and expected == actual else path
    return next((found for found in (_first_difference(*pair) for pair in pairs) if found), None)


def _plain(document: Mapping) -> dict:
    """``document`` as parsed JSON: tuples become lists, mappings dicts."""
    return json.loads(json.dumps(document))


def _check_missing_values(dataset: Mapping, rows: list[dict]) -> None:
    for binding in dataset["bindings"]:
        column = binding["column"]
        if binding["fidelity"] == "missing" and any(row[column] is not None for row in rows):
            raise ExportContractError(
                f"{dataset['name']}.{column}: bound as missing but the export holds values")


def check_bindings(document: Mapping, manifest_raw: bytes, files: Mapping[str, bytes]) -> Manifest:
    """Fail unless ``document`` is the bindings document of this published export.

    ``manifest_raw`` is the bytes of ``manifest.json`` and ``files`` the bytes of
    each dataset file by manifest path. Every file is checked against the
    manifest, the document is rebuilt from the manifest and compared field by
    field, and columns bound as missing must hold only nulls.
    """
    if not isinstance(document, Mapping) or document.get("contract") != BINDINGS_CONTRACT or major(
            document.get("contract_version")) != major(BINDINGS_VERSION):
        raise ExportContractError("not a sose.dataset_bindings v1 document")
    manifest = parse_manifest(json.loads(manifest_raw))
    rows = {}
    for entry in manifest.datasets:
        if entry.path not in files:
            raise ExportContractError(f"{entry.schema.name}: dataset file {entry.path} is missing")
        rows[entry.schema.name] = validate_dataset_file(entry, files[entry.path],
                                                        run=manifest.run.run_id)
    try:
        declared = _declared_in(document)
    except (KeyError, TypeError, AttributeError) as exc:
        raise ExportContractError(f"malformed bindings document: {exc}") from exc
    expected = build_bindings(manifest, manifest_sha256=hashlib.sha256(manifest_raw).hexdigest(),
                              declared=declared)
    difference = _first_difference(_plain(expected), document)
    if difference is not None:
        raise ExportContractError(f"bindings disagree with the export at {difference}")
    for dataset in expected["datasets"]:
        _check_missing_values(dataset, rows[dataset["name"]])
    return manifest
