"""The Fleet export (#777) across adapters and at a larger volume.

The same configuration run on memory, SQLite and PostgreSQL exports the same bytes.
A PostgreSQL store has its own namespace, which is part of the run identity (export
contract, section 4), so the memory run is exported under that namespace to compare.
"""

from __future__ import annotations

import json
import os
from uuid import uuid4

import pytest

from sose.examples.fleet_management.export import (
    build_fleet_export,
    export_fleet_dataset,
    read_fleet_dataset,
)
from sose.persistence.memory import MemoryPersistence
from tests.support.fleet_export import run_fleet, tree

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
PART_ROWS = 400


def _sqlite(tmp_path):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    return SQLiteIncrementalPersistence(tmp_path / f"fleet-export-{uuid4().hex[:8]}.sqlite")


def _postgres(tmp_path):
    from sose.persistence.postgres import PostgresPersistence

    return PostgresPersistence(DSN, namespace=f"fleet_export_{uuid4().hex[:12]}")


@pytest.mark.parametrize("opener", [
    pytest.param(_sqlite, id="sqlite"),
    pytest.param(_postgres, id="postgres",
                 marks=pytest.mark.skipif(not DSN, reason="SOSE_TEST_POSTGRES_DSN required")),
])
def test_every_adapter_exports_the_bytes_of_the_memory_run(opener, tmp_path) -> None:
    store = opener(tmp_path)
    try:
        job = run_fleet(store)
        namespace = getattr(store, "namespace", None)
        exported = export_fleet_dataset(job, tmp_path / "adapter", part_rows=PART_ROWS)
        reference = export_fleet_dataset(run_fleet(MemoryPersistence()), tmp_path / "memory",
                                         part_rows=PART_ROWS, namespace=namespace)
        assert exported.path.name == reference.path.name
        assert tree(exported.path) == tree(reference.path)
        read_fleet_dataset(exported.path)
    finally:
        close = getattr(store, "close", None)
        if close is not None:
            close()


LARGER = {"population": {"tenants": 4, "fleets_per_tenant": 1, "vehicles_per_fleet": 5,
                         "drivers_per_fleet": 5},
          "anomalies": {"absence": 0.02, "delay": 0.1, "duplication": 0.05}}
LARGER_WORKLOAD = {"arrival": {"kind": "poisson", "rate": 10, "per": "PT1H"},
                   "horizon": {"max_cases": 200}}


@pytest.mark.slow
def test_a_larger_profile_is_partitioned_by_tenant_and_reproducible(tmp_path) -> None:
    job = run_fleet(config=LARGER, workload=LARGER_WORKLOAD, triggers=24, transactions=False)
    result = export_fleet_dataset(job, tmp_path / "a", part_rows=2_000)
    doc = json.loads((result.path / "fleet_manifest.json").read_bytes())
    tables = {(item["name"], item["variant"]): item for item in doc["records"]}
    telemetry = tables[("telemetry_observation", "reference")]
    assert telemetry["row_count"] > 5_000
    files = telemetry["files"]
    assert len(files) >= 3 and all(item["row_count"] <= 2_000 for item in files)
    # Parts follow tenant order; a tenant spans parts only when it alone passes part_rows.
    tenants = [tenant for item in files for tenant in item["tenants"]]
    assert tenants == sorted(tenants)
    assert set(tenants) == {row["tenant_id"] for row in [
        json.loads((result.path / item["path"]).read_bytes().splitlines()[0]) for item in files]}
    assert doc["validation"]["reference"]["ok"]
    for name, summary in doc["validation"]["variants"].items():
        assert summary["verdicts"]["violation"] == 0, name
    read_fleet_dataset(result.path)
    again = build_fleet_export(job, part_rows=2_000)
    assert {**again.files, "fleet_manifest.json": again.manifest_json()} == tree(result.path)
