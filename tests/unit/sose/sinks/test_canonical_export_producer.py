"""#751: entity and state_entry datasets over hand-built stores (contract sections 5, 6, 12)."""
from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from sose.export import (
    AttributeColumn,
    Column,
    ExportContractError,
    parse_manifest,
    validate_dataset_file,
)
from sose.jobs.model import OrganizationJobAttestation
from sose.sinks.canonical_export import export_run
from sose.sinks.canonical_export.attributes import export_value
from sose.sinks.canonical_export.producer import run_namespace
from sose.sinks.canonical_export.run import select_run
from tests.support.canonical_export import OWNER, T0, Store, entity, state, transition

REOPENED = (
    transition("c1", "new", "open", tick=0),
    transition("c1", "open", "in_progress", tick=1, minutes=60),
    transition("c1", "in_progress", "open", tick=1, minutes=90, trigger="reopen"),
    transition("c1", "open", "in_progress", tick=2, minutes=120),
)


def _export(tmp_path, store, *, columns=(), namespace=None, job_id=OWNER):
    result = export_run(store, store, job_id=job_id, root=tmp_path, attribute_columns=columns,
                        namespace=namespace)
    manifest = parse_manifest(json.loads((result.path / "manifest.json").read_text("utf-8")))
    rows = {entry.schema.name: validate_dataset_file(
        entry, (result.path / entry.path).read_bytes(), run=manifest.run.run_id,
    ) for entry in manifest.datasets}
    return manifest, rows


def _store(*entities, events=REOPENED, **kwargs):
    return Store(states=[state()], events=events, entities=entities or [entity("c1")], **kwargs)


def test_re_entries_keep_their_ordinals_and_the_initial_state_has_no_row(tmp_path):
    _, rows = _export(tmp_path, _store())
    entries = [(r["state"], r["entry_ordinal"], r["entered_tick"], r["from_state"])
               for r in rows["state_entry.case"]]
    assert entries == [("in_progress", 1, 1, "open"), ("in_progress", 2, 2, "open"),
                       ("open", 1, 0, "new"), ("open", 2, 1, "in_progress")]
    assert "new" not in {r["state"] for r in rows["state_entry.case"]}
    assert {r["source_event_id"] for r in rows["state_entry.case"]} == {e.event_id for e in REOPENED}
    assert rows["state_entry.case"][2]["entered_at"] == T0.isoformat()


def test_ordinals_follow_tick_then_event_log_order():
    late_first = (transition("c1", "a", "b", tick=2, minutes=1),
                  transition("c1", "b", "b", tick=1, minutes=2))
    records = select_run(late_first, _store(), owner_id=OWNER)
    assert [event.tick for _, event in records.transitions] == [1, 2]
    assert records.source_event_offsets == {"from": 0, "to": 2}


def test_only_the_owners_entities_are_exported_and_sose_types_never(tmp_path):
    events = (*REOPENED, transition("c2", "new", "open", owner="job-b"),
              transition("cursor", "a", "b", entity_type="sose.workload_cursor"))
    store = _store(entity("c1"), entity("c2"), entity("cursor", "sose.workload_cursor"),
                   events=events)
    manifest, rows = _export(tmp_path, store)
    assert [entry.schema.name for entry in manifest.datasets] == ["entity.case", "job_trigger",
                                                                   "state_entry.case"]
    assert [r["entity_id"] for r in rows["entity.case"]] == ["c1"]
    assert manifest.run.owner_id == OWNER and manifest.cut.source_event_offsets == {"from": 0,
                                                                                     "to": 4}


def test_an_entity_another_owner_also_transitioned_is_refused(tmp_path):
    events = (*REOPENED, transition("c1", "in_progress", "done", owner="job-b"))
    with pytest.raises(ExportContractError, match="another owner"):
        _export(tmp_path, _store(events=events))


def test_a_transition_without_a_tick_or_entity_is_refused(tmp_path):
    with pytest.raises(ExportContractError, match="no tick"):
        _export(tmp_path, _store(events=(transition("c1", "a", "b", tick=None),)))
    with pytest.raises(ExportContractError, match="missing entity"):
        _export(tmp_path, _store(entity("other")))


def test_a_run_without_transitions_exports_only_its_empty_job_trigger_dataset(tmp_path):
    manifest, rows = _export(tmp_path, _store(events=()))
    assert [entry.schema.name for entry in manifest.datasets] == ["job_trigger"]
    assert rows == {"job_trigger": []}
    assert manifest.cut.source_event_offsets == {"from": 0, "to": 0}


@pytest.mark.parametrize("changes", [{"active_trigger_id": "t1"}, {"phase": "advance"},
                                     {"active_batch_trigger_id": "b", "active_batch_total_ticks": 1}])
def test_only_a_committed_cut_is_exported(tmp_path, changes):
    store = Store(states=[state(**changes)], events=REOPENED, entities=[entity("c1")])
    with pytest.raises(ExportContractError, match="unfinished trigger"):
        _export(tmp_path, store)
    with pytest.raises(ExportContractError, match="not initialized"):
        _export(tmp_path, store, job_id="missing")


def test_attribute_columns_are_declared_or_inferred(tmp_path):
    entities = [entity("c1", priority="high", effort=2.5, flags=[1], arrived_at=T0.isoformat(),
                       vip=True, opened=T0),
                entity("c2", priority=None, effort=1.0, flags=(2,), arrived_at=T0.isoformat(),
                       vip=False, opened=T0)]
    events = (transition("c1", "a", "b"), transition("c2", "a", "b"))
    declared = (AttributeColumn("case", "arrived_at", "timestamp"),
                AttributeColumn("other", "arrived_at", "string"))
    manifest, rows = _export(tmp_path, _store(*entities, events=events), columns=declared)
    columns = {c.name: (c.type, c.nullable, c.role, c.source)
               for c in manifest.schemas()["entity.case"].columns}
    assert columns["arrived_at"] == ("timestamp", False, "authoritative", "entity.attributes")
    assert columns["priority"] == ("string", True, "authoritative", "entity.attributes")
    assert (columns["effort"][0], columns["flags"][0], columns["vip"][0],
            columns["opened"][0]) == ("number", "json", "boolean", "timestamp")
    names = [c.name for c in manifest.schemas()["entity.case"].columns]
    assert names[:7] == ["run_id", "entity_id", "state", "version", "created_at", "updated_at",
                         "arrived_at"] and names[-1] == "batch_id"
    assert rows["entity.case"][1]["flags"] == [2] and rows["entity.case"][1]["priority"] is None


@pytest.mark.parametrize(("values", "match"), [
    ((1, "one"), "cannot infer one column type"),
    ((1, 1.5), "cannot infer one column type"),
    ((None, None), "only nulls"),
    ((object(), object()), "unsupported attribute value type"),
])
def test_an_attribute_without_one_inferable_type_fails_the_export(tmp_path, values, match):
    entities = [entity("c1", size=values[0]), entity("c2", size=values[1])]
    events = (transition("c1", "a", "b"), transition("c2", "a", "b"))
    with pytest.raises(ExportContractError, match=match):
        _export(tmp_path, _store(*entities, events=events))
    assert not any(tmp_path.rglob("manifest.json"))


@pytest.mark.parametrize(("column", "value", "match"), [
    (AttributeColumn("case", "size", "integer"), "7", "does not fit"),
    (AttributeColumn("case", "size", "integer"), None, "not nullable"),
    (AttributeColumn("case", "size", "timestamp"), "2026-01-05T00:00:00", "timezone-aware"),
    (AttributeColumn("case", "size", "timestamp"), "2026-01-05T00:00:00Z", "isoformat"),
    (AttributeColumn("case", "size", "timestamp"), "yesterday", "not a timestamp"),
    (AttributeColumn("case", "size", "timestamp"), 5, "not a timestamp"),
    (AttributeColumn("case", "size", "json"), {"at": T0}, "not plain JSON"),
    (AttributeColumn("case", "size", "number"), float("nan"), "does not fit"),
])
def test_a_value_that_does_not_fit_its_declared_column_fails(tmp_path, column, value, match):
    store = _store(entity("c1", size=value), events=(transition("c1", "a", "b"),))
    with pytest.raises(ExportContractError, match=match):
        _export(tmp_path, store, columns=(column,))


def test_an_attribute_named_like_a_reserved_column_fails(tmp_path):
    store = _store(entity("c1", version=3), events=(transition("c1", "a", "b"),))
    with pytest.raises(ExportContractError, match="reserved columns"):
        _export(tmp_path, store)


def test_declared_nullable_columns_accept_missing_values():
    column = Column("x", "timestamp", True, "authoritative", "entity.attributes")
    assert export_value("x", column, None) is None
    aware = datetime(2026, 1, 1, tzinfo=UTC)
    assert export_value("x", column, aware) == aware.isoformat()


def test_the_manifest_carries_run_provenance_and_the_organization(tmp_path):
    attestation = OrganizationJobAttestation(
        organization_id="org", definition_fingerprint="f" * 64, config_epoch=2,
        component_id="component", owner_id=OWNER, domain_name="demo",
    )
    store = Store(states=[state(organization_attestation=attestation, workload_json="{}")],
                  events=REOPENED, entities=[entity("c1")])
    manifest, _ = _export(tmp_path, store)
    assert manifest.run.organization == {"organization_id": "org", "component_id": "component",
                                         "definition_fingerprint": "f" * 64, "config_epoch": 2}
    assert manifest.run.workload_sha256 is not None
    assert manifest.cut.logical_time == state().logical_time.isoformat()


def test_the_store_namespace_joins_the_run_identity(tmp_path):
    default, _ = _export(tmp_path / "a", _store())
    named, _ = _export(tmp_path / "b", _store(), namespace="lab")
    assert default.run.store_namespace == "sose" and named.run.store_namespace == "lab"
    assert default.run.run_id != named.run.run_id
    assert run_namespace(Store(namespace="pg"), "pg") == "pg"
    with pytest.raises(ExportContractError, match="cannot be exported as"):
        run_namespace(Store(namespace="pg"), "other")
    with pytest.raises(ExportContractError, match="non-empty"):
        run_namespace(Store(), "")
