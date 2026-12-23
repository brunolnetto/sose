"""Benchmark report metadata (#973, 1.0 readiness §6).

pytest-benchmark already records the interpreter, CPU and platform
(``machine_info``) and the commit (``commit_info``). This hook adds what decides
which workload ran and on which storage engines: the benchmark mode (it selects the
cardinalities), the SOSE version, whether the opt-in PostgreSQL cases were enabled,
the SQLite library version and the versions of the installed backend packages.
Reports are comparable only when this block matches.
"""

from __future__ import annotations

import importlib.metadata
import os
import sqlite3

import pytest

import sose

BACKEND_PACKAGES = (
    "clickhouse-connect",
    "duckdb",
    "psycopg",
    "pydantic",
    "python-statemachine",
    "simpy",
)


def _installed(name: str) -> str | None:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def sose_benchmark_environment() -> dict[str, object]:
    return {
        "benchmark_mode": os.getenv("SOSE_BENCHMARK_MODE", "full"),
        "sose_version": sose.__version__,
        "postgres_enabled": bool(os.getenv("SOSE_BENCHMARK_POSTGRES_DSN")),
        "sqlite_library": sqlite3.sqlite_version,
        "packages": {name: _installed(name) for name in BACKEND_PACKAGES},
    }


@pytest.hookimpl(optionalhook=True)
def pytest_benchmark_update_machine_info(config, machine_info):
    machine_info["sose"] = sose_benchmark_environment()
