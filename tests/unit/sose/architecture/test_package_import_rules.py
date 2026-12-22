"""Package import rules of ``src/sose`` (ADR-0021, ``docs/architecture/import-rules.v1.json``).

* Contracts are hard rules that hold today, for runtime and ``TYPE_CHECKING`` imports alike.
* The baseline freezes the current direct edges: a new edge fails, and so does a baseline
  entry whose edge is gone, so the baseline only shrinks.
* The target layer order is reported, never enforced beyond the baseline.
"""
from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path

from tests.support.import_graph import ImportEdge, as_mapping, edge_sets, scan, top_level_names

REPO = Path(__file__).resolve().parents[4]
SRC = REPO / "src"
RULES_PATH = REPO / "docs" / "architecture" / "import-rules.v1.json"
RULES_REL = RULES_PATH.relative_to(REPO).as_posix()
RULES = json.loads(RULES_PATH.read_text(encoding="utf-8"))
EDGES = scan(SRC)
PACKAGES = top_level_names(SRC / "sose") | {"sose"}
Pair = tuple[str, str]


def _pairs(mapping: dict[str, list[str]]) -> set[Pair]:
    return {(source, target) for source, targets in mapping.items() for target in targets}


def _sites(pairs: Iterable[Pair], type_checking: bool | None = None) -> list[str]:
    wanted = set(pairs)
    return [
        f"  {e.source} -> {e.target}: {e.where()}" for e in EDGES
        if (e.source, e.target) in wanted
        and (type_checking is None or e.type_checking == type_checking)
    ]


def _sources(contract: dict) -> set[str]:
    sources = PACKAGES if contract["sources"] == "*" else set(contract["sources"])
    return sources - set(contract.get("except_sources", ()))


def _breaks(contract: dict, edge: ImportEdge) -> bool:
    if edge.source not in _sources(contract):
        return False
    if "allowed" in contract:
        return edge.target not in contract["allowed"]
    return edge.target in contract["forbidden"]


def test_contracts_hold() -> None:
    failures = []
    for contract in RULES["contracts"]:
        offending = [e for e in EDGES if _breaks(contract, e)]
        if offending:
            failures.append(
                f"contract {contract['id']!r} ({contract['why']}):\n"
                + "\n".join(f"  {e.source} -> {e.target}: {e.where()}" for e in offending))
    assert not failures, (
        "Import contract broken. Contracts are hard rules: remove the import, or change the "
        f"contract in {RULES_REL} with an ADR-0021 sign-off.\n" + "\n".join(failures))


def _check_baseline(kind: str, current: set[Pair], type_checking: bool) -> None:
    frozen = _pairs(RULES["baseline"][kind])
    new, stale = sorted(current - frozen), sorted(frozen - current)
    message = []
    if new:
        message.append(
            f"New {kind} package edge(s), not in baseline.{kind} of {RULES_REL}:\n"
            + "\n".join(_sites(new, type_checking))
            + "\nRemove the import, or add the edge to the baseline in this PR with a "
            "reviewer's sign-off (ADR-0021).")
    if stale:
        message.append(
            f"Stale baseline.{kind} entr(ies) in {RULES_REL}; the edge is gone, delete the "
            "entry so the baseline only shrinks:\n"
            + "\n".join(f"  {source} -> {target}" for source, target in stale))
    assert not message, "\n\n".join(message)


def test_no_runtime_edge_outside_the_baseline() -> None:
    _check_baseline("runtime", edge_sets(EDGES)[0], type_checking=False)


def test_no_type_checking_edge_outside_the_baseline() -> None:
    _check_baseline("type_checking", edge_sets(EDGES)[1], type_checking=True)


def test_baseline_is_sorted_and_disjoint() -> None:
    for kind, mapping in RULES["baseline"].items():
        assert mapping == as_mapping(_pairs(mapping)), f"baseline.{kind} must be sorted"
    both = _pairs(RULES["baseline"]["runtime"]) & _pairs(RULES["baseline"]["type_checking"])
    assert not both, f"a pair is runtime or type_checking, never both: {sorted(both)}"


def _layer_of() -> dict[str, int]:
    return {
        package: index
        for index, layer in enumerate(RULES["layers"]) for package in layer["packages"]
    }


def test_layers_name_every_package_once() -> None:
    listed = [p for layer in RULES["layers"] for p in layer["packages"]]
    assert len(listed) == len(set(listed)), "a package sits in two layers"
    assert set(listed) == PACKAGES, (
        f"layers must list every top-level package of src/sose exactly once; missing "
        f"{sorted(PACKAGES - set(listed))}, unknown {sorted(set(listed) - PACKAGES)}")


def test_contracts_name_real_packages() -> None:
    for contract in RULES["contracts"]:
        named = set(contract.get("allowed", ())) | set(contract.get("forbidden", ()))
        named |= set(contract.get("except_sources", ()))
        if contract["sources"] != "*":
            named |= set(contract["sources"])
        assert named <= PACKAGES, (contract["id"], sorted(named - PACKAGES))


def test_report_baseline_edges_against_the_target_layers(capsys) -> None:
    """Informational: count frozen edges that point to the same or a higher layer."""
    layer = _layer_of()
    report = []
    for kind in ("runtime", "type_checking"):
        frozen = _pairs(RULES["baseline"][kind])
        upward = sorted(p for p in frozen if layer[p[1]] >= layer[p[0]])
        report.append(f"{kind}: {len(upward)} of {len(frozen)} baseline edges against the "
                      "target layer order")
        report.extend(f"  {source} -> {target}" for source, target in upward)
    with capsys.disabled():
        print("\n[ADR-0021] " + "\n".join(report))
