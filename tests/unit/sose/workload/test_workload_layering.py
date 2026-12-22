"""#906: ``sose.workload`` sits below the job runner and imports none of its layers."""
from __future__ import annotations

import ast
from pathlib import Path

import sose.workload

FORBIDDEN = ("sose.jobs", "sose.backends", "sose.persistence")


def _resolve(node: ast.ImportFrom, package: str) -> list[str]:
    """Absolute names of a ``from`` import; relative ones resolve against ``package``."""
    base = node.module or ""
    if node.level:
        parts = package.split(".")
        anchor = ".".join(parts[: len(parts) - node.level + 1])
        base = f"{anchor}.{base}" if base else anchor
    # ``from pkg import mod`` may import a submodule: check both spellings.
    return [base, *(f"{base}.{alias.name}" for alias in node.names)]


def imports(source: str, package: str) -> list[str]:
    names = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.extend(_resolve(node, package))
    return names


def _forbidden(name: str) -> bool:
    return any(name == layer or name.startswith(f"{layer}.") for layer in FORBIDDEN)


def _package(root: Path, path: Path) -> str:
    # A module's package is its directory; an ``__init__`` is its own package's file.
    return ".".join(path.relative_to(root.parent).parts[:-1])


def test_relative_imports_resolve_against_the_module_package():
    source = "from ..jobs.runner import SimulationJob\nfrom .. import persistence\nfrom . import spec\n"
    names = imports(source, "sose.workload")
    assert "sose.jobs.runner" in names and "sose.persistence" in names and "sose.workload.spec" in names
    assert [n for n in names if _forbidden(n)] == ["sose.jobs.runner", "sose.jobs.runner.SimulationJob",
                                                  "sose.persistence"]
    assert _package(Path("/x/sose"), Path("/x/sose/workload/spec.py")) == "sose.workload"
    assert _package(Path("/x/sose"), Path("/x/sose/workload/__init__.py")) == "sose.workload"


def test_the_workload_package_imports_no_job_backend_or_store_module():
    root = Path(sose.workload.__file__).parent
    src = root.parent  # .../sose
    offending = sorted(
        f"{path.name}: {name}" for path in root.rglob("*.py")
        for name in imports(path.read_text("utf-8"), _package(src, path)) if _forbidden(name)
    )
    assert offending == []
