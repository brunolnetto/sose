"""Stdlib AST scanner of direct imports between the top-level packages of ``sose``.

Test tooling for the package import rules (ADR-0021,
``docs/architecture/import-rules.v1.json``). It reads source files only; nothing under
``src`` is imported.

What counts as an edge ``a -> b``: a module of the top-level package (or module) ``a``
statically imports something under ``sose.b``. Both module-level and function-level
imports count, absolute and relative alike. Imports between modules of the same top-level
package are not edges.

``if TYPE_CHECKING:`` (or ``if typing.TYPE_CHECKING:``) bodies are recorded with
``type_checking=True``. They never execute, so they are not runtime edges, but they still
couple the packages for readers and type checkers; the rules ratchet them in a separate
baseline. A pair imported both ways is a runtime edge only.

Out of scope: dynamic imports (``importlib.import_module`` with a computed name, the
re-export table of ``sose._deprecation``) and string annotations.

The root package and loose modules are named by their stem: ``src/sose/__init__.py`` is
``sose``, ``src/sose/cli.py`` is ``cli``. ``from sose import x`` targets ``x`` when ``x``
is a top-level package or module, otherwise the root ``sose``.
"""
from __future__ import annotations

import ast
import json
import sys
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

ROOT = "sose"


@dataclass(frozen=True, order=True)
class ImportEdge:
    """One import statement that crosses top-level packages."""

    source: str
    target: str
    path: str
    line: int
    imported: str
    type_checking: bool

    def where(self) -> str:
        kind = " (TYPE_CHECKING)" if self.type_checking else ""
        return f"{self.path}:{self.line} imports {self.imported}{kind}"


def top_level_names(package_dir: Path) -> frozenset[str]:
    """Top-level packages and modules of ``package_dir`` (the root itself excluded)."""
    names = {
        child.name for child in package_dir.iterdir()
        if child.is_dir() and (child / "__init__.py").exists()
    }
    names.update(
        child.stem for child in package_dir.glob("*.py") if child.stem != "__init__")
    return frozenset(names)


def _module_parts(path: Path, src: Path) -> tuple[str, ...]:
    parts = path.relative_to(src).with_suffix("").parts
    return parts[:-1] if parts[-1] == "__init__" else parts


def _is_type_checking(test: ast.expr) -> bool:
    if isinstance(test, ast.Name):
        return test.id == "TYPE_CHECKING"
    return isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"


def _walk(
    nodes: Iterable[ast.AST], type_checking: bool = False,
) -> Iterator[tuple[ast.Import | ast.ImportFrom, bool]]:
    """Yield every import with whether it sits inside an ``if TYPE_CHECKING:`` body."""
    for node in nodes:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            yield node, type_checking
        elif isinstance(node, ast.If) and _is_type_checking(node.test):
            yield from _walk(node.body, True)
            yield from _walk(node.orelse, type_checking)
        else:
            yield from _walk(ast.iter_child_nodes(node), type_checking)


def _absolute(node: ast.ImportFrom, package: tuple[str, ...]) -> tuple[str, ...]:
    if not node.level:
        return tuple((node.module or "").split("."))
    base = package[: len(package) - node.level + 1]
    return base + (tuple(node.module.split(".")) if node.module else ())


def _targets(
    node: ast.Import | ast.ImportFrom, package: tuple[str, ...], names: frozenset[str],
) -> Iterator[tuple[str, str]]:
    """Yield ``(top-level target, dotted name)`` for each ``sose`` name imported."""
    if isinstance(node, ast.Import):
        dotted = [tuple(alias.name.split(".")) for alias in node.names]
    else:
        module = _absolute(node, package)
        dotted = [module + (alias.name,) for alias in node.names] if module == (ROOT,) \
            else [module]
    for parts in dotted:
        if parts[0] != ROOT:
            continue
        target = parts[1] if len(parts) > 1 and parts[1] in names else ROOT
        yield target, ".".join(parts)


def scan(src: Path) -> list[ImportEdge]:
    """Every cross-package import statement under ``src/sose``, sorted."""
    package_dir = src / ROOT
    names = top_level_names(package_dir)
    edges: set[ImportEdge] = set()
    for path in sorted(package_dir.rglob("*.py")):
        module = _module_parts(path, src)
        source = module[1] if len(module) > 1 else ROOT
        package = module if path.name == "__init__.py" else module[:-1]
        rel = path.relative_to(src.parent).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node, type_checking in _walk(tree.body):
            for target, imported in _targets(node, package, names):
                if target != source:
                    edges.add(ImportEdge(
                        source, target, rel, node.lineno, imported, type_checking))
    return sorted(edges)


def edge_sets(edges: Iterable[ImportEdge]) -> tuple[set[tuple[str, str]], set[tuple[str, str]]]:
    """``(runtime pairs, pairs imported only under TYPE_CHECKING)``."""
    runtime = {(e.source, e.target) for e in edges if not e.type_checking}
    typed = {(e.source, e.target) for e in edges if e.type_checking} - runtime
    return runtime, typed


def as_mapping(pairs: Iterable[tuple[str, str]]) -> dict[str, list[str]]:
    """Pairs as ``{source: sorted targets}`` with sorted keys (the rules-file layout)."""
    mapping: dict[str, list[str]] = {}
    for source, target in sorted(set(pairs)):
        mapping.setdefault(source, []).append(target)
    return mapping


def main(argv: list[str]) -> int:
    """Print the current graph in the rules-file baseline layout (authoring aid)."""
    src = Path(argv[0]) if argv else Path(__file__).resolve().parents[2] / "src"
    runtime, typed = edge_sets(scan(src))
    json.dump({"runtime": as_mapping(runtime), "type_checking": as_mapping(typed)},
              sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
