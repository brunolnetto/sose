"""The split of canonicals inside ``sose.examples`` (ADR-0025 §2, #1093).

- ``sose.examples.canonical`` is the pure mechanism: it imports only ``sose.api``,
  ``sose.core``, ``sose.domain``, ``pydantic``, ``statemachine``, the standard
  library and itself.
- ``sose.examples.canonical_members`` holds the organization adapters (#1094). It may
  import ``sose.examples.canonical``, ``sose.examples.boundary_handoff``,
  ``sose.composition`` and whatever ``canonical`` may import. Only the catalog and the
  organization declarations (the top-level modules of ``sose.examples``) import it.

``import-rules.v1.json`` has no pair for this: both parts live in ``examples``.
"""

from __future__ import annotations

import sys
from pathlib import Path

from tests.unit.sose.bpmn.test_bpmn_module_isolation import (
    PACKAGE,
    _imports,
    _imports_of,
    _module_name,
)

CANONICAL = "sose.examples.canonical"
MEMBERS = "sose.examples.canonical_members"
MECHANISM_ALLOWED = ("sose.api", "sose.core", "sose.domain", "pydantic", "statemachine", CANONICAL)
MEMBERS_ALLOWED = (
    *MECHANISM_ALLOWED,
    MEMBERS,
    "sose.examples.boundary_handoff",
    "sose.composition",
)


def _within(name: str, roots) -> bool:
    return any(name == root or name.startswith(f"{root}.") for root in roots)


def _third_party_or_sose(name: str) -> bool:
    top = name.split(".")[0]
    return top not in sys.stdlib_module_names and top != "__future__"


def _modules(root: str) -> list[Path]:
    return [path for path in sorted(PACKAGE.rglob("*.py")) if _within(_module_name(path), (root,))]


def _offenders(root: str, allowed) -> dict[str, list[str]]:
    found = {
        _module_name(path): sorted(
            name
            for name in _imports(path)
            if _third_party_or_sose(name) and not _within(name, allowed)
        )
        for path in _modules(root)
    }
    return {module: names for module, names in found.items() if names}


def test_the_mechanism_imports_only_the_kernel_the_domain_contract_and_itself() -> None:
    assert _modules(CANONICAL), "the scan sees no canonical module"
    assert _offenders(CANONICAL, MECHANISM_ALLOWED) == {}


def test_the_member_adapters_import_only_what_the_adr_allows() -> None:
    assert _offenders(MEMBERS, MEMBERS_ALLOWED) == {}


def _may_import_members(module: str) -> bool:
    parts = module.split(".")
    top_level_example = len(parts) == 3 and parts[:2] == ["sose", "examples"]
    return module == "sose.examples.catalog" or top_level_example or _within(module, (MEMBERS,))


def test_only_the_catalog_and_the_organization_declarations_import_the_members() -> None:
    importers = {
        _module_name(path)
        for path in sorted(PACKAGE.rglob("*.py"))
        if any(_within(name, (MEMBERS,)) for name in _imports(path))
    }
    assert {module for module in importers if not _may_import_members(module)} == set()


def test_the_guard_sees_forbidden_imports() -> None:
    names = _imports_of(
        "from sose.persistence.memory import MemoryPersistence\nimport os\n",
        "sose.examples.canonical.x",
        False,
    )
    assert {
        name
        for name in names
        if _third_party_or_sose(name) and not _within(name, MECHANISM_ALLOWED)
    } == {"sose.persistence.memory", "sose.persistence.memory.MemoryPersistence"}
    relative = _imports_of("from ..boundary_handoff import x", "sose.examples.canonical.y", False)
    assert "sose.examples.boundary_handoff" in relative
    assert not _may_import_members("sose.examples.storefront.intake")
    assert _may_import_members("sose.examples.commerce_organization")
