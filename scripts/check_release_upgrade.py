"""Release gate: durable state written by the previous minor's wheel upgrades to this one.

Builds the previous minor from a git ref and writes a tutorial job that is mid-flight
(started, completion scheduled). If this release refuses the database as unowned
(SOSE <= 0.8, ADR-0009) it is migrated with ``sose migrate-owners``; otherwise it is
opened directly. This release's runtime must then finish the job.

usage: check_release_upgrade.py --previous-ref <git ref> --wheel <this release's wheel>
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

OWNER = "upgrade"

# Works against any previous minor: pass owner_id only where that API takes it.
WRITE_PREVIOUS = """
import inspect, json, sys
from datetime import timedelta
from sose.backends.simpy import SimPyBackend
from sose.examples.tutorial_job.simulation import (
    ORIGIN, build_runtime, seed_job, start_and_schedule_completion,
)
from sose.persistence.sqlite import SQLitePersistence
owner = sys.argv[2]
def owned(function):
    return {"owner_id": owner} if "owner_id" in inspect.signature(function).parameters else {}
persistence = SQLitePersistence(sys.argv[1])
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
from sose.persistence.sqlite import SQLitePersistence
database, job_id, owner = sys.argv[1:4]
with SQLitePersistence(database) as persistence:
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
# leaves each kind in a terminal state: a granted-and-released and a held reservation,
# a completed store get with an item left behind, a completed container get, and a
# preempted grant with its preemption result. The record APIs used here are the same
# from 0.12 to this release; the previous minor writes them without an owner.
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
for minute, item_id in ((4, "parcel-1"), (5, "parcel-2")):
    assert stores.ensure_put(backend, store_name="inbox", item_id=item_id, value=item_id,
                             requested_at=at(backend, minute)) is not None
taken = stores.ensure_selection(backend, store_name="inbox", request_id="take",
                                requested_at=at(backend, 6))
assert taken is not None and taken.item.item_id == "parcel-1"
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
at(backend, 11)
records = snapshot(persistence)
assert [r.request_id for r in persistence.resource_reservations()] == ["held"]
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
# release's managers must finish the work (release both grants, take the item left).
VERIFY_CURRENT_RECORDS = RECORDS_PRELUDE + """
written = json.loads(sys.argv[2])
with SQLitePersistence(sys.argv[1]) as persistence:
    current = snapshot(persistence)
    changed = [name for name in COLLECTIONS if current[name] != written["records"][name]]
    assert not changed, f"records changed across the upgrade: {changed}"
    backend, (resources, stores, containers, preemptive) = managers(persistence)
    rebuild(backend, (resources, stores, containers, preemptive))
    assert resources.reservation_for("released") is None
    assert resources.release(backend, written["held"])
    assert preemptive.release(backend, written["emergency"])
    taken = stores.ensure_selection(backend, store_name="inbox", request_id="take-rest",
                                    requested_at=at(backend, 12))
    assert taken is not None and taken.item.item_id == "parcel-2"
    at(backend, 13)
    assert persistence.resource_reservations() == ()
    assert persistence.preemptive_resource_reservations() == ()
    assert persistence.store_items() == ()
    for name in ("store_get_results", "container_operation_results",
                 "resource_preemption_results", "container_states"):
        kept = {dumps(r) for r in getattr(persistence, name)()}
        assert set(written["records"][name]) <= kept, f"{name} lost a previous record"
print(f"{sum(map(len, written['records'].values()))} resource, store, container and "
      "preemption records reopened unchanged and finished under the new runtime")
"""


def run(*args: str, cwd: Path | None = None) -> str:
    result = subprocess.run(args, cwd=cwd, check=True, text=True, capture_output=True)
    return result.stdout


def venv_with(wheel: Path, root: Path, name: str) -> Path:
    python = root / name / "bin" / "python"
    run(sys.executable, "-m", "venv", str(root / name))
    run(str(python), "-m", "pip", "install", "--quiet", f"{wheel}[simpy]")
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
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        previous = venv_with(build_previous_wheel(args.previous_ref, root), root, "previous")
        current = venv_with(args.wheel.resolve(), root, "current")
        old_db = root / "previous.sqlite3"
        job_id = json.loads(run(str(previous), "-c", WRITE_PREVIOUS, str(old_db), OWNER))["job_id"]
        records = run(str(previous), "-c", WRITE_PREVIOUS_RECORDS, str(old_db)).strip()
        database = old_db
        if run(str(current), "-c", NEEDS_MIGRATION, str(old_db)).strip() == "yes":
            database = root / "upgraded.sqlite3"
            report = json.loads(run(
                str(current.parent / "sose"), "migrate-owners", "--sqlite", str(old_db),
                "--output", str(database), "--owner", OWNER,
            ))
            print(f"migrated {report['owned_records']} records; "
                  f"digest {report['semantic_digest']}")
        else:
            print("previous minor's database opens directly (already owner-qualified)")
        print(run(str(current), "-c", VERIFY_CURRENT_RECORDS, str(database), records).strip())
        print(run(str(current), "-c", FINISH_CURRENT, str(database), job_id, OWNER).strip())

if __name__ == "__main__":
    main()
