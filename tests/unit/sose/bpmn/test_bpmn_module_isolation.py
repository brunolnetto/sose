"""No runtime or kernel module imports the BPMN modelling package (#922, ADR-0020).

``sose.modeling`` reads diagrams for review and conformance only. Every other module
under ``src/sose`` is runtime, kernel or tooling code that must not depend on it, so a
diagram can never become an input of execution.
"""
from __future__ import annotations

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[4] / "src"
PACKAGE = SRC / "sose"
ISOLATED = "sose.modeling"


def _module_name(path: Path) -> str:
    parts = path.relative_to(SRC).with_suffix("").parts
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def _imports_of(source: str, module: str, is_package: bool) -> set[str]:
    package = module if is_package else module.rpartition(".")[0]
    found = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            parts = package.split(".")
            prefix = ".".join(parts[: len(parts) - node.level + 1]) if node.level else ""
            target = ".".join(p for p in (prefix, node.module or "") if p)
            found.add(target)
            found.update(f"{target}.{alias.name}" for alias in node.names)
    return found


def _imports(path: Path) -> set[str]:
    return _imports_of(
        path.read_text(encoding="utf-8"), _module_name(path), path.name == "__init__.py")


def _outside_modeling() -> list[Path]:
    return [
        path for path in sorted(PACKAGE.rglob("*.py"))
        if not _module_name(path).startswith(ISOLATED)
    ]


def test_no_module_outside_modeling_imports_it() -> None:
    offenders = {
        _module_name(path): sorted(
            name for name in _imports(path)
            if name == ISOLATED or name.startswith(f"{ISOLATED}."))
        for path in _outside_modeling()
    }
    assert {module: names for module, names in offenders.items() if names} == {}


def test_the_scan_sees_the_whole_package() -> None:
    scanned = {_module_name(path) for path in _outside_modeling()}
    assert {"sose.core.runtime", "sose.composition.organization_admission", "sose"} <= scanned


def test_the_scan_resolves_absolute_and_relative_imports() -> None:
    assert "sose.modeling.bpmn" in _imports_of("import sose.modeling.bpmn", "sose.x", False)
    relative = _imports_of("from ..modeling import bpmn", "sose.composition.x", False)
    assert {"sose.modeling", "sose.modeling.bpmn"} <= relative
    from_package = _imports_of("from .bpmn import parser", "sose.modeling", True)
    assert "sose.modeling.bpmn.parser" in from_package
