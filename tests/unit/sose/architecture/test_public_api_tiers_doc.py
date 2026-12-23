"""The surface tiers in public-api.md name modules that exist (#974, readiness §7)."""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

DOC = Path(__file__).resolve().parents[4] / "docs" / "architecture" / "public-api.md"


def _section(title: str) -> str:
    text = DOC.read_text(encoding="utf-8")
    start = text.index(f"## {title}")
    end = text.find("\n## ", start + 1)
    return text[start : end if end != -1 else None]


def test_public_api_doc_has_the_three_surface_tiers():
    text = DOC.read_text(encoding="utf-8")
    for title in ("## Public", "## Advanced supported surfaces", "## Internal"):
        assert title in text, title


def test_every_documented_advanced_module_exists():
    modules = set(re.findall(r"`(sose(?:\.\w+)+)`", _section("Advanced supported surfaces")))
    assert modules, "no advanced module is named"
    missing = sorted(name for name in modules if importlib.util.find_spec(name) is None)
    assert not missing, f"public-api.md names advanced modules that do not exist: {missing}"


def test_public_tier_points_at_the_facade_contract_test():
    gates = re.findall(r"`(tests/[\w/]+\.py)`", _section("Public"))
    assert "tests/unit/sose/cli/test_public_api_contract.py" in gates
    missing = [path for path in gates if not (DOC.parents[2] / path).is_file()]
    assert not missing, f"public-api.md names gate tests that do not exist: {missing}"
