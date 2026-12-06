"""The Audit, CAPA and complaints documents agree with the code they describe (#738)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from sose.examples.audit_capa_complaints import invariants
from sose.examples.audit_capa_complaints import vocabulary as v
from sose.examples.audit_capa_complaints.config import AuditCapaComplaintsConfig
from sose.examples.audit_capa_complaints.metric_catalog import DEFINITIONS
from sose.examples.audit_capa_complaints.statecharts import (
    AuditChart,
    CapaChart,
    ComplaintChart,
    FindingChart,
)
from sose.examples.audit_capa_complaints.workload_chart import (
    DECISION_POINTS,
    WEIGHTS,
    WorkloadComplaintChart,
)

DOCS = Path(__file__).resolve().parents[5] / "docs/examples/audit-capa-complaints"
SECTIONS = (
    "## 1. Purpose and scope", "## 3. Glossary", "## 4. Entities and data model",
    "### 4.6 Entity relationship diagram", "## 5. StateCharts", "### 6.1 Process diagram",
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
    for name in (*v.ENTITY_TYPES, v.ENGINEER_RESOURCE):
        assert name in text


def test_the_invariants_are_the_ones_the_checker_reports() -> None:
    documented = re.findall(r"^- \*\*(ACC-R\d+):\*\*", _spec(), re.MULTILINE)
    checked = set(re.findall(r"ACC-R\d+", Path(invariants.__file__).read_text("utf-8")))
    assert len(documented) == len(set(documented))
    assert set(documented) == checked


@pytest.mark.parametrize(("heading", "chart"), [
    ("### 5.1 Audit", AuditChart), ("### 5.2 Finding", FindingChart),
    ("### 5.3 Complaint", ComplaintChart), ("### 5.4 CAPA", CapaChart),
    ("### 5.5 Workload complaint", WorkloadComplaintChart),
])
def test_each_state_diagram_shows_every_state_and_event(heading, chart) -> None:
    section = _section(_spec(), heading)
    for state in chart.states:
        assert re.search(rf"\b{state.id}\b", section), state.id
    for event in chart.events:
        assert f": {event.id}" in section, event.id


@pytest.mark.parametrize("reasons", [v.AUDIT_CANCEL_REASONS, v.WITHDRAWAL_REASONS,
                                     v.COMPLAINT_DISMISSAL_REASONS, v.CAPA_CANCEL_REASONS])
def test_every_accepted_reason_is_documented(reasons) -> None:
    text = _spec()
    charts = text[text.index("## 5. StateCharts"):text.index("## 6. Process")]
    assert all(f"`{reason}`" in charts for reason in reasons)


def test_the_configuration_table_names_every_field() -> None:
    section = _section(_spec(), "## 10. Configuration")
    for name in AuditCapaComplaintsConfig.model_fields:
        if name != "random_seed":
            assert f"`{name}`" in section, name


def test_the_workload_table_states_every_decision_and_weight() -> None:
    section = _section(_spec(), "## 12. Workload mode")
    for name, point in DECISION_POINTS.items():
        for event in point.candidates:
            assert f"`{event}` ({WEIGHTS[event]})" in section, event
        assert f"| `{name}` |" in section


def test_the_metric_table_matches_the_declarations() -> None:
    rows = re.findall(r"^\| `(quality\.[a-z_]+)` \| (\w+) \| (\w+) \| (\w+) \| ([^|]+) \|",
                      (DOCS / "metrics.md").read_text(encoding="utf-8"), re.MULTILINE)
    assert [row[0] for row in rows] == [item.metric_id for item in DEFINITIONS]
    for (_, derivability, evidence, unit, formula), item in zip(rows, DEFINITIONS, strict=True):
        assert derivability == item.derivability.value
        assert evidence == item.evidence.value
        assert unit == item.unit.value
        assert formula.strip() == item.formula
