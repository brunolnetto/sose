"""Deterministic identities of the Audit, CAPA and complaints domain (#738).

Every identity is a ``deterministic_id`` over logical parts, scoped by the job that
owns the run (``owner``) or by the record it belongs to, so two runs in one store
never collide. Nothing depends on wall-clock time, insertion order or a random UUID.
"""

from __future__ import annotations

from sose.core.identity import deterministic_id


def _ordinal(value: int) -> int:
    if type(value) is not int or value < 0:
        raise ValueError("ordinal must be an int >= 0")
    return value


def audit_id(owner: str, ordinal: int) -> str:
    """The configured audit ``ordinal`` (0-based) of a canonical run."""
    return deterministic_id("sose.acc.audit", owner, _ordinal(ordinal))


def finding_id(audit: str, ordinal: int) -> str:
    """Finding ``ordinal`` of an audit."""
    return deterministic_id("sose.acc.finding", audit, _ordinal(ordinal))


def complaint_id(owner: str, ordinal: int) -> str:
    """The configured complaint ``ordinal`` of a canonical run."""
    return deterministic_id("sose.acc.complaint", owner, _ordinal(ordinal))


def capa_id(source: str) -> str:
    """The CAPA opened for a nonconformity or an upheld complaint (at most one each)."""
    return deterministic_id("sose.acc.capa", source)


def engineer_request_id(complaint: str) -> str:
    """The durable engineer request a complaint holds during its investigation."""
    return f"acc-engineer:{complaint}"
