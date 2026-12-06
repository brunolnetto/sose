"""Deterministic identities of the Sales Pipeline domain (#732).

Every identity is a ``deterministic_id`` over logical parts, scoped by the pipeline
(the job that owns the run), so two pipelines in one store never collide. Natural
keys (account and rep keys) and case ordinals come from the configuration; nothing
depends on wall-clock time, insertion order or a random UUID.
"""

from __future__ import annotations

from datetime import datetime

from sose.core.identity import deterministic_id


def _ordinal(value: int) -> int:
    if type(value) is not int or value < 0:
        raise ValueError("ordinal must be an int >= 0")
    return value


def account_id(pipeline: str, key: str) -> str:
    return deterministic_id("sose.sales.account", pipeline, key)


def rep_id(pipeline: str, key: str) -> str:
    return deterministic_id("sose.sales.rep", pipeline, key)


def quota_id(pipeline: str, rep_key: str, period_start: datetime) -> str:
    return deterministic_id("sose.sales.quota", pipeline, rep_key, period_start.isoformat())


def lead_id(pipeline: str, ordinal: int) -> str:
    """The lead of case ``ordinal`` (0-based) of the pipeline."""
    return deterministic_id("sose.sales.lead", pipeline, _ordinal(ordinal))


def opportunity_id(pipeline: str, ordinal: int) -> str:
    """The opportunity of case ``ordinal``; the same whether or not it had a lead."""
    return deterministic_id("sose.sales.opportunity", pipeline, _ordinal(ordinal))


def contract_id(opportunity: str) -> str:
    """The contract of an opportunity. v1 has at most one contract per opportunity."""
    return deterministic_id("sose.sales.contract", opportunity, 0)


def rep_request_id(rep_key: str, opportunity: str) -> str:
    """The durable rep-capacity request that an opportunity holds while open."""
    return f"sales-rep:{rep_key}:{opportunity}"
