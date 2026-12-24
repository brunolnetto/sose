"""#968 (1.0 readiness §1): the public ``sose.api`` surface is frozen and light.

``docs/architecture/public-api.v1.json`` records every name of ``sose.api.__all__``
with its kind, its signature and the signatures of its public members. A fresh
snapshot must equal it: an addition, a removal or a signature change fails here
until it is reviewed and the snapshot regenerated with::

    python -c "from tests.support.public_api_surface import write; write()"

Removals and signature changes need a deprecation cycle (release-policy.md,
ADR-0011); additions are compatible but must be reviewed. From v0.14.0 until 1.0
(#983) a removal or incompatible change against the frozen adoption baseline in
``docs/architecture/public-api-adoption.v1.json`` also needs a recorded reason there.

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
    assert f"removed (needs deprecation cycle): {first}" in message
    assert f"changed (needs deprecation cycle): {second}" in message
    assert "added (compatible: review): NewPublicThing" in message


def _with_signature(live: dict, signature: str) -> dict:
    changed = json.loads(json.dumps(live))
    changed["names"]["scheduled_trigger_id"]["signature"] = signature
    return changed


def test_appended_defaulted_parameters_are_a_compatible_extension(live):
    old = live["names"]["scheduled_trigger_id"]["signature"]
    assert old == "(job_id: str, scheduled_for: datetime) -> str"
    for extended in ("(job_id: str, scheduled_for: datetime, salt: str = '') -> str",
                     "(job_id: str, scheduled_for: datetime, *, salt: str = 'a,b') -> str"):
        changed = _with_signature(live, extended)
        _, _, changes = surface.drift(live, changed)
        assert surface.classify_changes(live, changed, changes) == (["scheduled_trigger_id"], [])
        message = surface.stale_message(live, changed)
        assert "changed (compatible extension: review): scheduled_trigger_id" in message
        assert "needs deprecation cycle" not in message


def test_incompatible_signature_changes_need_a_deprecation_cycle(live):
    for broken in (
        "(job_id: str, scheduled_for: datetime, salt: str) -> str",  # new required
        "(job_id: str, salt: str = '', scheduled_for: datetime = None) -> str",  # inserted
        "(job_id: str, *, scheduled_for: datetime) -> str",  # kind changed
        "(job_id: str, scheduled_for: datetime = None) -> str",  # default changed
        "(job_id: int, scheduled_for: datetime) -> str",  # retyped
        "(job_id: str) -> str",  # removed
        "(job_id: str, scheduled_for: datetime) -> bytes",  # return changed
    ):
        changed = _with_signature(live, broken)
        _, _, changes = surface.drift(live, changed)
        assert surface.classify_changes(live, changed, changes) == ([], ["scheduled_trigger_id"]), broken
        assert ("changed (needs deprecation cycle): scheduled_trigger_id"
                in surface.stale_message(live, changed))


def test_init_false_dataclass_fields_are_frozen(live):
    members = live["names"]["SimulationContext"]["members"]
    for name in ("entities", "commands", "events", "schedules", "transitions", "scenarios",
                 "statecharts"):
        assert members[name]["kind"] == "attribute"
        assert members[name]["annotation"]
    assert members["statecharts"]["annotation"] == "StateChartFactory | None"
    assert "clock" not in members  # init=True: frozen by the constructor signature

    removed = json.loads(json.dumps(live))
    del removed["names"]["SimulationContext"]["members"]["schedules"]
    assert surface.drift(live, removed) == ([], ["SimulationContext.schedules"], [])

    retyped = json.loads(json.dumps(live))
    retyped["names"]["SimulationContext"]["members"]["schedules"]["annotation"] = "object"
    _, _, changes = surface.drift(live, retyped)
    assert changes == ["SimulationContext.schedules"]
    assert surface.classify_changes(live, retyped, changes) == ([], changes)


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


def test_generator_records_init_false_fields_of_a_dataclass():
    from dataclasses import dataclass, field

    def build(annotation: type, keep: bool) -> type:
        namespace = {"__module__": "sose.api", "__annotations__": {"clock": int},
                     "clock": field()}
        if keep:
            namespace["__annotations__"]["entities"] = annotation
            namespace["entities"] = field(init=False)
        return dataclass(type("Context", (), namespace))

    base = surface.describe(build(int, keep=True))
    assert base["signature"] == "(clock: int) -> None"
    assert base["members"] == {"entities": {"kind": "attribute", "annotation": "int"}}
    assert surface.describe(build(str, keep=True))["members"]["entities"]["annotation"] == "str"
    assert surface.describe(build(int, keep=False))["members"] == {}


def test_widening_a_persistence_parameter_to_its_core_is_a_compatible_change() -> None:
    old = "(*, persistence: Persistence, owner_id: str) -> None"
    assert surface.is_compatible_extension(
        old, "(*, persistence: PersistenceCore, owner_id: str) -> None")
    assert surface.is_compatible_extension(
        "(uow: UnitOfWork = None) -> int", "(uow: UnitOfWorkCore = None) -> int")
    for broken in (
        "(*, persistence: MemoryPersistence, owner_id: str) -> None",  # not a widening
        "(*, persistence: PersistenceCore = None, owner_id: str) -> None",  # default added
        "(*, owner: PersistenceCore, owner_id: str) -> None",  # renamed
    ):
        assert not surface.is_compatible_extension(old, broken), broken
    # Narrowing, and any return change, stay incompatible.
    assert not surface.is_compatible_extension(
        "(p: PersistenceCore) -> None", "(p: Persistence) -> None")
    assert not surface.is_compatible_extension("() -> Persistence", "() -> PersistenceCore")


def test_a_widened_protocol_member_parameter_stays_incompatible(live) -> None:
    """Implementers of a protocol would have to accept more: no widening exception."""
    changed = json.loads(json.dumps(live))
    member = changed["names"]["PersistenceCore"]["members"]["transaction"]
    old_signature = member["signature"]
    member["signature"] = old_signature.replace("(self)", "(self, uow: UnitOfWork)")
    widened = json.loads(json.dumps(changed))
    widened["names"]["PersistenceCore"]["members"]["transaction"]["signature"] = (
        old_signature.replace("(self)", "(self, uow: UnitOfWorkCore)"))
    _, _, changes = surface.drift(changed, widened)
    assert changes == ["PersistenceCore.transaction"]
    assert surface.classify_changes(changed, widened, changes) == ([], changes)
    # The same widening on a plain function parameter is compatible.
    function = _with_signature(live, "(job_id: Persistence, scheduled_for: datetime) -> str")
    target = _with_signature(live, "(job_id: PersistenceCore, scheduled_for: datetime) -> str")
    _, _, changes = surface.drift(function, target)
    assert surface.classify_changes(function, target, changes) == (["scheduled_trigger_id"], [])


# --- adoption freeze (#983): 0.14 until 1.0 ------------------------------------------


def test_adoption_freeze_is_active_from_0_14_until_1_0():
    assert not surface.adoption_freeze_active("0.13.0")
    assert not surface.adoption_freeze_active("0.13.9")
    assert surface.adoption_freeze_active("0.14.0")
    assert surface.adoption_freeze_active("0.14.0rc1")
    assert surface.adoption_freeze_active("0.27.3")
    assert not surface.adoption_freeze_active("1.0.0")


def test_adoption_ledger_records_the_decision_and_is_canonical():
    text = surface.ADOPTION_JSON.read_text(encoding="utf-8")
    assert text == surface.dumps(json.loads(text)), surface.REGENERATE
    ledger = surface.load_adoption()
    assert ledger["adoption_minor"] == "0.14" and ledger["until"] == "1.0"
    assert ledger["decision"] == "#983"
    assert ledger["baseline"]["schema_version"] == surface.SCHEMA_VERSION


def test_public_api_has_no_unrecorded_break_against_the_adoption_baseline():
    """Before 0.14 the baseline tracks the snapshot (``write()`` refreshes it), so it
    is the v0.14.0 surface at the tag. From 0.14 until 1.0 it is frozen: a removal or
    an incompatible change needs an entry, with its reason, in ``breaking_changes``."""
    ledger, snapshot = surface.load_adoption(), surface.load()
    if not surface.adoption_freeze_active(surface._package_version()):
        assert ledger["baseline"] == snapshot, (
            f"{surface.ADOPTION_JSON.relative_to(ROOT)} baseline is stale; regenerate "
            f"with:\n    {surface.REGENERATE}")
        assert ledger["breaking_changes"] == {}
        return
    assert surface.ADOPTION_BASELINE_SHA256 == surface.baseline_digest(ledger["baseline"]), (
        "From 0.14 the adoption baseline is frozen (#983): pin ADOPTION_BASELINE_SHA256 in "
        "tests/support/public_api_surface.py to the v0.14.0 baseline at the release, and "
        "never edit the baseline after it; record a break under breaking_changes instead.")
    unrecorded, invalid = surface.adoption_violations(ledger, snapshot)
    assert unrecorded == [], (
        "0.14 is the adoption-oriented minor (#983, release-policy.md): from v0.14.0 "
        "until 1.0 the public API takes no removal and no incompatible change. "
        f"Breaking against the v0.14.0 baseline: {unrecorded}. Revert, or record each "
        f"with its reason under breaking_changes in {surface.ADOPTION_JSON.name}.")
    assert invalid == [], f"breaking_changes entries that are not breaks or lack a reason: {invalid}"


def test_adoption_violations_flag_removals_and_incompatible_changes_only(live):
    changed = _with_signature(live, "(job_id: int, scheduled_for: datetime) -> str")
    first = next(iter(changed["names"]))
    del changed["names"][first]
    changed["names"]["NewPublicThing"] = {"kind": "function", "signature": "() -> None"}
    ledger = {"baseline": live, "breaking_changes": {}}
    assert surface.adoption_violations(ledger, changed) == (
        sorted([first, "scheduled_trigger_id"]), [])

    extended = _with_signature(live, "(job_id: str, scheduled_for: datetime, *, salt: str = '') -> str")
    assert surface.adoption_violations(ledger, extended) == ([], [])

    ledger["breaking_changes"] = {first: "Removed after review: reason.",
                                  "scheduled_trigger_id": " "}
    assert surface.adoption_violations(ledger, changed) == ([], ["scheduled_trigger_id"])
    ledger["breaking_changes"] = {"Engine": "not a break"}
    assert surface.adoption_violations(ledger, live) == ([], ["Engine"])


def test_write_refreshes_the_baseline_only_before_the_adoption_minor(live, tmp_path, monkeypatch):
    snapshot, ledger_path = tmp_path / "snapshot.json", tmp_path / "adoption.json"
    ledger_path.write_text(surface.dumps({"baseline": {}, "breaking_changes": {}}))
    monkeypatch.setattr(surface, "SNAPSHOT_JSON", snapshot)
    monkeypatch.setattr(surface, "ADOPTION_JSON", ledger_path)

    monkeypatch.setattr(surface, "_package_version", lambda: "0.13.0")
    surface.write(live)
    assert surface.load_adoption()["baseline"] == live

    monkeypatch.setattr(surface, "_package_version", lambda: "0.14.0")
    surface.write({"names": {}})
    assert surface.load() == {"names": {}}
    assert surface.load_adoption()["baseline"] == live


def test_baseline_digest_pins_the_frozen_baseline(live):
    digest = surface.baseline_digest(live)
    assert len(digest) == 64 and digest == surface.baseline_digest(json.loads(json.dumps(live)))
    edited = _with_signature(live, "(job_id: str) -> str")
    assert surface.baseline_digest(edited) != digest
    assert surface.ADOPTION_BASELINE_SHA256 is None or surface.adoption_freeze_active(
        surface._package_version()), "pin the digest only in the release PR that bumps to 0.14"
