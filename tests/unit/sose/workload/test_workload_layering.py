"""#906: ``sose.workload`` sits below the job runner and imports none of its layers."""
from __future__ import annotations

import ast
from pathlib import Path

import sose.workload

FORBIDDEN = ("sose.jobs", "sose.backends", "sose.persistence")


def _imports(path: Path):
    for node in ast.walk(ast.parse(path.read_text("utf-8"))):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            yield node.module


def test_the_workload_package_imports_no_job_backend_or_store_module():
    root = Path(sose.workload.__file__).parent
    offending = sorted(
        f"{path.name}: {name}" for path in root.rglob("*.py") for name in _imports(path)
        if any(name == layer or name.startswith(f"{layer}.") for layer in FORBIDDEN)
    )
    assert offending == []
