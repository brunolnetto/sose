"""Deliberately unpromoted abstractions stay out of the kernel and the facade (#975).

1.0 readiness §8 (`docs/architecture/version-1-readiness.md`) lets Money,
TemporalCapacity, QualifiedResource and a generic inventory ledger enter core only
on a recorded decision. This tripwire fails when one appears in `sose.core` or in
`sose.api.__all__`, so the promotion has to update §8 and this list in review.

Decision (maintainer, 2026-12-23, #999): all four stay out of core for 1.0. Money
keeps its two representations separate, each documented in
`docs/architecture/reference-money-semantics.md` (1.0 decision): `sose.accounting`'s
exact `amount_minor` plus `currency`, and the composition settlement binding's
`amount: float` plus `currency`, which is compared, never computed with.
"""

from __future__ import annotations

import ast
from pathlib import Path

import sose.api

SRC = Path(__file__).resolve().parents[4] / "src" / "sose"

UNPROMOTED = frozenset({"Money", "TemporalCapacity", "QualifiedResource", "InventoryLedger"})


def _defined_names(source: str) -> set[str]:
    """Names a module defines: classes, plain, annotated and `type` aliases."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ClassDef):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            names.update(
                target.id for target in node.targets if isinstance(target, ast.Name)
            )
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
        elif isinstance(node, ast.TypeAlias) and isinstance(node.name, ast.Name):
            names.add(node.name.id)
    return names


def test_scanner_catches_classes_newtypes_aliases_and_type_aliases():
    source = """
from typing import NewType, TypeAlias
class Money: ...
TemporalCapacity = NewType("TemporalCapacity", int)
QualifiedResource: TypeAlias = tuple[str, str]
type InventoryLedger = dict[str, int]
Unrelated = 1
"""
    assert _defined_names(source) & UNPROMOTED == UNPROMOTED


def test_kernel_defines_none_of_the_unpromoted_abstractions():
    defined = sorted(
        (path.relative_to(SRC).as_posix(), name)
        for path in sorted((SRC / "core").rglob("*.py"))
        for name in _defined_names(path.read_text(encoding="utf-8")) & UNPROMOTED
    )
    assert not defined, f"promote only with a recorded §8 decision: {defined}"


def test_public_facade_exports_none_of_the_unpromoted_abstractions():
    assert not UNPROMOTED & set(sose.api.__all__)
