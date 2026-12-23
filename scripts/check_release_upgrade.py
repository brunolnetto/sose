"""Release gate: durable state written by the previous minor's wheel upgrades to this one.

Builds the previous minor from a git ref and writes a tutorial job that is mid-flight
(started, completion scheduled). If this release refuses the database as unowned
(SOSE <= 0.8, ADR-0009) it is migrated with ``sose migrate-owners``; otherwise it is
opened directly. This release's runtime must then finish the job.

``--adapter postgres`` runs the same check against PostgreSQL (#995): both wheels write
and reopen one fresh, per-run namespace on the server named by ``SOSE_UPGRADE_POSTGRES_DSN``,
which is dropped afterwards. The owner migration applies to SQLite only.

usage: check_release_upgrade.py --previous-ref <git ref> --wheel <this release's wheel>
       [--adapter sqlite|postgres]
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

OWNER = "upgrade"
DSN_ENV = "SOSE_UPGRADE_POSTGRES_DSN"

# Prepended to each fixture: ``open_persistence(target)`` opens a SQLite file, or a
# PostgreSQL namespace on the server in DSN_ENV. The DSN stays off the command line.
OPEN_PERSISTENCE = {
    "sqlite": """
from sose.persistence.sqlite import SQLitePersistence
def open_persistence(target):
    return SQLitePersistence(target)
""",
    "postgres": f"""
import os
from sose.persistence.postgres import PostgresPersistence
def open_persistence(target):
    return PostgresPersistence(os.environ[{DSN_ENV!r}], namespace=target)
""",
}

# Drops every table of the run's namespace (``<namespace>_*``).
DROP_NAMESPACE = f"""
import os, sys
import psycopg
from psycopg import sql
with psycopg.connect(os.environ[{DSN_ENV!r}], autocommit=True) as connection:
    names = [row[0] for row in connection.execute(
        "SELECT tablename FROM pg_tables WHERE schemaname = current_schema() "
        "AND starts_with(tablename, %s)", (sys.argv[1] + "_",),
    )]
    for name in names:
        connection.execute(sql.SQL("DROP TABLE IF EXISTS {{}} CASCADE").format(
            sql.Identifier(name)))
print(f"dropped {{len(names)}} tables of namespace {{sys.argv[1]}}")
"""

# Works against any previous minor: pass owner_id only where that API takes it.
WRITE_PREVIOUS = """
import inspect, json, sys
from datetime import timedelta
from sose.backends.simpy import SimPyBackend
from sose.examples.tutorial_job.simulation import (
    ORIGIN, build_runtime, seed_job, start_and_schedule_completion,
)
owner = sys.argv[2]
def owned(function):
    return {"owner_id": owner} if "owner_id" in inspect.signature(function).parameters else {}
persistence = open_persistence(sys.argv[1])
job = seed_job(persistence, **owned(seed_job))
_, engine = build_runtime(persistence, **owned(build_runtime))
engine.rebuild_backend(SimPyBackend(origin=ORIGIN))
start_and_schedule_completion(
    persistence, engine, job_id=job.id, complete_at=ORIGIN + timedelta(hours=2),
)
assert persistence.entity("tutorial_job", job.id).state == "running"
print(json.dumps({"job_id": job.id}))
"""

# Unowned (SOSE <= 0.8) databases are refused explicitly and must be migrated first.
NEEDS_MIGRATION = """
import sys
from sose.persistence.sqlite import SQLitePersistence
from sose.persistence.sqlite_migrations import LegacyUnownedSnapshotError
try:
    SQLitePersistence(sys.argv[1]).close()
except LegacyUnownedSnapshotError:
    print("yes")
else:
    print("no")
"""

FINISH_CURRENT = """
import sys
from datetime import timedelta
from sose.backends.simpy import SimPyBackend
from sose.examples.tutorial_job.simulation import ORIGIN, build_runtime
database, job_id, owner = sys.argv[1:4]
with open_persistence(database) as persistence:
    assert persistence.entity("tutorial_job", job_id).state == "running"
    _, engine = build_runtime(persistence, owner_id=owner)
    backend = SimPyBackend(origin=ORIGIN)
    engine.rebuild_backend(backend)
    backend.run_until(ORIGIN + timedelta(hours=2))
    assert persistence.entity("tutorial_job", job_id).state == "completed"
    assert persistence.scheduled_work() == ()
print("upgraded job completed under the new runtime")
"""


# Durable Resource, Store, Container and preemption records (#990). The previous minor
# leaves a held reservation with a demand queued behind it, a released grant (which
# leaves no durable record, so only its absence is checked), a completed store get with
# an item left behind and a get still waiting on an empty store, a completed container
# get, and a preempted grant with its preemption result and a demand waiting behind the
# preempting grant. Intents are transient and stay empty. The record APIs used here are
# the same from 0.12 to this release; the previous minor writes them without an owner.
RECORD_COLLECTIONS = (
    "resource_definitions", "resource_demands", "resource_reservations",
    "resource_release_intents", "store_definitions", "store_items", "store_put_intents",
    "store_get_requests", "store_get_results", "container_definitions", "container_states",
    "container_operation_intents", "container_operation_results",
    "preemptive_resource_definitions", "preemptive_resource_demands",
    "preemptive_resource_reservations", "resource_preemption_results",
)

RECORDS_PRELUDE = """
import json, sys
from datetime import timedelta
from sose.backends.simpy import SimPyBackend
from sose.core.containers import DurableContainerManager
from sose.core.preemption import DurablePreemptiveResourceManager
from sose.core.resources import DurableResourceManager
from sose.core.stores import DurableStoreManager
from sose.examples.tutorial_job.simulation import ORIGIN
from sose.persistence.codec import dumps
from sose.persistence.sqlite import SQLitePersistence
COLLECTIONS = RECORD_COLLECTIONS
def snapshot(persistence):
    return {name: sorted(dumps(record) for record in getattr(persistence, name)())
            for name in COLLECTIONS}
def managers(persistence):
    backend = SimPyBackend(origin=ORIGIN)
    built = (DurableResourceManager(persistence), DurableStoreManager(persistence),
             DurableContainerManager(persistence), DurablePreemptiveResourceManager(persistence))
    return backend, built
def rebuild(backend, built):
    for manager in built:
        manager.rebuild_backend(backend)
    backend.run_until(backend.now)
def at(backend, minutes):
    backend.run_until(ORIGIN + timedelta(minutes=minutes))
    return backend.now
""".replace("RECORD_COLLECTIONS", repr(RECORD_COLLECTIONS))

WRITE_PREVIOUS_RECORDS = RECORDS_PRELUDE + """
from sose.core.runtime import ResourceDefinition
from sose.core.runtime_containers import ContainerDefinition
from sose.core.runtime_preemption import PreemptiveResourceDefinition
from sose.core.runtime_stores import StoreDefinition
persistence = SQLitePersistence(sys.argv[1])
with persistence.transaction() as uow:
    uow.save_resource_definition(ResourceDefinition("bay", capacity=1))
backend, (resources, stores, containers, preemptive) = managers(persistence)
stores.define(StoreDefinition("inbox"))
stores.define(StoreDefinition("outbox"))
containers.define(ContainerDefinition("fuel", capacity=10.0, initial=5.0))
preemptive.define(PreemptiveResourceDefinition("crane", capacity=1))
rebuild(backend, (resources, stores, containers, preemptive))
released = resources.ensure_requested(backend, resource_name="bay", request_id="released",
                                      requested_at=at(backend, 1))
assert released is not None
at(backend, 2)
assert resources.release(backend, released.reservation_id)
at(backend, 3)
held = resources.ensure_requested(backend, resource_name="bay", request_id="held",
                                  requested_at=backend.now)
assert held is not None
resources.request(backend, resource_name="bay", request_id="queued",
                  requested_at=backend.now)
for minute, item_id in ((4, "parcel-1"), (5, "parcel-2")):
    assert stores.ensure_put(backend, store_name="inbox", item_id=item_id, value=item_id,
                             requested_at=at(backend, minute)) is not None
taken = stores.ensure_selection(backend, store_name="inbox", request_id="take",
                                requested_at=at(backend, 6))
assert taken is not None and taken.item.item_id == "parcel-1"
stores.get(backend, store_name="outbox", request_id="await", requested_at=backend.now)
containers.get(backend, container_name="fuel", request_id="consume", amount=2.0,
               requested_at=at(backend, 7))
at(backend, 8)
assert containers.result("consume").level_after == 3.0
assert preemptive.ensure_requested(backend, resource_name="crane", request_id="routine",
                                   requested_at=at(backend, 9), priority=100,
                                   preempt=False) is not None
emergency = preemptive.ensure_requested(backend, resource_name="crane",
                                        request_id="emergency", requested_at=at(backend, 10),
                                        priority=1, preempt=True)
assert emergency is not None
preemptive.request(backend, resource_name="crane", request_id="waiting",
                   requested_at=at(backend, 11), priority=50, preempt=False)
at(backend, 12)
records = snapshot(persistence)
assert [r.request_id for r in persistence.resource_reservations()] == ["held"]
assert [d.request_id for d in persistence.resource_demands()] == ["queued"]
assert persistence.resource_release_intents() == ()
assert [r.request_id for r in persistence.store_get_requests()] == ["await"]
assert [d.request_id for d in persistence.preemptive_resource_demands()] == ["waiting"]
assert [r.item.item_id for r in persistence.store_get_results()] == ["parcel-1"]
assert [r.request_id for r in persistence.container_operation_results()] == ["consume"]
assert [(r.displaced_request_id, r.preempting_request_id)
        for r in persistence.resource_preemption_results()] == [("routine", "emergency")]
assert [r.request_id for r in persistence.preemptive_resource_reservations()] == ["emergency"]
persistence.close()
print(json.dumps({"records": records, "held": held.reservation_id,
                  "emergency": emergency.reservation_id}))
"""

# Run before the tutorial job finishes: the first open by this release must read every
# record with the identity and tagged-JSON bytes the previous minor wrote, then this
# release's managers must finish the work: release the grants so the queued demands are
# granted, satisfy the waiting get, take the item left and operate the container.
VERIFY_CURRENT_RECORDS = RECORDS_PRELUDE + """
written = json.loads(sys.argv[2])
with SQLitePersistence(sys.argv[1]) as persistence:
    current = snapshot(persistence)
    changed = [name for name in COLLECTIONS if current[name] != written["records"][name]]
    assert not changed, f"records changed across the upgrade: {changed}"
    backend, (resources, stores, containers, preemptive) = managers(persistence)
    rebuild(backend, (resources, stores, containers, preemptive))
    assert resources.reservation_for("released") is None
    assert not resources.has_request("released")
    assert resources.release(backend, written["held"])
    assert preemptive.release(backend, written["emergency"])
    at(backend, 13)
    queued = resources.reservation_for("queued")
    waiting = next(r for r in persistence.preemptive_resource_reservations()
                   if r.request_id == "waiting")
    assert queued is not None
    assert resources.release(backend, queued.reservation_id)
    assert preemptive.release(backend, waiting.reservation_id)
    stores.put(backend, store_name="outbox", item_id="reply", value="reply",
               requested_at=at(backend, 14))
    taken = stores.ensure_selection(backend, store_name="inbox", request_id="take-rest",
                                    requested_at=at(backend, 15))
    assert taken is not None and taken.item.item_id == "parcel-2"
    containers.put(backend, container_name="fuel", request_id="refill", amount=1.0,
                   requested_at=at(backend, 16))
    at(backend, 17)
    refill = containers.result("refill")
    assert (refill.level_before, refill.level_after) == (3.0, 4.0), refill
    assert [c.level for c in persistence.container_states()] == [4.0]
    assert {r.request_id for r in persistence.store_get_results()} == {
        "take", "await", "take-rest"}
    assert persistence.resource_reservations() == ()
    assert persistence.resource_demands() == ()
    assert persistence.preemptive_resource_reservations() == ()
    assert persistence.preemptive_resource_demands() == ()
    assert persistence.store_items() == ()
    assert persistence.store_get_requests() == ()
    for name in ("store_get_results", "container_operation_results",
                 "resource_preemption_results"):
        kept = {dumps(r) for r in getattr(persistence, name)()}
        assert set(written["records"][name]) <= kept, f"{name} lost a previous record"
count = sum(map(len, written["records"].values()))
filled = sum(1 for records in written["records"].values() if records)
print(f"{count} resource, store, container and preemption records across {filled} of "
      f"{len(COLLECTIONS)} collections reopened unchanged and finished under the new runtime")
"""


def run(*args: str, cwd: Path | None = None) -> str:
    result = subprocess.run(args, cwd=cwd, check=True, text=True, capture_output=True)
    return result.stdout


def venv_with(wheel: Path, root: Path, name: str, extras: str = "simpy") -> Path:
    python = root / name / "bin" / "python"
    run(sys.executable, "-m", "venv", str(root / name))
    run(str(python), "-m", "pip", "install", "--quiet", f"{wheel}[{extras}]")
    return python


def build_previous_wheel(ref: str, root: Path) -> Path:
    source = root / "previous-source"
    source.mkdir()
    archive = subprocess.run(["git", "archive", ref], check=True, capture_output=True).stdout
    subprocess.run(["tar", "-x", "-C", str(source)], input=archive, check=True)
    run(sys.executable, "-m", "build", "--wheel", "--outdir", str(root / "previous-dist"),
        cwd=source)
    return next((root / "previous-dist").glob("*.whl"))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--previous-ref", required=True)
    parser.add_argument("--wheel", required=True, type=Path)
    parser.add_argument("--adapter", choices=sorted(OPEN_PERSISTENCE), default="sqlite")
    args = parser.parse_args()
    postgres = args.adapter == "postgres"
    if postgres and not os.environ.get(DSN_ENV):
        parser.error(f"--adapter postgres reads the server from {DSN_ENV}, which is unset")
    opener = OPEN_PERSISTENCE[args.adapter]
    extras = "simpy,postgres" if postgres else "simpy"
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        previous = venv_with(
            build_previous_wheel(args.previous_ref, root), root, "previous", extras)
        current = venv_with(args.wheel.resolve(), root, "current", extras)
        # A fresh namespace per run, so reruns and shared servers never collide.
        old_db = f"upgrade_{uuid.uuid4().hex[:12]}" if postgres else root / "previous.sqlite3"
        try:
            job_id = json.loads(run(
                str(previous), "-c", opener + WRITE_PREVIOUS, str(old_db), OWNER,
            ))["job_id"]
            # Resource/Store/Container/preemption records (#990): SQLite fixture only.
            records = None if postgres else run(
                str(previous), "-c", WRITE_PREVIOUS_RECORDS, str(old_db)).strip()
            database = old_db
            if postgres:
                print(f"previous minor's PostgreSQL namespace {old_db} opens directly")
            elif run(str(current), "-c", NEEDS_MIGRATION, str(old_db)).strip() == "yes":
                database = root / "upgraded.sqlite3"
                report = json.loads(run(
                    str(current.parent / "sose"), "migrate-owners", "--sqlite", str(old_db),
                    "--output", str(database), "--owner", OWNER,
                ))
                print(f"migrated {report['owned_records']} records; "
                      f"digest {report['semantic_digest']}")
            else:
                print("previous minor's database opens directly (already owner-qualified)")
            if records is not None:
                print(run(
                    str(current), "-c", VERIFY_CURRENT_RECORDS, str(database), records,
                ).strip())
            print(run(
                str(current), "-c", opener + FINISH_CURRENT, str(database), job_id, OWNER,
            ).strip())
        finally:
            if postgres:
                print(run(str(current), "-c", DROP_NAMESPACE, str(old_db)).strip())

if __name__ == "__main__":
    main()
