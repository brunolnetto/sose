"""#968 (1.0 readiness §1): the public ``sose.api`` surface is frozen and light.

``docs/architecture/public-api.v1.json`` records every name of ``sose.api.__all__``
with its kind, its signature and the signatures of its public members. A fresh
snapshot must equal it: an addition, a removal or a signature change fails here
until it is reviewed and the snapshot regenerated with::

    python -c "from tests.support.public_api_surface import write; write()"

Removals and signature changes need a deprecation cycle (release-policy.md,
ADR-0011); additions are compatible but must be reviewed.

The facade must also stay import-light: importing ``sose.api`` must not import an
optional backend (pyproject extras) in a fresh interpreter.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from sose import api
from tests.support import public_api_surface as surface

ROOT = Path(__file__).resolve().parents[4]

# Top-level modules installed only by optional extras (pyproject.toml), plus SOSE's
# own SimPy backend adapters, which import simpy.
OPTIONAL_BACKEND_MODULES = (
    "simpy",
    "duckdb",
    "psycopg",
    "psycopg_pool",
    "clickhouse_connect",
    "databricks",
    "snowflake",
    "cryptography",
    "sose.backends.simpy",
    "sose.backends.simpy_containers",
    "sose.backends.simpy_preemptive",
    "sose.backends.simpy_resources",
    "sose.backends.simpy_stores",
)


@pytest.fixture(scope="module")
def live() -> dict:
    return surface.collect()


def test_committed_snapshot_matches_the_live_public_surface(live):
    committed = surface.load()
    assert committed == live, surface.stale_message(committed, live)


def test_snapshot_covers_exactly_the_exported_names(live):
    assert list(live["names"]) == sorted(api.__all__)
    assert live["schema_version"] == surface.SCHEMA_VERSION


def test_committed_snapshot_is_canonical_json():
    text = surface.SNAPSHOT_JSON.read_text(encoding="utf-8")
    assert text == surface.dumps(json.loads(text)), surface.REGENERATE


def test_every_class_and_function_has_a_rendered_signature(live):
    missing = [name for name, entry in live["names"].items()
               if entry["kind"] not in {"protocol", "enum"} and not entry.get("signature")]
    assert missing == []


def test_snapshot_is_free_of_process_specific_text():
    text = surface.SNAPSHOT_JSON.read_text(encoding="utf-8")
    assert " at 0x" not in text
    assert "typing." not in text


def test_stale_message_classifies_and_points_at_policy_and_regeneration(live):
    changed = json.loads(json.dumps(live))
    first, second = list(changed["names"])[:2]
    del changed["names"][first]
    changed["names"][second]["signature"] = "(changed) -> None"
    changed["names"]["NewPublicThing"] = {"kind": "function", "signature": "() -> None"}

    additions, removals, changes = surface.drift(live, changed)
    assert additions == ["NewPublicThing"]
    assert first in removals
    assert second in changes

    message = surface.stale_message(live, changed)
    assert "deprecation cycle" in message
    assert "release-policy.md" in message
    assert "compatible" in message and "reviewed" in message
    assert surface.REGENERATE in message
    assert f"removed: {first}" in message
    assert f"changed: {second}" in message
    assert "added: NewPublicThing" in message


def test_member_level_drift_is_reported_by_qualified_name(live):
    changed = json.loads(json.dumps(live))
    members = changed["names"]["Engine"]["members"]
    name = min(members)
    members[name] = {"kind": "method", "signature": "(self, extra) -> None"}
    assert surface.drift(live, changed) == ([], [], [f"Engine.{name}"])


def test_signature_rendering_is_version_independent():
    import typing

    assert surface.type_text(typing.Optional[int]) == "int | None"  # noqa: UP045
    assert surface.type_text(typing.Union[int, str]) == "int | str"  # noqa: UP007
    assert surface.type_text(int | None) == "int | None"
    assert surface.type_text(typing.Literal["a", "b"]) == "Literal['a', 'b']"
    assert surface.type_text("Iterator['MemoryPersistence']") == "Iterator[MemoryPersistence]"
    assert surface.type_text("Literal['domain']") == "Literal['domain']"
    assert surface._default_text(frozenset({"tick_step", "random_seed"})) == (
        "frozenset({'random_seed', 'tick_step'})")
    assert surface._default_text(object()) == "<object object>"


def test_importing_the_facade_does_not_import_optional_backends():
    probe = (
        "import json, sys\n"
        "import sose.api\n"
        f"optional = {OPTIONAL_BACKEND_MODULES!r}\n"
        "loaded = sorted(m for m in sys.modules\n"
        "                if any(m == o or m.startswith(o + '.') for o in optional))\n"
        "print(json.dumps(loaded))\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", probe], capture_output=True, text=True, check=True,
        env={"PYTHONPATH": str(ROOT / "src"), "PATH": ""}, cwd=ROOT,
    )
    loaded = json.loads(result.stdout.strip().splitlines()[-1])
    assert loaded == [], (
        f"`import sose.api` imported optional backend modules {loaded}; optional "
        "backends must stay opt-in (pyproject extras) and load only when selected.")
