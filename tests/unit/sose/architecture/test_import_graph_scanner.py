"""The stdlib AST scanner behind the package import rules (ADR-0021), on synthetic trees."""
from __future__ import annotations

from pathlib import Path

from tests.support.import_graph import ImportEdge, as_mapping, edge_sets, scan


def _tree(tmp_path: Path, files: dict[str, str]) -> Path:
    src = tmp_path / "src"
    for name, body in files.items():
        path = src / "sose" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    for package in ("", "a", "a/deep", "b", "c", "d", "e"):
        init = src / "sose" / package / "__init__.py"
        init.parent.mkdir(parents=True, exist_ok=True)
        init.touch()
    (src / "sose" / "tool.py").touch()
    return src


def _pairs(edges: list[ImportEdge]) -> set[tuple[str, str, bool]]:
    return {(e.source, e.target, e.type_checking) for e in edges}


def test_relative_imports_resolve_against_the_importing_package(tmp_path: Path) -> None:
    src = _tree(tmp_path, {
        "a/deep/x.py": "from ...b import thing\nfrom .. import sibling\nfrom . import y\n",
        "a/__init__.py": "from ..c.mod import name\n",
    })
    assert _pairs(scan(src)) == {("a", "b", False), ("a", "c", False)}


def test_function_level_imports_are_runtime_edges(tmp_path: Path) -> None:
    src = _tree(tmp_path, {"a/x.py": "def f():\n    from sose.b import g\n    return g\n"})
    (edge,) = scan(src)
    assert (edge.source, edge.target, edge.type_checking, edge.line) == ("a", "b", False, 2)
    assert edge.path == "src/sose/a/x.py"
    assert edge.where() == "src/sose/a/x.py:2 imports sose.b"


def test_type_checking_imports_are_reported_separately(tmp_path: Path) -> None:
    src = _tree(tmp_path, {"a/x.py": (
        "import typing\nfrom typing import TYPE_CHECKING\n"
        "if TYPE_CHECKING:\n    from sose.b import B\nelse:\n    import sose.e\n"
        "if typing.TYPE_CHECKING:\n    from sose.c import C\n    from sose.d import D\n"
        "import sose.d\n")})
    runtime, typed = edge_sets(scan(src))
    assert runtime == {("a", "d"), ("a", "e")}
    assert typed == {("a", "b"), ("a", "c")}, "a pair also imported at runtime is runtime only"


def test_plain_imports_aliases_root_and_loose_modules(tmp_path: Path) -> None:
    src = _tree(tmp_path, {
        "a/x.py": "import sose.b.y as z\nimport sose\nfrom sose import tool, __version__\n",
        "tool.py": "from sose.a import x\nimport os, json\n",
        "b/y.py": "from sose.b import other\nimport sose.b.y\n",
    })
    assert _pairs(scan(src)) == {
        ("a", "b", False), ("a", "sose", False), ("a", "tool", False), ("tool", "a", False)}


def test_output_is_deterministic_and_sorted(tmp_path: Path) -> None:
    src = _tree(tmp_path, {"c/x.py": "import sose.a\nimport sose.b\n", "a/x.py": "import sose.c\n"})
    first = scan(src)
    assert first == scan(src) == sorted(first)
    assert as_mapping({(e.source, e.target) for e in first}) == {"a": ["c"], "c": ["a", "b"]}
