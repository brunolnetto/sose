"""#990: the release upgrade gate's Resource, Store, Container and preemption fixture.

The gate (``scripts/check_release_upgrade.py``) runs these scripts under two wheels:
``WRITE_PREVIOUS_RECORDS`` under the previous minor, ``VERIFY_CURRENT_RECORDS`` under
the release candidate. Here both run on this tree, so a change that breaks the fixture
fails before release time, and the verifier is shown to refuse a changed record.
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
SCRIPT = ROOT / "scripts" / "check_release_upgrade.py"


def _gate():
    spec = importlib.util.spec_from_file_location("check_release_upgrade", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(code: str, *args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(ROOT / "src"), str(ROOT)]))
    return subprocess.run([sys.executable, "-c", code, *args], text=True,
                          capture_output=True, env=env, check=False)


@pytest.fixture(scope="module")
def written(tmp_path_factory):
    gate = _gate()
    database = tmp_path_factory.mktemp("upgrade") / "previous.sqlite3"
    result = _run(gate.WRITE_PREVIOUS_RECORDS, str(database))
    assert result.returncode == 0, result.stderr
    return gate, database, json.loads(result.stdout)


def test_previous_run_leaves_every_record_kind_in_a_terminal_state(written):
    _, _, payload = written
    records = payload["records"]
    for name in ("resource_reservations", "resource_demands", "store_items",
                 "store_get_requests", "store_get_results", "container_states",
                 "container_operation_results", "preemptive_resource_reservations",
                 "preemptive_resource_demands", "resource_preemption_results"):
        assert len(records[name]) == 1, name
    # The released grant leaves no durable record; intents are transient.
    for name in ("resource_release_intents", "store_put_intents",
                 "container_operation_intents"):
        assert records[name] == [], name


def test_a_changed_record_is_refused(written, tmp_path):
    gate, _, payload = written
    tampered = json.loads(json.dumps(payload))
    tampered["records"]["resource_preemption_results"] = ["{}"]
    copy = tmp_path / "copy.sqlite3"
    copy.write_bytes(written[1].read_bytes())  # the verifier mutates its database
    result = _run(gate.VERIFY_CURRENT_RECORDS, str(copy), json.dumps(tampered))
    assert result.returncode != 0
    assert "records changed across the upgrade: ['resource_preemption_results']" in (
        result.stderr)


def test_current_runtime_reopens_the_records_unchanged_and_finishes_them(written, tmp_path):
    gate, database, payload = written
    copy = tmp_path / "copy.sqlite3"
    copy.write_bytes(database.read_bytes())
    result = _run(gate.VERIFY_CURRENT_RECORDS, str(copy), json.dumps(payload))
    assert result.returncode == 0, result.stderr
    assert ("15 resource, store, container and preemption records across 14 of 17 "
            "collections") in result.stdout
