"""#778: the Fleet dataset is reproducible end to end, and survives restarts and retries.

One pipeline, as ``export.md`` runs it: configuration, workload run (#772), the fuel
and toll records of its trips (#767), telemetry (#774), anomaly variants (#776),
validation (#775) and the export (#777). Every scenario builds the export and
compares its *fingerprint*: the SHA-256 of every file and of ``fleet_manifest.json``.

- the same seed, configuration and version give the same fingerprint, run after run;
- a run restarted at every trigger boundary, a tick replayed, a crash inside a tick
  recovered, an export taken mid-run and a transaction ingestion retried after a crash
  all give the fingerprint of the continuous run, on memory, SQLite and PostgreSQL;
- another seed changes the stochastic draws (and every identity: the seed is part of
  the dataset identity), never the shape: tables, schemas, population, horizon;
- in every scenario the domain invariants hold (``check_job``: ``check_history`` and the
  workload invariants), the reference validates, anomalies are flagged and never
  violations, every file verifies and no event, record or export row is duplicated.

The pieces are tested on their own in the #772 to #777 suites (workload restart and
crash recovery, telemetry adapter independence, export byte identity across adapters
and interruptions); this suite proves the composition. ``reproducibility.md`` has the
scenario matrix. The scale run is marked ``slow``; no assertion depends on wall-clock
time.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from functools import lru_cache
from uuid import uuid4

import pytest

from sose.examples.fleet_management import workload as fleet_workload
from sose.examples.fleet_management.dataset import MANIFEST_FILE, verify_fleet_dataset
from sose.examples.fleet_management.export import FleetExport, build_fleet_export
from sose.examples.fleet_management.workload_checks import check_job
from sose.persistence.memory import MemoryPersistence
from tests.support import fleet_export as support
from tests.support.fleet_export import CONFIG, WORKLOAD, fleet_job, record_transactions

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
PART_ROWS = 400
TRIGGERS = 30
OTHER_SEED = 7  # the default seed is 42
Fingerprint = dict[str, str]


# --- the pipeline -----------------------------------------------------------------------


def fingerprint(export: FleetExport) -> Fingerprint:
    """SHA-256 of every file of the export, by relative path, the manifest included."""
    files = {**export.files, MANIFEST_FILE: export.manifest_json()}
    return {path: hashlib.sha256(data).hexdigest() for path, data in sorted(files.items())}


def build(job, namespace: str | None = None) -> FleetExport:
    return build_fleet_export(job, part_rows=PART_ROWS, namespace=namespace)


def pipeline(store=None, *, config: Mapping[str, object] = CONFIG, restart: bool = False,
             replay: bool = False, snapshots: Iterable[int] = (),
             tick: Callable[[object, int], None] | None = None,
             ) -> tuple[object, FleetExport, dict[int, Fingerprint]]:
    """Configure, run ``TRIGGERS`` triggers, record transactions and build the export.

    ``restart`` builds a new job object before every trigger (a process restart at every
    trigger boundary); ``replay`` runs the last trigger again once the run is over;
    ``snapshots`` builds (never writes) the export after those triggers; ``tick`` runs a
    trigger in place of ``job.run_trigger`` (crash and recovery).
    """
    store = MemoryPersistence() if store is None else store
    job = fleet_job(store, config)
    job.initialize(dict(config), workload=dict(WORKLOAD))
    taken: dict[int, Fingerprint] = {}
    for index in range(TRIGGERS):
        if restart:
            job = fleet_job(store, config)
        if tick is None:
            job.run_trigger(trigger_id=f"t{index}")
        else:
            tick(job, index)
        if index + 1 in snapshots:
            taken[index + 1] = fingerprint(build(job))
    if replay:
        assert fleet_job(store, config).run_trigger(
            trigger_id=f"t{TRIGGERS - 1}").end_tick == TRIGGERS
    record_transactions(job)
    return job, build(job, getattr(store, "namespace", None)), taken


@lru_cache(maxsize=1)
def _continuous():
    job, export, taken = pipeline(snapshots=(10, 20))
    return job, export, taken


# --- invariants checked in every scenario -------------------------------------------------


def _unique(rows: list[dict], key: tuple[str, ...]) -> bool:
    keys = [tuple(row[name] for name in key) for row in rows]
    return len(keys) == len(set(keys))


CANONICAL_KEYS = {"entity": ("entity_id",), "state_entry": ("entity_id", "state", "entry_ordinal"),
                  "job_trigger": ("trigger_id",)}


def assert_invariants(job, export: FleetExport) -> None:
    """Domain invariants, validation, verification and the absence of duplicates."""
    checks = check_job(job)
    assert checks == dict.fromkeys(checks, (True, None))
    doc = export.manifest.to_dict()
    reference = doc["validation"]["reference"]
    assert reference["ok"] and reference["verdicts"]["violation"] == 0
    for name, summary in doc["validation"]["variants"].items():
        assert summary["ok"] and summary["verdicts"]["violation"] == 0, name
    # Every file exists with its row count and hash; record rows are unique by row_key.
    verify_fleet_dataset(export.manifest, lambda path: export.files[path])
    # Canonical rows are unique by their identity, and match the manifest counts.
    directory = doc["exports"][0]["path"].rsplit("/", 1)[0]
    for name, count in doc["counts"].items():
        raw = export.files[f"{directory}/{name}.jsonl"]
        rows = [json.loads(line) for line in raw.splitlines()]
        assert len(rows) == count and _unique(rows, CANONICAL_KEYS[name.split(".")[0]]), name
    # No duplicated event: unique identities, one recording event per transaction.
    store = job.domain_persistence
    events = list(job.persistence.events())
    assert len({event.event_id for event in events}) == len(events)
    names = Counter(event.name for event in events)
    entities = Counter(entity.entity_type for entity in store.entities())
    assert names["fleet.fuel_transaction_recorded"] == entities["fleet_fuel_transaction"] > 0
    assert names["fleet.toll_transaction_recorded"] == entities["fleet_toll_transaction"] > 0


# --- same seed, configuration and version ----------------------------------------------


def test_the_continuous_run_satisfies_every_invariant() -> None:
    job, export, _ = _continuous()
    assert_invariants(job, export)
    doc = export.manifest.to_dict()
    assert doc["exports"][0]["next_tick"] == TRIGGERS
    assert doc["anomalies"] == sorted(CONFIG["anomalies"])


def test_repeated_runs_of_one_configuration_have_one_fingerprint() -> None:
    _, export, taken = _continuous()
    job, again, again_taken = pipeline(snapshots=(10, 20))
    assert fingerprint(again) == fingerprint(export)
    assert again_taken == taken
    assert again.manifest_json() == export.manifest_json()
    assert_invariants(job, again)


def test_building_the_export_twice_from_one_run_gives_one_fingerprint() -> None:
    job, export, _ = _continuous()
    assert fingerprint(build(job)) == fingerprint(export)


# --- restart, replay, crash and retry -----------------------------------------------------


def test_a_restart_at_every_trigger_boundary_ends_as_the_continuous_run() -> None:
    _, export, taken = _continuous()
    job, restarted, restarted_taken = pipeline(restart=True, snapshots=(10, 20))
    # Equal at the intermediate cuts too, and building the export there changed nothing.
    assert restarted_taken == taken
    assert taken[10] != taken[20]
    assert fingerprint(restarted) == fingerprint(export)
    assert_invariants(job, restarted)


def test_a_replayed_trigger_and_a_retried_ingestion_write_nothing() -> None:
    _, export, _ = _continuous()
    job, replayed, _ = pipeline(replay=True)
    store = job.domain_persistence
    before = (len(list(job.persistence.events())), len(list(store.entities())))
    written = record_transactions(job)  # the same reports again
    assert written > 0
    assert (len(list(job.persistence.events())), len(list(store.entities()))) == before
    assert fingerprint(build(job)) == fingerprint(replayed) == fingerprint(export)
    assert_invariants(job, replayed)


class Crash(RuntimeError):
    pass


def _crash_once(module, name: str, crashed: list[str],
                when: Callable[..., bool] = lambda *args, **kwargs: True):
    """``module.name`` that raises once, right after its first matching call committed."""
    original = getattr(module, name)

    def wrapper(*args, **kwargs):
        result = original(*args, **kwargs)
        if not crashed and when(*args, **kwargs):
            crashed.append(name)
            raise Crash(f"injected crash after {name}")
        return result

    return wrapper


def _recovering(job, index: int) -> None:
    try:
        job.run_trigger(trigger_id=f"t{index}")
    except Crash:
        fleet_job(job.persistence, CONFIG).run_trigger(trigger_id=f"t{index}", recover=True)


TICK_CRASHES = [
    pytest.param("plan_trip", None, id="trip-planned"),
    pytest.param("advance_trip", None, id="branch-taken"),
    pytest.param("react_to_breakdown", None, id="breakdown-reported"),
    pytest.param("_request_step", lambda fleet, request, event, **kwargs: event == "serve",
                 id="request-served"),
]


@pytest.mark.parametrize(("name", "when"), TICK_CRASHES)
def test_a_crash_inside_a_tick_recovers_to_the_continuous_dataset(monkeypatch, name,
                                                                   when) -> None:
    _, export, _ = _continuous()
    crashed: list[str] = []
    monkeypatch.setattr(fleet_workload, name, _crash_once(
        fleet_workload, name, crashed, *(() if when is None else (when,))))
    job, recovered, _ = pipeline(tick=_recovering)
    assert crashed == [name]
    assert fingerprint(recovered) == fingerprint(export)
    assert_invariants(job, recovered)


@pytest.mark.parametrize("name", ["record_fuel_transaction", "record_toll_transaction"])
def test_an_ingestion_retried_after_a_crash_records_each_report_once(monkeypatch,
                                                                     name) -> None:
    _, export, _ = _continuous()
    crashed: list[str] = []
    calls = Counter()

    def halfway(*args, **kwargs) -> bool:
        calls[name] += 1
        return calls[name] == 7

    monkeypatch.setattr(support, name, _crash_once(support, name, crashed, halfway))
    store = MemoryPersistence()
    job = fleet_job(store, CONFIG)
    job.initialize(dict(CONFIG), workload=dict(WORKLOAD))
    for index in range(TRIGGERS):
        job.run_trigger(trigger_id=f"t{index}")
    with pytest.raises(Crash):
        record_transactions(job)
    record_transactions(job)  # the retry: every report again, the recorded ones included
    assert crashed == [name]
    retried = build(job)
    assert fingerprint(retried) == fingerprint(export)
    assert_invariants(job, retried)


# --- durable adapters -------------------------------------------------------------------


def _sqlite(tmp_path, namespace):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    return SQLiteIncrementalPersistence(tmp_path / f"{namespace}.sqlite")


def _postgres(tmp_path, namespace):
    from sose.persistence.postgres import PostgresPersistence

    return PostgresPersistence(DSN, namespace=namespace)


def _close(store) -> None:
    close = getattr(store, "close", None)
    if close is not None:
        close()


@pytest.mark.parametrize("opener", [
    pytest.param(_sqlite, id="sqlite"),
    pytest.param(_postgres, id="postgres",
                 marks=pytest.mark.skipif(not DSN, reason="SOSE_TEST_POSTGRES_DSN required")),
])
def test_a_durable_store_reopened_at_every_trigger_exports_the_continuous_dataset(
        opener, tmp_path) -> None:
    namespace = f"fleet_repro_{uuid4().hex[:12]}"
    store = opener(tmp_path, namespace)
    try:
        fleet_job(store, CONFIG).initialize(dict(CONFIG), workload=dict(WORKLOAD))
    finally:
        _close(store)
    for index in range(TRIGGERS):  # a new process at every trigger boundary
        store = opener(tmp_path, namespace)
        try:
            fleet_job(store, CONFIG).run_trigger(trigger_id=f"t{index}")
        finally:
            _close(store)
    store = opener(tmp_path, namespace)
    try:
        job = fleet_job(store, CONFIG)
        assert job.run_trigger(trigger_id=f"t{TRIGGERS - 1}").end_tick == TRIGGERS  # replay
        record_transactions(job)
        record_transactions(job)  # retried
        durable = build(job, getattr(store, "namespace", None))
        assert_invariants(job, durable)
    finally:
        _close(store)
    _, export, _ = _continuous()
    if getattr(store, "namespace", None) is not None:  # the namespace is part of the run id
        export = build(_continuous()[0], store.namespace)
    assert fingerprint(durable) == fingerprint(export)


# --- another seed -----------------------------------------------------------------------


@lru_cache(maxsize=1)
def _other_seed():
    return pipeline(config={**CONFIG, "random_seed": OTHER_SEED})


SHAPE = ("anomalies", "contract", "contract_version", "generator", "partitioning", "producer",
         "schema_version", "telemetry")
POPULATION_COUNTS = ("entity.fleet_tenant", "entity.fleet_fleet", "entity.fleet_vehicle",
                     "entity.fleet_driver", "entity.fleet_assignment",
                     "entity.fleet_trip_request", "job_trigger")


def _tables(doc: Mapping[str, object]) -> dict[tuple[str, str], dict]:
    return {(item["name"], item["variant"]): {key: item[key] for key in (
        "schema_version", "row_key", "columns", "partition_by")} for item in doc["records"]}


def test_another_seed_changes_the_draws_never_the_shape() -> None:
    _, export, _ = _continuous()
    job, other, _ = _other_seed()
    assert_invariants(job, other)
    ours, theirs = export.manifest.to_dict(), other.manifest.to_dict()
    assert (ours["seed"], theirs["seed"]) == (42, OTHER_SEED)
    # What follows from the configuration but not the seed is equal ...
    assert {key: ours[key] for key in SHAPE} == {key: theirs[key] for key in SHAPE}
    assert {**ours["config"], "seed": None} == {**theirs["config"], "seed": None}
    assert _tables(ours) == _tables(theirs)
    assert ({name: ours["counts"][name] for name in POPULATION_COUNTS}
            == {name: theirs["counts"][name] for name in POPULATION_COUNTS})
    assert ours["exports"][0]["next_tick"] == theirs["exports"][0]["next_tick"] == TRIGGERS
    # ... and the seed is part of every identity, so no file is shared ...
    assert ours["fleet_dataset_id"] != theirs["fleet_dataset_id"]
    assert not set(fingerprint(export).values()) & set(fingerprint(other).values())
    # ... and the stochastic draws differ: arrivals, branches, telemetry, anomalies.
    assert _arrivals(export) != _arrivals(other)
    assert ours["counts"]["state_entry.fleet_trip"] != theirs["counts"]["state_entry.fleet_trip"]
    rows = {key: item["row_count"] for key, item in (
        ((entry["name"], entry["variant"]), entry) for entry in ours["records"])}
    other_rows = {(entry["name"], entry["variant"]): entry["row_count"]
                  for entry in theirs["records"]}
    assert rows[("telemetry_observation", "reference")] != other_rows[
        ("telemetry_observation", "reference")]
    assert rows[("anomaly_ledger", "combined")] != other_rows[("anomaly_ledger", "combined")]


def _arrivals(export: FleetExport) -> list[str]:
    """The arrival instants of the trip requests, in arrival order."""
    path = next(name for name in export.files if name.endswith("entity.fleet_trip_request.jsonl"))
    rows = [json.loads(line) for line in export.files[path].splitlines()]
    return sorted(row["arrived_at"] for row in rows)


def test_another_seed_is_itself_reproducible() -> None:
    _, other, _ = _other_seed()
    _, again, _ = pipeline(config={**CONFIG, "random_seed": OTHER_SEED}, restart=True)
    assert fingerprint(again) == fingerprint(other)


# --- scale ------------------------------------------------------------------------------


LARGER = {"population": {"tenants": 4, "fleets_per_tenant": 2, "vehicles_per_fleet": 4,
                         "drivers_per_fleet": 4},
          "anomalies": {"absence": 0.02, "delay": 0.1, "duplication": 0.05, "revision": 0.05}}
LARGER_WORKLOAD = {"arrival": {"kind": "poisson", "rate": 12, "per": "PT1H"},
                   "horizon": {"max_cases": 300}}


def _larger(*, restart: bool) -> tuple[object, FleetExport]:
    store = MemoryPersistence()
    job = fleet_job(store, LARGER)
    job.initialize(dict(LARGER), workload=dict(LARGER_WORKLOAD))
    for index in range(36):
        if restart:
            job = fleet_job(store, LARGER)
        job.run_trigger(trigger_id=f"t{index}")
    record_transactions(job)
    return job, build_fleet_export(job, part_rows=2_000)


@pytest.mark.slow
def test_a_larger_profile_restarted_at_every_trigger_is_reproducible() -> None:
    job, continuous = _larger(restart=False)
    assert_invariants(job, continuous)
    doc = continuous.manifest.to_dict()
    assert doc["counts"]["entity.fleet_trip_request"] == 300
    telemetry = next(item for item in doc["records"]
                     if (item["name"], item["variant"]) == ("telemetry_observation", "reference"))
    assert len(telemetry["files"]) > 1
    restarted_job, restarted = _larger(restart=True)
    assert fingerprint(restarted) == fingerprint(continuous)
    assert_invariants(restarted_job, restarted)
