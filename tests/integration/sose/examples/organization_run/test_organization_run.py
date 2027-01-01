"""#1078: any declared organization runs, exports with every reference resolved, and resumes.

The minimal test organization (``tests.support.organization_run``) has two
boundaries of existing contracts; the commerce organization, run by the new
command, writes the bytes of ``sose commerce-export``.
"""

from __future__ import annotations

import hashlib
import json

import pytest

from sose.cli import run_cli
from sose.examples.commerce_run import generate_commerce_export
from sose.examples.organization_run import admit, generate_organization_export, verify_export
from sose.persistence.memory import MemoryPersistence
from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence
from tests.support.commerce_run import TINY
from tests.support.organization_run import CONFIG, DECLARATION

COMMIT = "0" * 40


def _hashes(directory) -> dict[str, str]:
    return {path.relative_to(directory).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(directory.rglob("*")) if path.is_file()}


@pytest.fixture(scope="module")
def organization():
    return admit(str(DECLARATION))


@pytest.fixture(scope="module")
def continuous(organization, tmp_path_factory):
    output = tmp_path_factory.mktemp("continuous")
    return output, generate_organization_export(organization, CONFIG, output, commit=COMMIT)


def test_the_minimal_organization_exports_with_every_reference_resolved(organization, continuous):
    output, result = continuous
    assert len(organization.definition.boundaries) == 2
    assert result.complete and result.static_fingerprint == organization.static_fingerprint
    manifest = json.loads((output / "organization-manifest.json").read_text())
    assert manifest == result.manifest and manifest["kind"] == "sose.organization_export"
    assert [c["component_id"] for c in manifest["components"]] == ["storefront", "warehouse_fulfillment",
                                                                   "logistics"]
    report = json.loads((output / "references.json").read_text())
    assert report["dangling"] == 0 and report["checked"] > 0
    # Only the two boundaries' checks: no network, no P2P, no delivery notice.
    for rule in ("warehouse_storefront_order.storefront_order_id", "logistics_delivery.warehouse_shipment_id",
                 "warehouse_shipment.items", "shipped warehouse_shipment reached logistics",
                 "released storefront_order reached fulfillment", "logistics_route_reading.causation_id"):
        assert report["rules"][rule]["checked"] > 0, rule
    assert not any(rule.startswith(("warehouse_stock", "p2p_")) or "network" in rule for rule in report["rules"])
    assert set(report["known_limitations"]) == {"released_in_the_last_tick",
                                                 "storefront_delivered_before_carrier"}
    assert verify_export(organization, output) == manifest


def test_a_restart_on_sqlite_writes_the_files_of_a_continuous_run(organization, continuous, tmp_path):
    state, output = tmp_path / "run.sqlite3", tmp_path / "out"
    for max_triggers, expected in ((5, (False, 5, 5)), (None, (True, 11, 16))):
        store = SQLiteIncrementalPersistence(state)
        try:
            result = generate_organization_export(organization, CONFIG, output, persistence=store,
                                                  max_triggers=max_triggers, commit=COMMIT)
        finally:
            store.close()
        assert (result.complete, result.triggers_run, result.next_tick) == expected
    assert _hashes(output) == _hashes(continuous[0])


def test_a_store_of_another_organization_run_is_refused(organization, tmp_path):
    store = MemoryPersistence()
    generate_organization_export(organization, CONFIG, tmp_path / "a", persistence=store, max_triggers=1)
    with pytest.raises(ValueError, match="another seed"):
        generate_organization_export(organization, {**CONFIG, "root_seed": 1}, tmp_path / "b", persistence=store)


def test_the_new_command_writes_the_bytes_of_commerce_export(tmp_path, capsys):
    config = tmp_path / "tiny.json"
    config.write_text(json.dumps(TINY))
    argv = ["organization-export", "--organization", "commerce", "--config", str(config),
            "--output", str(tmp_path / "new")]
    assert run_cli(argv) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["complete"] and printed["references"]["dangling"] == 0
    assert printed["static_fingerprint"] == admit("commerce").static_fingerprint
    generate_commerce_export(TINY, tmp_path / "old")
    assert _hashes(tmp_path / "new") == _hashes(tmp_path / "old")
