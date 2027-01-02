"""Wiring of the digital service provider's contracts (#1079).

Each digital-chain intake reads only its producer job's messages
(``source_job_id``), so the consumer's intake block is completed with the
producing job's id.
"""

from __future__ import annotations


def _source(consumer: dict, block: str, producer_id: str) -> None:
    consumer[block] = {**(consumer.get(block) or {}), "source_job_id": producer_id}


def marketing_intake(producer: dict, consumer: dict, *, producer_id: str, consumer_id: str) -> None:
    """Sales Pipeline works the leads of the producing Marketing funnel job."""
    _source(consumer, "marketing_intake", producer_id)


def sales_intake(producer: dict, consumer: dict, *, producer_id: str, consumer_id: str) -> None:
    """Subscription / SaaS subscribes the contracts the producing Sales Pipeline job won."""
    _source(consumer, "sales_intake", producer_id)


def subscription_intake(producer: dict, consumer: dict, *, producer_id: str, consumer_id: str) -> None:
    """Product usage grants and revokes the subscriptions of the producing Subscription / SaaS job."""
    _source(consumer, "subscription_intake", producer_id)
