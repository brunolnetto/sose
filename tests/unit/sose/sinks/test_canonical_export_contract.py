"""Reference fixtures of the canonical export contract (#750, ADR-0013).

The v1 fixtures are hand-written examples of a contract that no producer emits
yet. These tests keep them honest: export identities recompute from
``deterministic_id``, content hashes match the bytes, every column has a declared
role, and the minor-version compatibility rule of
``docs/architecture/canonical-export-contract.md`` holds. The typed models in
``sose.export`` (#750 PR 2) must accept every fixture.

The ``existing-analytical-batch.json`` fixture documents the event stream that
``JSONLAnalyticalSink`` writes today; it must stay byte-for-byte what the sink
produces.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
from datetime import datetime
from pathlib import Path, PurePosixPath

import pytest

from sose.core.events import DomainEvent
from sose.core.identity import deterministic_id
from sose.export import DatasetEntry, parse_manifest, validate_dataset_file
from sose.export import minor_compatible as typed_minor_compatible
from sose.persistence.codec import loads
from sose.sinks.jsonl import JSONLAnalyticalSink
from sose.sinks.model import AnalyticalBatch

ROOT = Path(__file__).resolve().parents[4]
EXAMPLES = ROOT / "docs/architecture/examples/canonical-export"
V1 = EXAMPLES / "v1"

ROLES = {"identity", "authoritative", "derived", "projected", "operational"}
TYPES = {"string", "integer", "number", "boolean", "timestamp", "json"}
RESERVED_ENTITY_TYPE_PREFIX = "sose."
# Wall-clock export metadata would make equal runs hash differently.
FORBIDDEN_FIELDS = {"exported_at", "generated_at", "created_on", "wall_time", "now"}
SHA256 = re.compile(r"^[0-9a-f]{64}$")


def _manifest() -> dict:
    return json.loads((V1 / "manifest.json").read_text(encoding="utf-8"))


def _major(version: str) -> int:
    assert re.fullmatch(r"[1-9][0-9]*\.(0|[1-9][0-9]*)", version), version
    return int(version.split(".")[0])


def _rows(dataset: dict) -> list[dict]:
    text = (V1 / dataset["path"]).read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines()]


def _walk_keys(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from _walk_keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from _walk_keys(item)


def test_export_identities_recompute_from_logical_inputs_only() -> None:
    manifest = _manifest()
    run = manifest["run"]
    next_tick = manifest["cut"]["next_tick"]
    run_id = deterministic_id(
        "sose.export.run", run["store_namespace"], run["job_id"], run["domain_name"],
    )

    assert manifest["contract"] == "sose.canonical_export"
    assert run["run_id"] == run_id
    assert run["owner_id"] == run["job_id"]
    assert manifest["export_id"] == deterministic_id(
        "sose.export", run_id, _major(manifest["contract_version"]), next_tick,
    )
    for dataset in manifest["datasets"]:
        dataset_id = deterministic_id(
            "sose.export.dataset", run_id, dataset["name"], _major(dataset["schema_version"]),
        )
        assert dataset["dataset_id"] == dataset_id
        assert dataset["batch_id"] == deterministic_id("sose.export.batch", dataset_id, next_tick)


def test_envelope_carries_provenance_without_wall_clock() -> None:
    manifest = _manifest()
    run, cut = manifest["run"], manifest["cut"]
    assert run["config_revision"] >= 1
    assert SHA256.fullmatch(run["config_sha256"])
    assert run["workload_sha256"] is None or SHA256.fullmatch(run["workload_sha256"])
    assert datetime.fromisoformat(cut["logical_time"]).tzinfo is not None
    offsets = cut["source_event_offsets"]
    assert 0 <= offsets["from"] <= offsets["to"]
    assert FORBIDDEN_FIELDS.isdisjoint(_walk_keys(manifest))


@pytest.mark.parametrize("dataset", _manifest()["datasets"], ids=lambda d: d["name"])
def test_dataset_file_matches_its_declaration(dataset: dict) -> None:
    run_id = _manifest()["run"]["run_id"]
    path = PurePosixPath(dataset["path"])
    assert not path.is_absolute() and ".." not in path.parts
    assert dataset["path"] == f"{dataset['name']}.jsonl"
    raw = (V1 / dataset["path"]).read_bytes()
    assert hashlib.sha256(raw).hexdigest() == dataset["content_sha256"]

    entity_type = dataset["entity_type"]
    assert entity_type is None or not entity_type.startswith(RESERVED_ENTITY_TYPE_PREFIX)

    columns = {column["name"]: column for column in dataset["columns"]}
    assert len(columns) == len(dataset["columns"])
    for column in columns.values():
        assert column["role"] in ROLES
        assert column["type"] in TYPES
        assert column["source"]
        if column["role"] in {"derived", "projected"}:
            assert column.get("derivation"), column["name"]
        elif column["role"] in {"authoritative", "operational"}:
            assert "derivation" not in column, column["name"]
    assert columns["run_id"]["role"] == "identity"
    assert columns["batch_id"]["role"] == "operational"
    assert all(columns[key]["role"] == "identity" for key in dataset["row_key"])

    rows = _rows(dataset)
    assert len(rows) == dataset["row_count"]
    keys = [tuple(row[key] for key in dataset["row_key"]) for row in rows]
    assert keys == sorted(keys) and len(set(keys)) == len(keys)
    for line, row in zip(raw.decode("utf-8").splitlines(), rows, strict=True):
        assert line == json.dumps(row, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        assert set(row) == set(columns)
        assert row["run_id"] == run_id
        assert row["batch_id"] == dataset["batch_id"]
        for name, value in row.items():
            _assert_value(columns[name], value)


def _assert_value(column: dict, value: object) -> None:
    if value is None:
        assert column["nullable"], column["name"]
        return
    kind = column["type"]
    if kind == "timestamp":
        assert datetime.fromisoformat(value).tzinfo is not None
    elif kind == "integer":
        assert isinstance(value, int) and not isinstance(value, bool)
    elif kind == "number":
        assert isinstance(value, int | float) and not isinstance(value, bool)
    elif kind == "boolean":
        assert isinstance(value, bool)
    elif kind == "string":
        assert isinstance(value, str)


def test_the_typed_models_accept_the_v1_fixtures() -> None:
    manifest = parse_manifest(_manifest())
    for entry in manifest.datasets:
        rows = validate_dataset_file(
            entry, (V1 / entry.path).read_bytes(), run=manifest.run.run_id,
        )
        assert len(rows) == entry.row_count
    schemas = manifest.schemas()
    assert typed_minor_compatible(schemas, schemas)


@pytest.mark.parametrize("dataset", _manifest()["datasets"], ids=lambda d: d["name"])
def test_the_typed_rule_agrees_with_the_documented_rule(dataset: dict) -> None:
    schema = DatasetEntry.from_dict(dataset).schema
    assert [column.to_dict() for column in schema.columns] == dataset["columns"]


# --- schema evolution rule (contract section "Schema evolution") ---------------


def _schema(manifest: dict) -> dict:
    return {
        dataset["name"]: {
            "schema_version": dataset["schema_version"],
            "row_key": dataset["row_key"],
            "columns": {column["name"]: column for column in dataset["columns"]},
        }
        for dataset in manifest["datasets"]
    }


def minor_compatible(old: dict, new: dict) -> bool:
    """A minor version may only add datasets and nullable columns."""
    for name, before in old.items():
        after = new.get(name)
        if after is None or _major(after["schema_version"]) != _major(before["schema_version"]):
            return False
        if after["row_key"] != before["row_key"]:
            return False
        for column_name, column in before["columns"].items():
            if after["columns"].get(column_name) != column:
                return False
        added = set(after["columns"]) - set(before["columns"])
        if any(not after["columns"][column_name]["nullable"] for column_name in added):
            return False
    return True


def _column(name: str, *, nullable: bool) -> dict:
    return {"name": name, "type": "string", "nullable": nullable,
            "role": "authoritative", "source": "entity.attributes"}


def test_unchanged_schema_is_compatible() -> None:
    schema = _schema(_manifest())
    assert minor_compatible(schema, copy.deepcopy(schema))


def test_additive_nullable_column_and_new_dataset_are_minor() -> None:
    old = _schema(_manifest())
    new = copy.deepcopy(old)
    new["entity.tutorial_workload_job"]["schema_version"] = "1.1"
    new["entity.tutorial_workload_job"]["columns"]["queue"] = _column("queue", nullable=True)
    new["state_entry.other"] = copy.deepcopy(new["state_entry.tutorial_workload_job"])
    assert minor_compatible(old, new)


@pytest.mark.parametrize("change", [
    "remove_column", "retype_column", "change_role", "required_new_column",
    "change_row_key", "remove_dataset",
])
def test_breaking_changes_need_a_major(change: str) -> None:
    old = _schema(_manifest())
    new = copy.deepcopy(old)
    entity = new["entity.tutorial_workload_job"]
    if change == "remove_column":
        del entity["columns"]["priority"]
    elif change == "retype_column":
        entity["columns"]["effort"]["type"] = "string"
    elif change == "change_role":
        entity["columns"]["arrived_at"]["role"] = "derived"
    elif change == "required_new_column":
        entity["columns"]["queue"] = _column("queue", nullable=False)
    elif change == "change_row_key":
        entity["row_key"] = ["run_id", "entity_id", "version"]
    else:
        del new["job_trigger"]
    assert not minor_compatible(old, new)


# --- existing event stream ---------------------------------------------------------


def test_existing_batch_fixture_is_what_the_jsonl_sink_writes(tmp_path: Path) -> None:
    record = json.loads((EXAMPLES / "existing-analytical-batch.json").read_text(encoding="utf-8"))
    events = tuple(
        DomainEvent(
            event_id=event["event_id"],
            name=event["name"],
            entity_type=event["entity_type"],
            entity_id=event["entity_id"],
            occurred_at=datetime.fromisoformat(event["occurred_at"]),
            tick=event["tick"],
            payload=loads(event["payload"]),
            causation_id=event["causation_id"],
            correlation_id=event["correlation_id"],
        )
        for event in record["events"]
    )
    assert record["batch_id"] == deterministic_id(
        "analytical-batch", record["job_id"], "lakehouse",
        record["from_event_offset"], record["to_event_offset"], events[-1].event_id,
    )
    batch = AnalyticalBatch(
        batch_id=record["batch_id"],
        job_id=record["job_id"],
        domain_name=record["domain_name"],
        config_revision=record["config_revision"],
        logical_tick=record["logical_tick"],
        logical_time=datetime.fromisoformat(record["logical_time"]),
        from_event_offset=record["from_event_offset"],
        to_event_offset=record["to_event_offset"],
        events=events,
    )
    sink = JSONLAnalyticalSink(tmp_path / "events.jsonl")
    sink.publish(batch)
    sink.publish(batch)  # a retry of the same batch appends nothing
    lines = (tmp_path / "events.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0]) == record
