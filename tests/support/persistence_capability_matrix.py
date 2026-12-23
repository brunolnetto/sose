"""Render the generated part of ``persistence-capability-matrix.md`` from its JSON (#907).

``docs/architecture/persistence-capability-matrix.v1.json`` is the source; the
Markdown between the generated markers must equal ``render(load())``. After editing
the JSON, regenerate the block with::

    python -c "from tests.support.persistence_capability_matrix import write; write()"
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MATRIX_JSON = ROOT / "docs/architecture/persistence-capability-matrix.v1.json"
MATRIX_MD = ROOT / "docs/architecture/persistence-capability-matrix.md"
BEGIN = "<!-- BEGIN GENERATED from persistence-capability-matrix.v1.json -->"
END = "<!-- END GENERATED -->"
SYMBOLS = {"tested": "**T**", "untested": "**G**", "not_provided": "N", "not_applicable": "—"}
LEGEND = {"tested": "T", "untested": "G", "not_provided": "N", "not_applicable": "—"}


def load() -> dict:
    return json.loads(MATRIX_JSON.read_text(encoding="utf-8"))


def _table(matrix: dict) -> list[str]:
    adapters = matrix["adapters"]
    lines = ["| Guarantee | " + " | ".join(f"`{name}`" for name in adapters) + " |",
             "|---|" + "---|" * len(adapters)]
    for guarantee in matrix["guarantees"]:
        row = matrix["cells"][guarantee["id"]]
        lines.append(f"| {guarantee['title']} | "
                     + " | ".join(SYMBOLS[row[name]["status"]] for name in adapters) + " |")
    return lines


def _support_tiers(matrix: dict) -> list[str]:
    tiers = matrix["support_tiers"]
    lines = ["## 1.0 support tiers", "", tiers["decision"], "",
             "| Adapter | Tier | Meaning |", "|---|---|---|"]
    for name in matrix["adapters"]:
        tier = tiers["adapters"][name]
        lines.append(f"| `{name}` | {tier.replace('_', ' ')} | {tiers['tiers'][tier]} |")
    return lines


def _evidence(matrix: dict) -> list[str]:
    lines: list[str] = []
    for guarantee in matrix["guarantees"]:
        flags = ", ".join(f"`{flag}`" for flag in guarantee["registry_flags"]) or "none"
        lines += ["", f"### {guarantee['title']}", "", guarantee["definition"], "",
                  f"Registry flags: {flags}.", ""]
        for name in matrix["adapters"]:
            cell = matrix["cells"][guarantee["id"]][name]
            symbol = LEGEND[cell["status"]]
            if cell["status"] == "tested":
                tests = "; ".join(f"`{test}`" for test in cell["tests"])
                mutations = ", ".join(cell["mutations"])
                text = f"{tests} (mutations: {mutations})"
                if cell.get("note"):
                    text += f". {cell['note']}"
            else:
                text = cell["reason"]
            lines.append(f"- `{name}` ({symbol}): {text}")
    return lines


def _mutations(matrix: dict) -> list[str]:
    audit = matrix["mutation_audit"]
    lines = ["", "## Mutation evidence", "",
             (f"A recorded audit, run by hand on {audit['run_on']} at commit "
              f"`{audit['commit'][:12]}`, unless the *Run* column names a later run. "
              f"{audit['method']} CI does not re-run it: "
              "the matrix tests check only that this record is consistent (ids, "
              "guarantees, results), not that each mutation still makes its cited "
              "test fail. Re-run it by hand when a cited test or adapter changes."), "",
             "| Mutation | Guarantee | File | Change | Tests run | Result | Run |",
             "|---|---|---|---|---|---|---|"]
    for mutation in matrix["mutations"]:
        run_on = mutation.get("run_on", audit["run_on"])
        commit = mutation.get("commit", audit["commit"])
        lines.append(f"| {mutation['id']} | {mutation['guarantee']} | `{mutation['file']}` | "
                     f"{mutation['change']} | {mutation['tests_run']} | {mutation['result']} | "
                     f"{run_on} `{commit[:12]}` |")
    return lines


def render(matrix: dict) -> str:
    lines = [BEGIN, "", *_support_tiers(matrix), "", "## Matrix", "",
             ("T: guaranteed and tested. G: guaranteed but untested. N: not provided. "
             "—: not applicable."), "", *_table(matrix), "", "## Evidence by guarantee",
             *_evidence(matrix), *_mutations(matrix), "", "## Known limitations", ""]
    lines += [f"- {item}" for item in matrix["limitations"]] or ["None recorded."]
    return "\n".join([*lines, "", END])


def generated_block(markdown: str) -> str:
    start, end = markdown.index(BEGIN), markdown.index(END)
    return markdown[start:end + len(END)]


def write() -> None:
    markdown = MATRIX_MD.read_text(encoding="utf-8")
    MATRIX_MD.write_text(markdown.replace(generated_block(markdown), render(load())),
                         encoding="utf-8")
