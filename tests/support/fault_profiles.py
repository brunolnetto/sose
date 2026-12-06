"""Shared fault-profile fixtures for the #707 fault-injection tests."""

from __future__ import annotations

from sose.export import Column, DatasetSchema

CUT = {"next_tick": 3, "logical_time": "2026-01-05T03:00:00+00:00"}
RUN = "run-1"


def col(name: str, type: str = "string", *, role: str = "authoritative",
        nullable: bool = False) -> Column:
    return Column(name=name, type=type, nullable=nullable, role=role, source="test")


SCHEMA = DatasetSchema(
    name="entity.case", kind="entity", entity_type="case", schema_version="1.0",
    row_key=("run_id", "entity_id"),
    columns=(col("run_id", role="identity"), col("entity_id", role="identity"),
             col("batch_id", role="operational"), col("priority"),
             col("effort", "number"), col("job_key"), col("note", nullable=True),
             col("arrived_at", "timestamp")),
)


def rows(n: int = 200) -> list[dict]:
    return [{"run_id": RUN, "entity_id": f"e-{i:04d}", "batch_id": "b-1",
             "priority": ("low", "high")[i % 2], "effort": float(i % 7),
             "job_key": f"workload-{i}", "note": None,
             "arrived_at": "2026-01-05T00:00:00+00:00"} for i in range(n)]


def rule(rule_id: str, fault: str, rate: float = 0.1, **params) -> dict:
    return {"rule_id": rule_id, "fault": fault, "dataset": "entity.case", "rate": rate, **params}


ALL_RULES = [
    rule("dup", "duplicate", copies=2),
    rule("late", "late_arrival", delay_seconds=3600),
    rule("null-priority", "missing_value", column="priority"),
    rule("absent-job-key", "missing_value", column="job_key", variant="absent"),
    rule("bad-effort", "invalid_value", column="effort", value=-1.0),
    rule("bad-priority-type", "schema_violation", column="arrived_at", variant="type_mismatch",
          value="yesterday"),
    rule("extra", "schema_violation", column="legacy_flag", variant="unexpected_column",
          value=True),
]


def doc(rules: list[dict] | None = None, **overrides) -> dict:
    doc = {
        "profile": "sose.fault_profile", "profile_version": "1.0", "name": "dq-demo",
        "revision": 1, "seed": 7, "ingestion_column": "ingested_at",
        "constraints": {"entity.case": {"priority": {"enum": ["low", "high"]},
                                        "effort": {"min": 0, "max": 10},
                                        "job_key": {"pattern": "workload-[0-9]+"}}},
        "rules": ALL_RULES if rules is None else rules,
    }
    doc.update(overrides)
    return doc
