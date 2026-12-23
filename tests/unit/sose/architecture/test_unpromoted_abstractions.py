"""Deliberately unpromoted abstractions stay out of the kernel and the facade (#975).

1.0 readiness §8 (`docs/architecture/version-1-readiness.md`) lets Money,
TemporalCapacity, QualifiedResource and a generic inventory ledger enter core only
on a recorded decision. This tripwire fails when one appears in `sose.core` or in
`sose.api.__all__`, so the promotion has to update §8 and this list in review.
"""

from __future__ import annotations

import ast
from pathlib import Path

import sose.api

SRC = Path(__file__).resolve().parents[4] / "src" / "sose"

UNPROMOTED = frozenset({"Money", "TemporalCapacity", "QualifiedResource", "InventoryLedger"})


def test_kernel_defines_none_of_the_unpromoted_abstractions():
    defined = {
        (path.relative_to(SRC).as_posix(), node.name)
        for path in sorted((SRC / "core").rglob("*.py"))
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.ClassDef) and node.name in UNPROMOTED
    }
    assert not defined, f"promote only with a recorded §8 decision: {sorted(defined)}"


def test_public_facade_exports_none_of_the_unpromoted_abstractions():
    assert not UNPROMOTED & set(sose.api.__all__)
