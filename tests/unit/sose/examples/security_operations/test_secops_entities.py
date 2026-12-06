"""Security Operations records, identities and configuration validate what they hold (#736)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from sose.domain.entity import Entity
from sose.examples.security_operations import identity
from sose.examples.security_operations import vocabulary as v
from sose.examples.security_operations.config import (
    ORIGIN,
    SecurityOperationsConfig,
    ThreatCase,
    VulnerabilityCase,
)
from sose.examples.security_operations.entities import (
    ENTITY_TYPES,
    SecurityEntityError,
    build_registry,
    new_entity,
    validate_entity,
)

AT = datetime(2027, 3, 1, 9, tzinfo=UTC)
GOOD = {
    v.THREAT: {"owner_id": "o", "ordinal": 0, "asset": "a", "technique": "t",
               "planned_onset_at": AT.isoformat()},
    v.DETECTION: {"owner_id": "o", "ordinal": 0, "source": "hunt", "asset": "a", "signal": "s",
                  "threat_id": None},
    v.INCIDENT: {"owner_id": "o", "detection_id": "d", "threat_id": "t", "asset": "a"},
    v.VULNERABILITY: {"owner_id": "o", "ordinal": 1, "asset": "a", "severity": "low",
                      "sla_due_at": AT.isoformat()},
    v.CONTROL: {"owner_id": "o", "key": "k", "family": "f"},
    v.CONTROL_TEST: {"owner_id": "o", "ordinal": 0, "control_id": "c",
                     "scheduled_at": AT.isoformat()},
}


@pytest.mark.parametrize("entity_type", v.ENTITY_TYPES)
def test_each_record_is_created_valid_in_its_initial_state(entity_type) -> None:
    entity = new_entity(entity_type, "id-1", dict(GOOD[entity_type]), AT)
    assert entity.entity_type == entity_type
    assert entity.created_at == entity.updated_at == AT
    assert validate_entity(entity) is entity


@pytest.mark.parametrize(("entity_type", "name", "value"), [
    (v.THREAT, "planned_onset_at", "2027-03-01T09:00:00"),
    (v.THREAT, "ordinal", -1),
    (v.DETECTION, "source", "rumour"),
    (v.DETECTION, "threat_id", ""),
    (v.VULNERABILITY, "severity", "urgent"),
    (v.VULNERABILITY, "sla_due_at", "tomorrow"),
    (v.CONTROL_TEST, "scheduled_at", 7),
])
def test_a_bad_attribute_is_refused(entity_type, name, value) -> None:
    with pytest.raises(SecurityEntityError, match=name):
        new_entity(entity_type, "id-1", {**GOOD[entity_type], name: value}, AT)


def test_an_unknown_type_or_state_is_refused() -> None:
    with pytest.raises(SecurityEntityError, match="not a Security Operations entity type"):
        validate_entity(Entity(id="x", entity_type="ticket", state="", attributes={}))
    entity = new_entity(v.DETECTION, "id-1", dict(GOOD[v.DETECTION]), AT)
    entity.state = "escalated"
    with pytest.raises(SecurityEntityError, match="has state"):
        validate_entity(entity)


def test_the_registry_holds_the_five_lifecycles() -> None:
    assert [item.name for item in ENTITY_TYPES] == list(v.LIFECYCLE_TYPES)
    registry = build_registry()
    assert all(registry.get(name) is not None for name in v.LIFECYCLE_TYPES)


def test_identities_are_deterministic_and_scoped() -> None:
    assert identity.threat_id("a", 0) == identity.threat_id("a", 0) != identity.threat_id("b", 0)
    threat = identity.threat_id("a", 0)
    assert identity.detection_id(threat, 0) != identity.detection_id(threat, 1)
    assert identity.benign_detection_id("a", 0) != identity.detection_id(threat, 0)
    assert identity.incident_id("d") != identity.incident_id("e")
    assert identity.vulnerability_id("a", 0) != identity.control_test_id("a", 0)
    assert identity.control_id("a", "mfa") != identity.control_id("b", "mfa")
    assert identity.analyst_request_id("d") == "secops-analyst:d"
    for bad in (-1, 1.0, True):
        with pytest.raises(ValueError, match="ordinal"):
            identity.threat_id("a", bad)


def test_the_default_configuration_is_the_reference_scenario() -> None:
    config = SecurityOperationsConfig()
    assert config.start_at == ORIGIN and config.analysts == 2
    assert [case.detection for case in config.threats] == ["alert", "alert", "hunt", "undetected"]
    assert config.sla.due("critical") == timedelta(days=2)
    assert config.first_sweep_after(ORIGIN) == ORIGIN + timedelta(days=2)
    assert config.first_sweep_after(ORIGIN + timedelta(days=2)) == ORIGIN + timedelta(days=4)
    assert config.first_sweep_after(ORIGIN + timedelta(hours=47)) == ORIGIN + timedelta(days=2)


@pytest.mark.parametrize(("change", "message"), [
    ({"start_at": datetime(2027, 3, 1)}, "timezone-aware"),
    ({"controls": [{"key": "a", "family": "f"}, {"key": "a", "family": "g"}],
      "control_tests": []}, "unique"),
    ({"control_tests": [{"control": "nope", "after": "P1D"}]}, "unknown controls"),
    ({"delays": {"triage": "PT90M"}}, "delays.triage"),
    ({"threats": [{"asset": "a", "technique": "t", "onset_after": "PT30M"}]},
     r"threats\[0\].onset_after"),
    ({"tick_step": "PT4H", "threats": [], "benign_alerts": [], "vulnerabilities": [],
      "control_tests": []}, "delays.alert"),
])
def test_a_bad_configuration_is_refused(change, message) -> None:
    with pytest.raises(ValidationError, match=message):
        SecurityOperationsConfig.model_validate(change)


@pytest.mark.parametrize(("case", "message"), [
    ({"detection": "undetected"}, "no verdict"),
    ({"verdicts": ()}, "a verdict per detection"),
    ({"verdicts": ("confirm", "dismiss")}, "only the last"),
])
def test_a_threat_states_a_coherent_detection_story(case, message) -> None:
    with pytest.raises(ValidationError, match=message):
        ThreatCase.model_validate({"asset": "a", "technique": "t", "onset_after": "PT1H", **case})


def test_a_fix_is_verified_after_remediation_starts() -> None:
    with pytest.raises(ValidationError, match="after its remediation starts"):
        VulnerabilityCase(asset="a", severity="high", discovered_after=timedelta(0),
                          start_after=timedelta(days=2), fixed_after=timedelta(days=1))
    assert VulnerabilityCase(asset="a", severity="high", discovered_after=timedelta(0),
                             outcome="open", start_after=timedelta(days=2),
                             fixed_after=timedelta(days=1)).outcome == "open"
