"""The Fleet domain specification keeps its required structure (#762)."""

from __future__ import annotations

import re
from pathlib import Path

SPEC = Path(__file__).resolve().parents[5] / "docs/examples/fleet-management/specification.md"
ENTITIES = (
    "Tenant", "Fleet", "Vehicle", "Driver", "Assignment", "Trip", "Telemetry observation",
    "Fuel transaction", "Toll transaction", "Maintenance work order",
)
SECTIONS = (
    "## 3. Glossary", "## 4. Entities and aggregates", "## 5. Relations and cardinality",
    "## 6. Configured, observed and derived", "## 7. Lifecycle boundaries",
    "## 8. Identifiers and timestamps", "## 9. Invariants", "## 10. Domain boundaries",
    "## 11. Ambiguities the domain does not resolve", "## 12. Non-goals",
)


def _text() -> str:
    return SPEC.read_text(encoding="utf-8")


def _headings() -> list[str]:
    return [line for line in _text().splitlines() if line.startswith("#")]


def test_the_specification_is_versioned() -> None:
    assert re.search(r"^- \*\*Version:\*\* 1\.0\.", _text(), re.MULTILINE)


def test_the_specification_keeps_its_required_sections() -> None:
    headings = _headings()
    assert [section for section in SECTIONS if section not in headings] == []


def test_every_entity_has_a_section_and_a_glossary_entry() -> None:
    headings, text = _headings(), _text()
    for number, entity in enumerate(ENTITIES, start=1):
        assert f"### 4.{number} {entity}" in headings
        assert re.search(rf"^\| {entity} \|", text, re.MULTILINE), entity


def test_invariant_identifiers_are_unique_and_classified() -> None:
    ids = re.findall(r"^- \*\*(FLEET-[A-Z]+\d+):\*\*", _text(), re.MULTILINE)
    assert len(ids) == len(set(ids)) > 0
    assert {identifier.split("-")[1].rstrip("0123456789") for identifier in ids} == {
        "R", "T", "X", "P",
    }


def test_the_three_domain_boundaries_are_stated() -> None:
    headings = _headings()
    for boundary in ("### 10.1 MRO", "### 10.2 Logistics & Transport", "### 10.3 Cards & Payments"):
        assert boundary in headings


def test_the_guardrails_on_fuel_and_toll_are_stated() -> None:
    text = " ".join(_text().split())
    assert "A fuel purchase is not fuel consumption" in text
    assert "a toll transaction does not identify a trip" in text


def test_the_specification_has_no_metric_section() -> None:
    assert not [h for h in _headings() if re.search(r"KPI|metric|formula", h, re.IGNORECASE)]
