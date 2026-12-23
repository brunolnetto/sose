"""Package import rules of ``src/sose`` (ADR-0021, ``docs/architecture/import-rules.v1.json``).

* Contracts are hard rules that hold today, for runtime and ``TYPE_CHECKING`` imports alike.
* The baseline freezes the current direct edges: a new edge fails, and so does a baseline
  entry whose edge is gone, so the baseline only shrinks.
* For the pairs that go against the target layer order (debt), the baseline also freezes
  the number of import statements per file: more fails, fewer fails until it is lowered.
* The target layer order is reported, never enforced beyond the baseline.
* ADR-0021 is accepted (#1000): the baseline is frozen under the ceiling in
  ``docs/architecture/import-rules-ceiling.v1.json``. Adding an edge to the baseline, or
  raising a debt pair's statement total, fails; only shrinking passes.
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
CEILING_PATH = REPO / "docs" / "architecture" / "import-rules-ceiling.v1.json"
CEILING_REL = CEILING_PATH.relative_to(REPO).as_posix()
CEILING = json.loads(CEILING_PATH.read_text(encoding="utf-8"))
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
        f"contract in {RULES_REL} through a new ADR (ADR-0021 is accepted).\n" + "\n".join(failures))


def _check_baseline(kind: str, current: set[Pair], type_checking: bool) -> None:
    frozen = _pairs(RULES["baseline"][kind])
    new, stale = sorted(current - frozen), sorted(frozen - current)
    message = []
    if new:
        message.append(
            f"New {kind} package edge(s), not in baseline.{kind} of {RULES_REL}:\n"
            + "\n".join(_sites(new, type_checking))
            + "\nRemove the import. The baseline is frozen (ADR-0021, accepted in #1000) "
            f"and may only shrink below {CEILING_REL}.")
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
    for kind in ("runtime", "type_checking"):
        mapping = RULES["baseline"][kind]
        assert mapping == as_mapping(_pairs(mapping)), f"baseline.{kind} must be sorted"
    both = _pairs(RULES["baseline"]["runtime"]) & _pairs(RULES["baseline"]["type_checking"])
    assert not both, f"a pair is runtime or type_checking, never both: {sorted(both)}"


def _layer_of() -> dict[str, int]:
    return {
        package: index
        for index, layer in enumerate(RULES["layers"]) for package in layer["packages"]
    }


DebtCounts = dict[str, dict[str, int]]


def debt_statement_problems(
    edges: Iterable[ImportEdge], frozen: DebtCounts, layer: dict[str, int],
) -> list[str]:
    """Compare runtime import statements of debt pairs, per file, with the frozen counts.

    A debt pair points to the same or a higher layer. Its statements are counted per file
    (distinct lines), so moving lines inside a file does not churn the baseline.
    """
    lines: dict[tuple[str, str], set[int]] = {}
    for e in edges:
        if not e.type_checking and layer[e.target] >= layer[e.source]:
            lines.setdefault((f"{e.source} -> {e.target}", e.path), set()).add(e.line)
    keys = set(lines) | {(pair, path) for pair, files in frozen.items() for path in files}
    problems = []
    for pair, path in sorted(keys):
        found = sorted(lines.get((pair, path), ()))
        allowed = frozen.get(pair, {}).get(path, 0)
        if len(found) > allowed:
            problems.append(
                f"  {pair}: {path} has {len(found)} import statement(s) at line(s) "
                f"{', '.join(map(str, found))}; the baseline allows {allowed}. This adds debt "
                "against the target layer order: remove the import. A count may move between "
                "files of one pair, but the pair's total may not exceed its frozen ceiling "
                f"in {CEILING_REL} (ADR-0021, #1000).")
        elif len(found) < allowed:
            target = f"lower the count to {len(found)}" if found else "delete the entry"
            problems.append(
                f"  {pair}: {path} has {len(found)} import statement(s), the baseline says "
                f"{allowed}; {target} so the debt baseline only shrinks.")
    return problems


def test_debt_pairs_do_not_gain_import_statements() -> None:
    frozen = RULES["baseline"]["against_target_statements"]
    problems = debt_statement_problems(EDGES, frozen, _layer_of())
    assert not problems, (
        f"baseline.against_target_statements of {RULES_REL} is out of date:\n"
        + "\n".join(problems))


def test_debt_counts_cover_exactly_the_runtime_pairs_against_the_target() -> None:
    layer = _layer_of()
    upward = {
        f"{s} -> {t}" for s, t in _pairs(RULES["baseline"]["runtime"]) if layer[t] >= layer[s]}
    counted = RULES["baseline"]["against_target_statements"]
    assert set(counted) == upward, (
        "against_target_statements must list exactly the runtime baseline pairs that go "
        f"against the target layers; missing {sorted(upward - set(counted))}, "
        f"extra {sorted(set(counted) - upward)}")
    assert counted == {k: dict(sorted(v.items())) for k, v in sorted(counted.items())}, \
        "against_target_statements must be sorted"


def baseline_growth(baseline: dict, ceiling: dict) -> list[str]:
    """Where ``baseline`` exceeds the frozen ceiling: new pairs, or more debt statements."""
    problems = [
        f"  {kind}: {source} -> {target} is not in the ceiling"
        for kind in ("runtime", "type_checking")
        for source, target in sorted(_pairs(baseline[kind]) - _pairs(ceiling[kind]))]
    for pair, files in sorted(baseline["against_target_statements"].items()):
        total, allowed = sum(files.values()), ceiling["against_target_statements"].get(pair, 0)
        if total > allowed:
            problems.append(
                f"  against_target_statements: {pair} totals {total} statement(s), the "
                f"ceiling is {allowed}")
    return problems


def test_baseline_only_shrinks_below_the_frozen_ceiling() -> None:
    problems = baseline_growth(RULES["baseline"], CEILING)
    assert not problems, (
        f"The baseline in {RULES_REL} grew past {CEILING_REL}. ADR-0021 is accepted (#1000): "
        "the baseline is frozen and may only shrink. Remove the import instead; raising "
        "the ceiling amends ADR-0021 and needs a recorded maintainer decision.\n"
        + "\n".join(problems))


def test_ceiling_records_the_acceptance_decision() -> None:
    assert CEILING["decision"] == "#1000"
    assert CEILING["accepted"] == "2026-12-23"
    text = CEILING_PATH.read_text(encoding="utf-8")
    assert text == json.dumps(CEILING, indent=2, sort_keys=True) + "\n"


def test_baseline_growth_detects_new_pairs_and_higher_debt_totals() -> None:
    ceiling = {"runtime": {"low": ["high"]}, "type_checking": {},
               "against_target_statements": {"low -> high": 3}}
    moved = {"runtime": {"low": ["high"]}, "type_checking": {},
             "against_target_statements": {"low -> high": {"a.py": 1, "b.py": 2}}}
    assert baseline_growth(moved, ceiling) == []
    shrunk = {"runtime": {}, "type_checking": {}, "against_target_statements": {}}
    assert baseline_growth(shrunk, ceiling) == []
    grown = {"runtime": {"low": ["high", "mid"]}, "type_checking": {"mid": ["high"]},
             "against_target_statements": {"low -> high": {"a.py": 4}}}
    assert baseline_growth(grown, ceiling) == [
        "  runtime: low -> mid is not in the ceiling",
        "  type_checking: mid -> high is not in the ceiling",
        "  against_target_statements: low -> high totals 4 statement(s), the ceiling is 3",
    ]


def _edge(path: str, line: int, source: str = "low", target: str = "high") -> ImportEdge:
    return ImportEdge(source, target, path, line, f"sose.{target}", False)


SYNTHETIC_LAYERS = {"low": 0, "high": 1}


def test_debt_ratchet_fails_on_a_new_statement_naming_file_and_line() -> None:
    edges = [_edge("src/sose/low/a.py", 3), _edge("src/sose/low/a.py", 9),
             _edge("src/sose/low/b.py", 4), _edge("src/sose/high/x.py", 1, "high", "low")]
    problems = debt_statement_problems(
        edges, {"low -> high": {"src/sose/low/a.py": 1}}, SYNTHETIC_LAYERS)
    assert len(problems) == 2
    assert "src/sose/low/a.py has 2 import statement(s) at line(s) 3, 9" in problems[0]
    assert "the baseline allows 1" in problems[0]
    assert "src/sose/low/b.py has 1 import statement(s) at line(s) 4" in problems[1]
    assert "the baseline allows 0" in problems[1]


def test_debt_ratchet_fails_until_a_lower_count_is_recorded() -> None:
    frozen = {"low -> high": {"src/sose/low/a.py": 3, "src/sose/low/gone.py": 1}}
    problems = debt_statement_problems(
        [_edge("src/sose/low/a.py", 3)], frozen, SYNTHETIC_LAYERS)
    assert problems == [
        ("  low -> high: src/sose/low/a.py has 1 import statement(s), the baseline says 3; "
        "lower the count to 1 so the debt baseline only shrinks."),
        ("  low -> high: src/sose/low/gone.py has 0 import statement(s), the baseline says 1; "
        "delete the entry so the debt baseline only shrinks."),
    ]
    assert debt_statement_problems(
        [_edge("src/sose/low/a.py", 3)], {"low -> high": {"src/sose/low/a.py": 1}},
        SYNTHETIC_LAYERS) == []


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
        if kind == "runtime":
            statements = sum(
                sum(files.values())
                for files in RULES["baseline"]["against_target_statements"].values())
            report.append(f"  ({statements} import statements, ratcheted per file)")
        report.extend(f"  {source} -> {target}" for source, target in upward)
    with capsys.disabled():
        print("\n[ADR-0021] " + "\n".join(report))
