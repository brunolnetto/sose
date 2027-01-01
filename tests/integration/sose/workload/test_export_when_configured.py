"""#1067: a configured feature's opt-in columns are exported at every cut.

#1041 emitted a ``when_observed`` column only once an entity carried it, so the
column set of one run changed between cuts (``warehouse_replenishment.cancelled_at``
was absent from a P2P run without a decline). A domain's ``configured_columns``
names the columns its configuration turns on; ``export_job`` emits them at every
cut, all null before the feature writes them. A run without the feature keeps
the bytes of the static declarations.
"""

from __future__ import annotations

import json

from sose.examples.logistics.intake_chart import READING
from sose.examples.storefront.foundation import ORDER, SESSION
from sose.examples.warehouse_management.network_chart import REPLENISHMENT_TYPE
from sose.persistence.memory import MemoryPersistence
from sose.sinks.canonical_export import export_job, export_run
from tests.support import fulfillment_network, procured_network, storefront_delivery
from tests.support.storefront import COMPRESSED, WORKLOAD, run


def _tree(root) -> dict[str, bytes]:
    return {str(path.relative_to(root)): path.read_bytes() for path in sorted(root.rglob("*")) if path.is_file()}


def _static(job, root):
    """The export of the static declarations, as before #1067."""
    return export_run(job.persistence, job.domain_persistence, job_id=job.job_id, root=root,
                      attribute_columns=job.definition.export_attributes)


def _column(result, dataset: str, name: str) -> list:
    """The values of column ``name`` in ``dataset``; refused if the column is absent."""
    schema = result.manifest.schemas()[dataset]
    assert name in schema.by_name(), f"{dataset} has no {name} column"
    entry = next(e for e in result.manifest.datasets if e.schema.name == dataset)
    return [json.loads(line)[name] for line in (result.path / entry.path).read_text("utf-8").splitlines()]


def test_a_p2p_network_exports_the_decline_columns_before_any_decline(tmp_path):
    """The consumer's case: purchasing is set and nothing was cancelled at the cut."""
    quartet = procured_network.run(MemoryPersistence(), triggers=9)
    result = export_job(quartet.management, tmp_path / "configured")
    dataset = f"entity.{REPLENISHMENT_TYPE}"
    for name in ("cancelled_at", "retry_at"):
        values = _column(result, dataset, name)
        assert values and set(values) == {None}
    assert "cancelled_at" not in _static(quartet.management, tmp_path / "static").manifest.schemas()[
        dataset].by_name()


def test_a_network_without_purchasing_exports_the_bytes_of_the_static_declarations(tmp_path):
    trio = fulfillment_network.run(MemoryPersistence(), triggers=12)
    export_job(trio.management, tmp_path / "configured")
    _static(trio.management, tmp_path / "static")
    assert _tree(tmp_path / "configured") == _tree(tmp_path / "static")


def test_route_exceptions_export_the_reason_before_the_first_problem(tmp_path):
    chain = storefront_delivery.run(MemoryPersistence(), triggers=15, logistics=storefront_delivery.EXCEPTIONS)
    values = _column(export_job(chain.logistics, tmp_path), f"entity.{READING}", "reason")
    assert values and set(values) == {None}


def test_logistics_without_route_exceptions_exports_no_reason(tmp_path):
    chain = storefront_delivery.run(MemoryPersistence(), triggers=15)
    result = export_job(chain.logistics, tmp_path / "configured")
    assert "reason" not in result.manifest.schemas()[f"entity.{READING}"].by_name()
    _static(chain.logistics, tmp_path / "static")
    assert _tree(tmp_path / "configured") == _tree(tmp_path / "static")


def test_storefront_exports_its_configured_columns_at_every_cut(tmp_path):
    config = {**COMPRESSED, "delivery_promise": {},
              "accounts": {"size": 6, "closure_probability": 0.5, "closed_account_visits": "leave"}}
    job = run(MemoryPersistence(), config=config, ticks=2, workload=WORKLOAD)
    result = export_job(job, tmp_path)
    assert set(_column(result, f"entity.{SESSION}", "closed_account_id")) == {None}
    assert "account_id" in result.manifest.schemas()[f"entity.{SESSION}"].by_name()


def test_storefront_without_features_exports_the_bytes_of_the_static_declarations(tmp_path):
    job = run(MemoryPersistence(), config=COMPRESSED, ticks=12, workload=WORKLOAD)
    export_job(job, tmp_path / "configured")
    _static(job, tmp_path / "static")
    assert _tree(tmp_path / "configured") == _tree(tmp_path / "static")


def test_a_canonical_storefront_run_with_the_workload_blocks_keeps_its_bytes(tmp_path):
    """Accounts and promises are read by workload mode only: a canonical run exports no such column."""
    config = {**COMPRESSED, "delivery_promise": {}, "accounts": {"size": 6}}
    job = run(MemoryPersistence(), config=config, ticks=12)
    result = export_job(job, tmp_path / "configured")
    for dataset in (f"entity.{SESSION}", f"entity.{ORDER}"):
        columns = result.manifest.schemas()[dataset].by_name()
        assert "account_id" not in columns and "promised_delivery_at" not in columns
    _static(job, tmp_path / "static")
    assert _tree(tmp_path / "configured") == _tree(tmp_path / "static")
