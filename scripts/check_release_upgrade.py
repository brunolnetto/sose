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
import subprocess
import sys
import os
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
            print(run(
                str(current), "-c", opener + FINISH_CURRENT, str(database), job_id, OWNER,
            ).strip())
        finally:
            if postgres:
                print(run(str(current), "-c", DROP_NAMESPACE, str(old_db)).strip())

if __name__ == "__main__":
    main()
