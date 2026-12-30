"""ODCS v3 data contracts of the exported datasets (#1031, ADR-0023 decision 3).

``build_contracts`` derives one Open Data Contract Standard document per
dataset of a published export. The schema, nullability and row key come from
the export ``Manifest``; the semantic id, value kind and fidelity of each column
come from the bindings document (``bindings.py``) and travel as ODCS custom
properties. A contract is a derived artifact, never a second schema source:
``check_contracts`` checks the bindings against the published export, rebuilds
every contract and fails on the first field that differs. Nothing here reads
files.
"""

from __future__ import annotations

from collections.abc import Mapping

import yaml

from .bindings import _first_difference, _plain, check_bindings
from .manifest import CONTRACT, DatasetEntry, Manifest
from .schema import Column, ExportContractError
from .semantics import MONEY_COLUMNS

# The ODCS release the documents follow; its JSON Schema validates them in the tests.
ODCS_API_VERSION = "v3.2.0"
CONTRACTS_GENERATOR = "sose.odcs_contracts"
# MAJOR.MINOR of the mapping below, under the bindings versioning rules.
CONTRACTS_VERSION = "1.0"
CONTRACT_SUFFIX = ".odcs.yaml"
VENDOR = "sose"
# ODCS logical type of each export column type. ``json`` holds an object or an
# array, a union ODCS cannot state, so it has no logical type.
LOGICAL_TYPES = {"string": "string", "integer": "integer", "number": "number",
                 "boolean": "boolean", "timestamp": "timestamp", "json": None}
MISSING_TAG = "fidelity:missing"
_USAGE = ("Read only partitions committed by manifest.json. Select a column by its "
          "semanticId, never by its name. A column whose fidelity is missing is not "
          "consumable: a metric may not read it. A proxy or assumed column makes a "
          "metric at best a proxy (ADR-0023).")


def _custom(name: str, value: object) -> dict:
    return {"property": name, "value": value, "vendor": VENDOR}


def _customs(pairs: Mapping[str, object]) -> list[dict]:
    """Custom properties in order; a ``None`` value is left out."""
    return [_custom(name, value) for name, value in pairs.items() if value is not None]


def _logical(column: Column) -> dict:
    logical = LOGICAL_TYPES[column.type]
    if logical is None:
        return {}
    if logical == "timestamp":
        return {"logicalType": logical, "logicalTypeOptions": {"timezone": True}}
    return {"logicalType": logical}


def _money(kind: str, column: Column, names: set[str]) -> dict[str, object]:
    """A money column names the columns of its row with its currency and its exponent."""
    columns = MONEY_COLUMNS.get((kind, column.name))
    if columns is None:
        return {}
    missing = [name for name in columns if name not in names]
    if missing:
        raise ExportContractError(f"{kind}.{column.name}: money columns {missing} are missing")
    currency, exponent = columns
    return {"currencyColumn": currency, "exponentColumn": exponent,
            "scale": f"{column.name} / 10 ** {exponent} of the same row"}


def _property(column: Column, binding: Mapping, row_key: tuple[str, ...],
              money: Mapping[str, object]) -> dict:
    fidelity = binding["fidelity"]
    out = {"name": column.name, "physicalName": column.name, **_logical(column),
           "physicalType": column.type, "required": not column.nullable}
    if column.name in row_key:
        out["primaryKey"] = True
        out["primaryKeyPosition"] = row_key.index(column.name) + 1
    out["description"] = binding["meaning"]
    out["tags"] = [f"fidelity:{fidelity}"]
    out["customProperties"] = _customs({
        "semanticId": binding["semantic_id"], "valueKind": binding["value_kind"],
        "fidelity": fidelity, "fidelityNote": binding["note"],
        "consumable": fidelity != "missing", **money, "role": column.role,
        "source": column.source,
        "derivation": column.derivation, "attribute": binding["attribute"]})
    return out


def _bindings_of(entry: DatasetEntry, dataset: Mapping) -> dict[str, Mapping]:
    """The bindings of one dataset by column, after checking they describe its manifest entry."""
    schema = entry.schema
    if (dataset.get("dataset_id"), dataset.get("name")) != (entry.dataset_id, schema.name):
        raise ExportContractError(f"{schema.name}: the bindings describe another dataset")
    bound = {binding["column"]: binding for binding in dataset["bindings"]}
    declared = [(c.name, c.type, c.nullable) for c in schema.columns]
    described = [(b["column"], b["type"], b["nullable"]) for b in dataset["bindings"]]
    if declared != described:
        raise ExportContractError(f"{schema.name}: the bindings disagree with the manifest columns")
    return bound


def _limitations(schema_name: str, missing: list[str]) -> str:
    text = "Every timestamp is SOSE logical time (sose_logical_time), never wall-clock time."
    if missing:
        text += (f" Columns {', '.join(missing)} of {schema_name} are missing: "
                 "SOSE does not persist their values and every row holds null.")
    return text


def _contract(manifest: Manifest, entry: DatasetEntry, dataset: Mapping,
              bindings: Mapping) -> dict:
    schema = entry.schema
    bound = _bindings_of(entry, dataset)
    names = set(schema.by_name())
    properties = [_property(column, bound[column.name], schema.row_key,
                            _money(schema.kind, column, names))
                  for column in schema.columns]
    missing = [column.name for column in schema.columns
               if bound[column.name]["fidelity"] == "missing"]
    return {
        "apiVersion": ODCS_API_VERSION, "kind": "DataContract", "id": entry.dataset_id,
        "name": schema.name, "version": schema.schema_version, "status": "active",
        "domain": manifest.run.domain_name,
        "tags": ["sose", CONTRACT, schema.kind],
        "description": {"purpose": f"{dataset['describes']}: {dataset['grain']}.",
                        "usage": _USAGE, "limitations": _limitations(schema.name, missing)},
        "schema": [{
            "name": schema.name, "physicalName": entry.path, "physicalType": "file",
            "logicalType": "object", "dataGranularityDescription": dataset["grain"], "properties": properties,
            "customProperties": _customs({
                "kind": schema.kind, "entityType": schema.entity_type,
                "family": dataset["family"], "describes": dataset["describes"],
                "rowKey": list(schema.row_key), "schemaSha256": dataset["schema_sha256"],
                "fileFormat": "jsonl"}),
        }],
        "customProperties": _customs({
            "generator": CONTRACTS_GENERATOR, "generatorVersion": CONTRACTS_VERSION,
            "exportContract": CONTRACT, "exportContractVersion": manifest.contract_version,
            "exportId": manifest.export_id,
            "manifestSha256": bindings["export"]["manifest_sha256"],
            "bindingsContract": bindings["contract"],
            "bindingsContractVersion": bindings["contract_version"],
            "runId": manifest.run.run_id, "jobId": manifest.run.job_id,
            "ownerId": manifest.run.owner_id, "nextTick": manifest.cut.next_tick,
            "logicalTime": manifest.cut.logical_time, "timeBasis": bindings["time_basis"]}),
    }


def build_contracts(manifest: Manifest, bindings: Mapping) -> dict[str, dict]:
    """One ODCS v3 contract per dataset of ``manifest``, by dataset name, in manifest order.

    ``bindings`` is the bindings document of the same export (``build_bindings``).
    The schema, nullability and keys are read from ``manifest``; each column's
    semantics from ``bindings``. A document of another export, or one whose
    columns disagree with the manifest, is refused.
    """
    try:
        if bindings["export"]["export_id"] != manifest.export_id:
            raise ExportContractError("the bindings describe another export")
        datasets = {dataset["name"]: dataset for dataset in bindings["datasets"]}
        if list(datasets) != [entry.schema.name for entry in manifest.datasets]:
            raise ExportContractError("the bindings and the manifest list different datasets")
        return {entry.schema.name: _contract(manifest, entry, datasets[entry.schema.name],
                                             bindings)
                for entry in manifest.datasets}
    except (KeyError, TypeError, AttributeError) as exc:
        raise ExportContractError(f"malformed bindings document: {exc}") from exc


def contract_file(name: str) -> str:
    """File name of a dataset's contract: ``<dataset name>.odcs.yaml``."""
    return f"{name}{CONTRACT_SUFFIX}"


def to_yaml(contract: Mapping) -> bytes:
    """Contract bytes: block-style YAML in field order, UTF-8, a final newline."""
    return yaml.safe_dump(_plain(contract), sort_keys=False, allow_unicode=True, width=88).encode("utf-8")


def check_contracts(contracts: Mapping[str, Mapping], bindings: Mapping, manifest_raw: bytes,
                    files: Mapping[str, bytes]) -> Manifest:
    """Fail unless ``contracts`` are the ODCS contracts of this published export.

    ``contracts`` maps each dataset name to its contract document. The bindings
    are checked against the export first (``check_bindings``); then every
    contract is rebuilt from the manifest and the bindings and compared field by
    field. A missing, extra or drifted contract is refused.
    """
    manifest = check_bindings(bindings, manifest_raw, files)
    expected = build_contracts(manifest, bindings)
    if sorted(contracts) != sorted(expected):
        raise ExportContractError(
            f"contracts {sorted(contracts)} do not match the datasets {sorted(expected)}")
    for name, contract in expected.items():
        difference = _first_difference(_plain(contract), contracts[name])
        if difference is not None:
            raise ExportContractError(f"contract {name} disagrees with the export at {difference}")
    return manifest
