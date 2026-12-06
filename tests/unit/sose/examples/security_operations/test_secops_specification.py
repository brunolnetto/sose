"""The Security Operations documents agree with the code they describe (#736)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from sose.examples.security_operations import invariants
from sose.examples.security_operations import vocabulary as v
from sose.examples.security_operations.config import SecurityOperationsConfig
from sose.examples.security_operations.metric_catalog import DEFINITIONS
from sose.examples.security_operations.statecharts import (
    ControlTestChart,
    DetectionChart,
    IncidentChart,
    ThreatChart,
    VulnerabilityChart,
)
from sose.examples.security_operations.workload_chart import (
    DECISION_POINTS,
    WEIGHTS,
    SecurityWorkloadThreatChart,
)

DOCS = Path(__file__).resolve().parents[5] / "docs/examples/security-operations"
SECTIONS = (
    "## 1. Purpose and scope", "## 3. Glossary", "## 4. Entities and data model",
    "### 4.8 Entity relationship diagram", "## 5. StateCharts", "### 6.1 Process diagram",
    "### 6.3 Sad paths", "## 7. Invariants", "## 8. Evidence taxonomy",
    "## 9. Durable truth, restart and replay", "## 10. Configuration", "## 11. Metrics",
    "## 12. Workload mode", "## 13. Domain boundaries", "### 13.1 Resources",
    "## 14. Ambiguities the domain does not resolve", "## 15. Non-goals",
)


def _spec() -> str:
    return (DOCS / "specification.md").read_text(encoding="utf-8")


def _section(text: str, heading: str) -> str:
    start = text.index(heading)
    end = text.find("\n### ", start + len(heading))
    return text[start:] if end == -1 else text[start:end]


def test_the_specification_is_versioned_and_complete() -> None:
    text = _spec()
    assert re.search(r"^- \*\*Version:\*\* 1\.0\.", text, re.MULTILINE)
    headings = [line for line in text.splitlines() if line.startswith("#")]
    assert [section for section in SECTIONS if section not in headings] == []
    for diagram in ("erDiagram", "stateDiagram-v2", "flowchart LR"):
        assert f"```mermaid\n{diagram}" in text
    for name in (*v.ENTITY_TYPES, v.ANALYST_RESOURCE):
        assert name in text


def test_the_invariants_are_the_ones_the_checker_reports() -> None:
    documented = re.findall(r"^- \*\*(SECOPS-R\d+):\*\*", _spec(), re.MULTILINE)
    checked = set(re.findall(r"SECOPS-R\d+", Path(invariants.__file__).read_text("utf-8")))
    assert len(documented) == len(set(documented))
    assert set(documented) == checked


@pytest.mark.parametrize(("heading", "chart"), [
    ("### 5.1 Threat", ThreatChart), ("### 5.2 Detection", DetectionChart),
    ("### 5.3 Incident", IncidentChart), ("### 5.4 Vulnerability", VulnerabilityChart),
    ("### 5.5 Control test", ControlTestChart),
    ("### 5.6 Workload threat", SecurityWorkloadThreatChart),
])
def test_each_state_diagram_shows_every_state_and_event(heading, chart) -> None:
    section = _section(_spec(), heading)
    for state in chart.states:
        assert re.search(rf"\b{state.id}\b", section), state.id
    for event in chart.events:
        assert f": {event.id}" in section, event.id


def test_the_configuration_table_names_every_field() -> None:
    section = _section(_spec(), "## 10. Configuration")
    for name in SecurityOperationsConfig.model_fields:
        if name != "random_seed":
            assert f"`{name}`" in section, name


def test_the_workload_table_states_every_decision_and_weight() -> None:
    section = _section(_spec(), "## 12. Workload mode")
    for name, point in DECISION_POINTS.items():
        for event in point.candidates:
            assert f"`{event}` ({WEIGHTS[event]})" in section, event
        assert f"| `{name}` |" in section


def test_the_metric_table_matches_the_declarations() -> None:
    rows = re.findall(r"^\| `(security\.[a-z_]+)` \| (\w+) \| (\w+) \| (\w+) \| ([^|]+) \|",
                      (DOCS / "metrics.md").read_text(encoding="utf-8"), re.MULTILINE)
    assert [row[0] for row in rows] == [item.metric_id for item in DEFINITIONS]
    for (_, derivability, evidence, unit, formula), item in zip(rows, DEFINITIONS, strict=True):
        assert derivability == item.derivability.value
        assert evidence == ("none" if item.evidence is None else item.evidence.value)
        assert unit == item.unit.value
        assert formula.strip() == item.formula
