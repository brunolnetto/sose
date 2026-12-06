"""Deterministic identities of the Security Operations domain (#736).

Every identity is a ``deterministic_id`` over logical parts, scoped by the job that
owns the run (``owner``), so two runs in one store never collide. Keys and
ordinals come from the configuration or the workload case; nothing depends on
wall-clock time, insertion order or a random UUID.
"""

from __future__ import annotations

from sose.core.identity import deterministic_id


def _ordinal(value: int) -> int:
    if type(value) is not int or value < 0:
        raise ValueError("ordinal must be an int >= 0")
    return value


def threat_id(owner: str, ordinal: int) -> str:
    """The configured threat ``ordinal`` (0-based) of a canonical run."""
    return deterministic_id("sose.secops.threat", owner, _ordinal(ordinal))


def detection_id(threat: str, ordinal: int) -> str:
    """Detection ``ordinal`` of a threat: a threat may be detected again after a dismissal."""
    return deterministic_id("sose.secops.detection", threat, _ordinal(ordinal))


def benign_detection_id(owner: str, ordinal: int) -> str:
    """The detection of configured benign alert ``ordinal``: no threat caused it."""
    return deterministic_id("sose.secops.benign_detection", owner, _ordinal(ordinal))


def incident_id(detection: str) -> str:
    """The incident a confirmed detection opens (at most one)."""
    return deterministic_id("sose.secops.incident", detection)


def vulnerability_id(owner: str, ordinal: int) -> str:
    return deterministic_id("sose.secops.vulnerability", owner, _ordinal(ordinal))


def control_id(owner: str, key: str) -> str:
    return deterministic_id("sose.secops.control", owner, key)


def control_test_id(owner: str, ordinal: int) -> str:
    return deterministic_id("sose.secops.control_test", owner, _ordinal(ordinal))


def analyst_request_id(detection: str) -> str:
    """The durable analyst request a detection holds from triage to dismissal or containment."""
    return f"secops-analyst:{detection}"
