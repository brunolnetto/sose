"""Audit, CAPA and complaint entities, identities and configuration validation (#738)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from sose.domain.entity import Entity
from sose.examples.audit_capa_complaints import identity
from sose.examples.audit_capa_complaints import vocabulary as v
from sose.examples.audit_capa_complaints.config import (
    DAY,
    AuditCapaComplaintsConfig,
    AuditCase,
    CapaAllowance,
    ComplaintCase,
    FindingCase,
)
from sose.examples.audit_capa_complaints.entities import (
    ENTITY_TYPES,
    AccEntityError,
    build_registry,
    new_entity,
    validate_entity,
)

T0 = datetime(2027, 4, 5, 8, tzinfo=UTC)
VALID = {
    v.AUDIT: {"owner_id": "o", "ordinal": 0, "area": "a", "scheduled_at": T0.isoformat(),
              "requirements": 3},
    v.FINDING: {"owner_id": "o", "ordinal": 0, "audit_id": "a-1", "requirement": "7.1"},
    v.COMPLAINT: {"owner_id": "o", "ordinal": 0, "product": "valve", "channel": "phone"},
    v.CAPA: {"owner_id": "o", "source_type": "finding", "source_entity_type": v.FINDING,
             "source_id": "f-1", "basis": "major", "due_at": T0.isoformat(), "rounds": 0},
}


@pytest.mark.parametrize("entity_type", v.ENTITY_TYPES)
def test_a_valid_record_starts_in_its_initial_state(entity_type) -> None:
    entity = new_entity(entity_type, "x-1", dict(VALID[entity_type]), T0)
    assert entity.state == {v.AUDIT: "planned", v.FINDING: "raised", v.COMPLAINT: "received",
                            v.CAPA: "investigating"}[entity_type]
    assert (entity.created_at, entity.updated_at) == (T0, T0)


@pytest.mark.parametrize(("entity_type", "name", "bad"), [
    (v.AUDIT, "requirements", 0), (v.AUDIT, "scheduled_at", "2027-04-05T08:00:00"),
    (v.AUDIT, "scheduled_at", "tomorrow"), (v.AUDIT, "scheduled_at", None),
    (v.FINDING, "requirement", ""), (v.FINDING, "ordinal", -1), (v.FINDING, "ordinal", True),
    (v.COMPLAINT, "product", None), (v.CAPA, "basis", "critical"),
    (v.CAPA, "source_type", "audit"), (v.CAPA, "rounds", 1.0), (v.CAPA, "owner_id", ""),
])
def test_a_bad_attribute_is_refused(entity_type, name, bad) -> None:
    with pytest.raises(AccEntityError, match=name):
        new_entity(entity_type, "x-1", {**VALID[entity_type], name: bad}, T0)


def test_an_unknown_type_or_state_is_refused() -> None:
    with pytest.raises(AccEntityError, match="not an Audit"):
        validate_entity(Entity(id="x", entity_type="acc_other", state="planned"))
    with pytest.raises(AccEntityError, match="state 'open'"):
        validate_entity(Entity(id="x", entity_type=v.CAPA, state="open",
                               attributes=dict(VALID[v.CAPA])))


def test_the_registry_binds_every_type_to_its_chart() -> None:
    registry = build_registry()
    assert [entity_type.name for entity_type in ENTITY_TYPES] == list(v.ENTITY_TYPES)
    assert all(registry.supports(name) for name in v.ENTITY_TYPES)


def test_identities_are_deterministic_scoped_and_checked() -> None:
    assert identity.audit_id("a", 0) == identity.audit_id("a", 0) != identity.audit_id("b", 0)
    assert identity.finding_id("audit", 0) != identity.finding_id("audit", 1)
    assert identity.complaint_id("a", 0) != identity.audit_id("a", 0)
    assert identity.capa_id("f-1") != identity.capa_id("f-2")
    assert identity.engineer_request_id("c-1") == "acc-engineer:c-1"
    for bad in (-1, True, 1.0):
        with pytest.raises(ValueError, match="ordinal"):
            identity.audit_id("a", bad)


def test_the_default_configuration_is_valid_and_whole_ticks() -> None:
    config = AuditCapaComplaintsConfig()
    assert config.tick_step == DAY and config.engineers == 2
    assert CapaAllowance().due("complaint") == 15 * DAY
    assert config.delivered_units_per_day == 400
    assert AuditCapaComplaintsConfig(delivered_units_per_day=None).delivered_units_per_day is None


@pytest.mark.parametrize(("kwargs", "message"), [
    ({"grade": "observation", "disputed": True}, "observation"),
    ({"grade": "observation", "ineffective_rounds": 1}, "observation"),
    ({"grade": "minor", "disputed": True, "ineffective_rounds": 1}, "disputed"),
])
def test_a_finding_case_is_consistent(kwargs, message) -> None:
    with pytest.raises(ValidationError, match=message):
        FindingCase(requirement="r", **kwargs)


@pytest.mark.parametrize(("kwargs", "message"), [
    ({"findings": (FindingCase(requirement="r", grade="minor", raised_after=DAY),)}, "fieldwork"),
    ({"findings": (FindingCase(requirement="r", grade="minor"),) * 2}, "distinct"),
    ({"requirements": 1, "findings": (FindingCase(requirement="r", grade="minor"),
                                      FindingCase(requirement="s", grade="minor"))}, "distinct"),
    ({"cancelled": True, "findings": (FindingCase(requirement="r", grade="minor"),)}, "cancelled"),
])
def test_an_audit_case_is_consistent(kwargs, message) -> None:
    with pytest.raises(ValidationError, match=message):
        AuditCase(**{"area": "a", "start_after": DAY, "requirements": 5, **kwargs})


def _complaint(after: int, duplicate_of: int | None = None) -> ComplaintCase:
    return ComplaintCase(product="p", received_after=after * DAY, duplicate_of=duplicate_of)


@pytest.mark.parametrize(("kwargs", "message"), [
    ({"start_at": datetime(2027, 4, 5)}, "timezone"),
    ({"complaints": (_complaint(1, duplicate_of=0),)}, "earlier complaint"),
    ({"complaints": (_complaint(1), _complaint(1, 0), _complaint(2, 1))}, "earlier complaint"),
    ({"complaints": (_complaint(3), _complaint(2, 0))}, "received after"),
    ({"delays": {"dispute": 10 * DAY}}, "dispute"),
    ({"delays": {"plan": timedelta(hours=36)}}, "delays.plan"),
    ({"complaints": (ComplaintCase(product="p", received_after=timedelta(hours=5)),)},
     "received_after"),
    ({"audits": (AuditCase(area="a", start_after=DAY, fieldwork=timedelta(hours=12),
                           requirements=2),)}, "fieldwork"),
    ({"allowance": {"major": timedelta(hours=1)}}, "allowance.major"),
    ({"engineers": 0}, "engineers"),
    ({"delivered_units_per_day": 0}, "delivered_units_per_day"),
])
def test_an_inconsistent_configuration_is_refused(kwargs, message) -> None:
    with pytest.raises(ValidationError, match=message):
        AuditCapaComplaintsConfig(**kwargs)


def test_a_finding_offset_must_be_whole_ticks() -> None:
    audit = AuditCase(area="a", start_after=DAY, fieldwork=2 * DAY, requirements=2, findings=(
        FindingCase(requirement="r", grade="minor", raised_after=timedelta(hours=3)),))
    with pytest.raises(ValidationError, match=r"findings\[0\]\.raised_after"):
        AuditCapaComplaintsConfig(audits=(audit,))
