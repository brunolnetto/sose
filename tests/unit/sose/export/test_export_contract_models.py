"""Typed models and validation of the canonical export contract (#750 PR 2, TRD-0008)."""

from __future__ import annotations

import copy
import dataclasses
import json
from pathlib import Path

import pytest

from sose.export import (
    Column,
    DatasetSchema,
    ExportContractError,
    encode_row,
    encode_rows,
    major,
    minor_compatible,
    parse_manifest,
    run_id,
    store_namespace,
    validate_dataset_file,
)
from sose.export.manifest import value_matches

V1 = Path(__file__).resolve().parents[4] / "docs/architecture/examples/canonical-export/v1"


def _doc() -> dict:
    return json.loads((V1 / "manifest.json").read_text(encoding="utf-8"))


def _entry(name: str = "entity.tutorial_workload_job"):
    manifest = parse_manifest(_doc())
    return manifest, next(e for e in manifest.datasets if e.schema.name == name)


def _col(name: str, *, role: str = "authoritative", type: str = "string",
         nullable: bool = True, derivation: str | None = None) -> Column:
    return Column(name=name, type=type, nullable=nullable, role=role, source="test",
                  derivation=derivation)


def _schema(*extra: Column, name: str = "entity.case", kind: str = "entity",
            entity_type: str | None = "case", version: str = "1.0") -> DatasetSchema:
    return DatasetSchema(
        name=name, kind=kind, entity_type=entity_type, schema_version=version,
        row_key=("run_id", "entity_id"),
        columns=(_col("run_id", role="identity", nullable=False),
                 _col("entity_id", role="identity", nullable=False),
                 _col("batch_id", role="operational", nullable=False), *extra),
    )


# --- identity -----------------------------------------------------------------------


def test_the_store_namespace_separates_runs_of_the_same_job() -> None:
    assert run_id("sose", "job", "itsm") != run_id("tenant_b", "job", "itsm")
    assert run_id("sose", "job", "itsm") == run_id("sose", "job", "itsm")


def test_store_namespace_reads_the_store_or_defaults() -> None:
    class Postgres:
        namespace = "tenant_a"

    class Bad:
        namespace = ""

    assert store_namespace(Postgres()) == "tenant_a"
    assert store_namespace(object()) == "sose"
    with pytest.raises(ValueError):
        store_namespace(Bad())


@pytest.mark.parametrize("version", ["1", "0.1", "1.01", "v1.0", None])
def test_versions_are_major_dot_minor(version) -> None:
    with pytest.raises(ExportContractError):
        major(version)


# --- columns and schemas ------------------------------------------------------------


@pytest.mark.parametrize("kwargs", [
    {"role": "fact"},
    {"type": "date"},
    {"role": "derived"},
    {"role": "projected"},
    {"role": "authoritative", "derivation": "x"},
    {"role": "operational", "derivation": "x"},
])
def test_invalid_columns_are_refused(kwargs) -> None:
    with pytest.raises(ExportContractError):
        _col("c", **kwargs)


def test_a_column_needs_a_source() -> None:
    with pytest.raises(ExportContractError):
        Column(name="c", type="string", nullable=True, role="authoritative", source="")


def test_column_round_trip_keeps_the_derivation() -> None:
    column = _col("entered_at", role="derived", derivation="occurred_at of the entry")
    assert Column.from_dict(column.to_dict()) == column
    assert "derivation" not in _col("state").to_dict()


@pytest.mark.parametrize("kwargs", [
    {"kind": "metric"},
    {"entity_type": None},
    {"entity_type": "sose.workload_cursor", "name": "entity.sose.workload_cursor"},
    {"name": "entity.other"},
    {"kind": "job_trigger", "name": "job_trigger", "entity_type": "case"},
    {"kind": "job_trigger", "name": "jobs", "entity_type": None},
])
def test_dataset_scope_and_name_are_checked(kwargs) -> None:
    with pytest.raises(ExportContractError):
        _schema(**kwargs)


def test_run_scoped_dataset_has_no_entity_type() -> None:
    schema = _schema(kind="job_trigger", name="job_trigger", entity_type=None)
    assert schema.major == 1


@pytest.mark.parametrize("columns", [
    (_col("state"), _col("state")),
    (_col("note", role="operational"),),
])
def test_dataset_columns_are_checked(columns) -> None:
    with pytest.raises(ExportContractError):
        _schema(*columns)


@pytest.mark.parametrize("change", ["run_id", "batch_id", "row_key"])
def test_dataset_identity_columns_are_required(change) -> None:
    schema = _schema()
    if change == "row_key":
        with pytest.raises(ExportContractError):
            dataclasses.replace(schema, row_key=("run_id", "batch_id"))
        return
    columns = tuple(c for c in schema.columns if c.name != change)
    columns += (_col(change),)
    with pytest.raises(ExportContractError):
        dataclasses.replace(schema, columns=columns)


# --- schema evolution ---------------------------------------------------------------


def test_minor_allows_new_datasets_and_nullable_columns() -> None:
    old = {"entity.case": _schema(_col("state"))}
    new = {"entity.case": _schema(_col("state"), _col("queue"), version="1.1"),
           "entity.task": _schema(name="entity.task", entity_type="task")}
    assert minor_compatible(old, new)


@pytest.mark.parametrize("new", [
    {},
    {"entity.case": _schema(_col("state"), version="2.0")},
    {"entity.case": _schema()},
    {"entity.case": _schema(_col("state", type="json"))},
    {"entity.case": _schema(_col("state"), _col("queue", nullable=False))},
    {"entity.case": dataclasses.replace(
        _schema(_col("state"), _col("version", role="identity")),
        row_key=("run_id", "entity_id", "version"))},
])
def test_breaking_changes_are_not_minor(new) -> None:
    assert not minor_compatible({"entity.case": _schema(_col("state"))}, new)


# --- manifest -----------------------------------------------------------------------


def _mutated(path: tuple, value) -> dict:
    doc = _doc()
    target = doc
    for key in path[:-1]:
        target = target[key]
    if value is KeyError:
        del target[path[-1]]
    else:
        target[path[-1]] = value
    return doc


@pytest.mark.parametrize(("path", "value"), [
    (("contract",), "other"),
    (("exported_at",), "2026-12-05T00:00:00+00:00"),
    (("contract_version",), "2.0"),
    (("export_id",), "x"),
    (("run", "store_namespace"), "other"),
    (("run", "config_revision"), 0),
    (("run", "config_sha256"), "abc"),
    (("run", "workload_sha256"), "abc"),
    (("run", "organization"), {"organization_id": "o"}),
    (("cut", "logical_time"), "2026-01-05T03:00:00"),
    (("cut", "next_tick"), -1),
    (("cut", "source_event_offsets"), {"from": 5, "to": 1}),
    (("run", "job_id"), KeyError),
    (("datasets", 0, "dataset_id"), "x"),
    (("datasets", 0, "batch_id"), "x"),
    (("datasets", 0, "path"), "/abs/entity.jsonl"),
    (("datasets", 0, "row_count"), -1),
    (("datasets", 0, "content_sha256"), "x"),
])
def test_invalid_manifests_are_refused(path, value) -> None:
    with pytest.raises(ExportContractError):
        parse_manifest(_mutated(path, value))


def test_dataset_names_are_unique() -> None:
    doc = _doc()
    doc["datasets"].append(copy.deepcopy(doc["datasets"][0]))
    with pytest.raises(ExportContractError):
        parse_manifest(doc)


def test_a_manifest_without_organization_or_workload_is_valid() -> None:
    doc = _mutated(("run", "workload_sha256"), None)
    doc["run"]["organization"] = {"organization_id": "o", "component_id": "c",
                                  "definition_fingerprint": "f", "config_epoch": 1}
    assert parse_manifest(doc).run.workload_sha256 is None


# --- dataset files ------------------------------------------------------------------


def _rows(entry) -> list[dict]:
    return [json.loads(line) for line in (V1 / entry.path).read_text().splitlines()]


def _check(entry, rows, run, *, rehash: bool = True):
    import hashlib

    raw = encode_rows(rows)
    if rehash:
        entry = dataclasses.replace(entry, content_sha256=hashlib.sha256(raw).hexdigest(),
                                    row_count=len(rows))
    return validate_dataset_file(entry, raw, run=run)


def test_dataset_file_checks_hash_and_canonical_form() -> None:
    manifest, entry = _entry()
    raw = (V1 / entry.path).read_bytes()
    with pytest.raises(ExportContractError):
        validate_dataset_file(entry, raw + b"\n", run=manifest.run.run_id)
    import hashlib

    loose = raw.replace(b'":', b'": ', 1)
    changed = dataclasses.replace(entry, content_sha256=hashlib.sha256(loose).hexdigest())
    with pytest.raises(ExportContractError):
        validate_dataset_file(changed, loose, run=manifest.run.run_id)


@pytest.mark.parametrize("change", ["unsorted", "duplicate", "extra", "run", "batch", "value"])
def test_dataset_rows_are_checked(change) -> None:
    manifest, entry = _entry()
    rows = _rows(entry)
    if change == "unsorted":
        rows.reverse()
    elif change == "duplicate":
        rows.append(dict(rows[0]))
    elif change == "extra":
        rows[0]["queue"] = "x"
    elif change == "run":
        rows[0]["run_id"] = "other"
    elif change == "batch":
        rows[0]["batch_id"] = "other"
    else:
        rows[0]["state"] = 3
    with pytest.raises(ExportContractError):
        _check(entry, rows, manifest.run.run_id)


@pytest.mark.parametrize(("type_", "good", "bad"), [
    ("timestamp", "2026-01-05T03:00:00+00:00", "2026-01-05T03:00:00"),
    ("timestamp", "2026-01-05T03:00:00+00:00", "not a time"),
    ("timestamp", "2026-01-05T03:00:00+00:00", 3),
    ("integer", 3, True),
    ("number", 1.5, float("nan")),
    ("number", 2, False),
    ("boolean", False, 0),
    ("string", "x", 1),
    ("json", {"a": 1}, "{}"),
])
def test_value_types(type_, good, bad) -> None:
    column = _col("c", type=type_, nullable=False)
    assert value_matches(column, good)
    assert not value_matches(column, bad)
    assert not value_matches(column, None)
    assert value_matches(_col("c", type=type_), None)


def test_row_encoding_is_canonical_and_refuses_nan() -> None:
    assert encode_row({"b": "é", "a": 1}) == '{"a":1,"b":"é"}'
    with pytest.raises(ValueError):
        encode_row({"a": float("inf")})


def test_every_v1_fixture_validates() -> None:
    manifest = parse_manifest(_doc())
    assert set(manifest.schemas()) == {entry.schema.name for entry in manifest.datasets}
    for entry in manifest.datasets:
        assert _check(entry, _rows(entry), manifest.run.run_id, rehash=False) == _rows(entry)
