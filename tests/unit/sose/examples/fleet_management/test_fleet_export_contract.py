"""Fleet export contract (#777): record schemas, partitioning, manifest 1.1, anomaly flags.

These tests need no simulation. The end-to-end export of a workload run is
``tests/integration/sose/examples/fleet_management/test_fleet_export.py``.
"""

from __future__ import annotations

import copy
import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from sose.examples.fleet_management import anomaly_validation as av
from sose.examples.fleet_management.anomaly_variants import MARK_COLUMN
from sose.examples.fleet_management.config import ANOMALY_KIND_ORDER
from sose.examples.fleet_management.dataset import (
    EXPORT_CONTRACT_VERSION,
    EXTENSION_FIELDS,
    FleetManifestError,
    build_fleet_manifest,
    parse_fleet_manifest,
    verify_fleet_dataset,
)
from sose.examples.fleet_management.diagnostics import FLAGGED, VIOLATION, Diagnostic, classify
from sose.examples.fleet_management.domain_config import FleetDomainConfig
from sose.examples.fleet_management.export_files import (
    FleetRecordError,
    RecordDataset,
    RecordTable,
    encode_table,
    pack,
    verify_record_dataset,
)
from sose.examples.fleet_management.export_schemas import (
    DIAGNOSTIC_SCHEMA,
    EXPORT_ATTRIBUTES,
    LEDGER_SCHEMA,
    REFERENCE,
    TELEMETRY_SCHEMA,
    VARIANT_SCHEMAS,
    RecordSchema,
    record_type,
)
from sose.examples.fleet_management.telemetry import TelemetryObservation
from sose.export import Column, ExportContractError

ROOT = Path(__file__).resolve().parents[5]
V1 = ROOT / "docs/examples/fleet-management/dataset-v1"
EXPORT_DOC = ROOT / "docs/examples/fleet-management/export.md"
T0 = datetime(2026, 1, 5, tzinfo=UTC)


def _observation(tenant: str = "t-a", ordinal: int = 0, **changes) -> TelemetryObservation:
    values = {"observation_id": f"obs-{tenant}-{ordinal}", "tenant_id": tenant,
              "vehicle_id": "v-1", "channel": "speed", "ordinal": ordinal,
              "observed_at": T0 + timedelta(minutes=15 * ordinal),
              "ingested_at": T0 + timedelta(minutes=15 * ordinal), "value": 50.0,
              "trip_id": "trip-1", "assignment_id": "asg-1"}
    values.update(changes)
    return TelemetryObservation(**values)


def _rows(*tenants: tuple[str, int]) -> list[dict]:
    return [_observation(tenant, ordinal).as_row()
            for tenant, count in tenants for ordinal in range(count)]


# --- partitioning -------------------------------------------------------------------


def test_pack_keeps_whole_tenants_together_until_the_part_is_full() -> None:
    rows = _rows(("a", 3), ("b", 3), ("c", 2), ("d", 9))
    parts = pack(rows, 6)
    assert [[row["tenant_id"] for row in part] for part in parts] == [
        ["a"] * 3 + ["b"] * 3, ["c"] * 2, ["d"] * 6, ["d"] * 3]
    assert sum(len(part) for part in parts) == len(rows)
    # Small tenants share one part rather than getting a file each.
    assert len(pack(_rows(*((f"t{i:02d}", 2) for i in range(30))), 100)) == 1


def test_pack_refuses_an_empty_part_size_and_packs_nothing_for_no_rows() -> None:
    with pytest.raises(FleetRecordError, match="part_rows"):
        pack([], 0)
    assert pack([], 5) == []


def test_encoded_parts_are_sorted_canonical_and_list_their_tenants() -> None:
    rows = list(reversed(_rows(("b", 2), ("a", 3))))
    table = RecordTable(TELEMETRY_SCHEMA, REFERENCE, tuple(rows))
    dataset, files = encode_table(table, part_rows=3)
    assert [item.tenants for item in dataset.files] == [("a",), ("b",)]
    assert [item.path for item in dataset.files] == [
        "records/telemetry_observation/variant=reference/part-00000.jsonl",
        "records/telemetry_observation/variant=reference/part-00001.jsonl"]
    first = [json.loads(line) for line in files[dataset.files[0].path].splitlines()]
    assert [row["ordinal"] for row in first] == [0, 1, 2]
    assert dataset.row_count == 5
    assert encode_table(table, part_rows=3) == (dataset, files)
    verify_record_dataset(dataset, files.__getitem__)
    assert RecordDataset.from_dict(json.loads(json.dumps(dataset.to_dict()))) == dataset


def test_a_table_refuses_rows_off_its_schema_and_duplicate_keys() -> None:
    row = _observation().as_row()
    with pytest.raises(ExportContractError, match="row columns differ"):
        encode_table(RecordTable(TELEMETRY_SCHEMA, REFERENCE, ({**row, "extra": 1},)), 10)
    with pytest.raises(ExportContractError, match="invalid value"):
        encode_table(RecordTable(TELEMETRY_SCHEMA, REFERENCE, ({**row, "value": "fast"},)), 10)
    with pytest.raises(FleetRecordError, match="not unique"):
        encode_table(RecordTable(TELEMETRY_SCHEMA, REFERENCE, (row, dict(row))), 10)


def _tampered(dataset: RecordDataset, files: dict[str, bytes], path: str, raw: bytes) -> str:
    changed = {**files, path: raw}
    with pytest.raises(FleetRecordError) as info:
        verify_record_dataset(dataset, changed.__getitem__)
    return str(info.value)


def test_verify_record_dataset_checks_hash_rows_tenants_order_and_counts() -> None:
    table = RecordTable(TELEMETRY_SCHEMA, REFERENCE, tuple(_rows(("a", 2), ("b", 2))))
    dataset, files = encode_table(table, part_rows=2)
    path = dataset.files[0].path
    assert "content_sha256" in _tampered(dataset, files, path, files[path] + b" ")
    item = dataset.files[0]

    def entry(raw: bytes, **changes) -> RecordDataset:
        import hashlib
        from dataclasses import replace
        fixed = replace(item, content_sha256=hashlib.sha256(raw).hexdigest(), **changes)
        return replace(dataset, files=(fixed, *dataset.files[1:]))

    one_row = files[path].splitlines(keepends=True)[0]
    assert "row_count" in _tampered(entry(one_row), files, path, one_row)
    spaced = files[path].replace(b'":', b'": ', 1)
    assert "canonical" in _tampered(entry(spaced), files, path, spaced)
    assert "tenants" in _tampered(entry(files[path], tenants=("b",)), files, path, files[path])
    bad = files[path].replace(b'"value":50.0', b'"value":"x"', 1)
    assert "invalid value" in _tampered(entry(bad), files, path, bad)
    swapped = b"".join(reversed(files[path].splitlines(keepends=True)))
    assert "sorted" in _tampered(entry(swapped), files, path, swapped)
    from dataclasses import replace
    with pytest.raises(FleetRecordError, match="row_count does not match"):
        verify_record_dataset(replace(dataset, row_count=5), files.__getitem__)
    moved = replace(dataset, files=(replace(item, path="records/x.jsonl"), *dataset.files[1:]))
    with pytest.raises(FleetRecordError, match="layout"):
        verify_record_dataset(moved, files.__getitem__)
    with pytest.raises(FleetRecordError, match="partition_by"):
        RecordDataset.from_dict({**dataset.to_dict(), "partition_by": ["vehicle_id"]})


# --- schemas ------------------------------------------------------------------------


def test_record_schemas_are_versioned_and_keyed_by_tenant_first() -> None:
    for schema in (TELEMETRY_SCHEMA, LEDGER_SCHEMA, DIAGNOSTIC_SCHEMA, *VARIANT_SCHEMAS.values()):
        assert schema.schema_version == "1.0"
        assert schema.row_key[0] == "tenant_id"
        assert RecordSchema.from_dict(schema.to_dict()) == schema
    assert VARIANT_SCHEMAS["telemetry_observation"].row_key == (
        "tenant_id", "vehicle_id", "channel", "ordinal", "delivery", "copy")
    assert VARIANT_SCHEMAS["fleet_fuel_transaction"].row_key == ("tenant_id", "id", "copy")
    assert MARK_COLUMN in VARIANT_SCHEMAS["fleet_toll_transaction"].by_name()
    assert record_type({"observation_id": "o"}) == "telemetry_observation"
    assert record_type({"entity_type": "fleet_toll_transaction"}) == "fleet_toll_transaction"


def test_a_record_schema_refuses_duplicate_columns_and_a_bad_row_key() -> None:
    tenant = Column("tenant_id", "string", False, "identity", "x")
    other = Column("other", "string", False, "identity", "x")
    with pytest.raises(ExportContractError, match="duplicate column"):
        RecordSchema("t", "1.0", ("tenant_id",), (tenant, tenant))
    with pytest.raises(ExportContractError, match="row_key"):
        RecordSchema("t", "1.0", ("other", "tenant_id"), (tenant, other))
    with pytest.raises(ExportContractError, match="row_key"):
        RecordSchema("t", "1.0", ("tenant_id",), (tenant, other))
    with pytest.raises(ExportContractError, match="MAJOR.MINOR"):
        RecordSchema("t", "1", ("tenant_id",), (tenant,))


def test_every_schema_column_and_attribute_column_is_documented() -> None:
    text = EXPORT_DOC.read_text(encoding="utf-8")
    documented = set(re.findall(r"`([a-z_]+)`", text))
    for schema in (TELEMETRY_SCHEMA, LEDGER_SCHEMA, DIAGNOSTIC_SCHEMA, *VARIANT_SCHEMAS.values()):
        assert schema.name in documented
        missing = {column.name for column in schema.columns} - documented
        assert not missing, (schema.name, missing)
    assert {column.name for column in EXPORT_ATTRIBUTES} <= documented
    assert "1.0" in text and EXPORT_CONTRACT_VERSION in text


# --- anomaly marks as provenance and allowances --------------------------------------


def test_only_duplication_is_declared_to_break_a_rule() -> None:
    assert set(av.ANOMALY_RULES) == set(ANOMALY_KIND_ORDER)
    assert av.anomaly_allowances() == (
        av.Allowance("anomaly:duplication", frozenset({"FLEET-T5"})),)


def test_marks_become_flags_of_their_subject() -> None:
    mark = {"kind": "duplication", "profile_id": "p", "anomaly_id": "a", "rule": "r",
            "original_record_id": "obs-1"}
    rows = [
        {"observation_id": "obs-1", MARK_COLUMN: []},
        {"observation_id": "obs-1", MARK_COLUMN: [mark]},
        {"observation_id": "obs-1", MARK_COLUMN: [{**mark, "kind": "delay"}]},
        {"entity_type": "fleet_fuel_transaction", "id": "f-1", MARK_COLUMN: [mark]},
        {"entity_type": "fleet_toll_transaction", "id": "t-1"},
    ]
    assert av.provenance(rows) == {
        ("fleet_fuel_transaction", "f-1"): ("anomaly:duplication",),
        ("telemetry", "obs-1"): ("anomaly:delay", "anomaly:duplication"),
    }


def test_a_flagged_duplicate_is_flagged_and_an_unflagged_one_is_a_violation() -> None:
    finding = Diagnostic("FLEET-T5", "telemetry", "obs-1", "ordinal 1 observed again")
    declared = {("telemetry", "obs-1"): ("anomaly:duplication",)}
    allowances = av.anomaly_allowances()
    assert classify([finding], allowances, declared)[0].verdict == FLAGGED
    assert classify([finding], allowances, {})[0].verdict == VIOLATION
    assert classify([finding], (), declared)[0].verdict == VIOLATION
    other = Diagnostic("TEL-INGESTION", "telemetry", "obs-1", "ingested before observed")
    assert classify([other], allowances, declared)[0].verdict == VIOLATION


def test_rows_convert_back_to_validator_records() -> None:
    observation = _observation(flags=("late",), delivery=1)
    row = {**observation.as_row(), MARK_COLUMN: [], "copy": 0}
    assert av.observation(row) == observation
    transaction = {"id": "f-1", "entity_type": "fleet_fuel_transaction", "tenant_id": "t",
                   "created_at": T0.isoformat(), "kind": "purchase", MARK_COLUMN: [], "copy": 1}
    entity = av.transaction_entity(transaction)
    assert (entity.id, entity.entity_type, entity.created_at) == (
        "f-1", "fleet_fuel_transaction", T0)
    assert entity.attributes == {"tenant_id": "t", "kind": "purchase"}


# --- the domain configuration hook ---------------------------------------------------


def test_anomalies_are_part_of_the_job_dataset_and_absent_from_json_when_empty() -> None:
    plain = FleetDomainConfig()
    assert "anomalies" not in plain.model_dump_json()
    assert plain.dataset().anomalies == {}
    declared = FleetDomainConfig(anomalies={"delay": 0.5})
    assert json.loads(declared.model_dump_json())["anomalies"] == {"delay": 0.5}
    assert declared.dataset().anomalies == {"delay": 0.5}
    assert FleetDomainConfig.model_validate_json(declared.model_dump_json()) == declared
    with pytest.raises(ValueError, match="unknown anomalies"):
        FleetDomainConfig(anomalies={"teleport": 0.5})
    with pytest.raises(ValueError):
        FleetDomainConfig(anomalies={"delay": 0.0})


# --- manifest contract 1.1 -----------------------------------------------------------


def _v1() -> dict:
    return json.loads((V1 / "fleet_manifest.json").read_text(encoding="utf-8"))


def _extended() -> tuple[dict, dict[str, bytes]]:
    """The 1.0 fixture with one reference diagnostic table: a minimal 1.1 manifest."""
    parsed = parse_fleet_manifest(_v1())
    diagnostic = {"rule": "UNRESOLVED-TRIP", "subject_type": "fleet_toll_transaction",
                  "subject_id": "x", "detail": "no trip", "verdict": "unresolved", "flags": [],
                  "tenant_id": "t", "position": 0}
    entry, files = encode_table(RecordTable(DIAGNOSTIC_SCHEMA, REFERENCE, (diagnostic,)), 10)
    summary = {"verdicts": {"violation": 0, "unresolved": 1, "flagged": 0}}
    extension = {"telemetry": {}, "anomaly_manifest": None,
                 "validation": {"reference": summary, "variants": {}, "allowances": []},
                 "partitioning": {"key": "tenant_id", "part_rows": 10}}
    built = build_fleet_manifest(parsed.config, parsed.exports, parsed.counts, parsed.producer,
                                 (entry,), extension)
    return built.to_dict(), files


def _reader(files: dict[str, bytes]):
    return lambda path: files[path] if path in files else (V1 / path).read_bytes()


def test_a_manifest_with_export_fields_is_1_1_and_round_trips() -> None:
    doc, files = _extended()
    assert doc["contract_version"] == EXPORT_CONTRACT_VERSION == "1.1"
    assert list(doc)[-5:] == ["records", *EXTENSION_FIELDS]
    manifest = parse_fleet_manifest(doc)
    assert manifest.to_dict() == doc
    verify_fleet_dataset(manifest, _reader(files))
    # The 1.0 fixture is unchanged by the minor.
    assert parse_fleet_manifest(_v1()).to_dict() == _v1()


@pytest.mark.parametrize(("change", "message"), [
    (lambda doc: doc.update(contract_version="1.0"), "export fields"),
    (lambda doc: [doc.pop(name) for name in ("records", *EXTENSION_FIELDS)]
     and doc.update(contract_version="1.1"), "needs the export fields"),
    (lambda doc: doc.pop("partitioning"), "malformed"),
    (lambda doc: doc["records"].append(copy.deepcopy(doc["records"][0])), "unique"),
])
def test_manifest_1_1_rules(change, message) -> None:
    doc, _ = _extended()
    change(doc)
    with pytest.raises(FleetManifestError, match=message):
        parse_fleet_manifest(doc)


def test_records_without_export_fields_are_refused() -> None:
    parsed = parse_fleet_manifest(_v1())
    entry, _ = encode_table(RecordTable(DIAGNOSTIC_SCHEMA, REFERENCE, ()), 10)
    with pytest.raises(FleetManifestError, match="needs the export fields"):
        build_fleet_manifest(parsed.config, parsed.exports, parsed.counts, parsed.producer,
                             (entry,))


def test_verify_cross_checks_tables_with_the_anomaly_and_validation_records() -> None:
    doc, files = _extended()
    doc["validation"]["reference"]["verdicts"]["unresolved"] = 2
    with pytest.raises(FleetManifestError, match="validation of reference"):
        verify_fleet_dataset(parse_fleet_manifest(doc), _reader(files))
    doc, files = _extended()
    doc["anomaly_manifest"] = {"variants": [{"variant": "combined", "rows": 3}]}
    with pytest.raises(FleetManifestError, match="variant combined"):
        verify_fleet_dataset(parse_fleet_manifest(doc), _reader(files))
    doc, files = _extended()
    path = doc["records"][0]["files"][0]["path"]
    with pytest.raises(FleetManifestError, match="content_sha256"):
        verify_fleet_dataset(parse_fleet_manifest(doc), _reader({path: files[path] + b"x"}))
