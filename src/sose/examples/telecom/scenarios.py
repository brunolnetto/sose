from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sose.scenarios import AttributeEffect, Scenario, ScheduledTrigger

ORIGIN = datetime(2026, 10, 1, 8, tzinfo=UTC)


def provisioning_outage_scenario() -> Scenario:
    return Scenario(
        name="telecom-provisioning-outage",
        trigger=ScheduledTrigger(at=ORIGIN),
        duration=timedelta(hours=4),
        effects=(AttributeEffect("telecom.provisioning.available", False),),
    )
