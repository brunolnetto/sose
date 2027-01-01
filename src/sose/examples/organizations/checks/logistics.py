"""Logistics' own rules: a reading's cause is earlier (#1059), a delivered delivery has its reading (#1060)."""

from __future__ import annotations

from datetime import datetime

from sose.examples.organization_run.references import Check


def _reading_causes(check: Check) -> None:
    """A reading's cause is an earlier reading, or the hand-over message of its own delivery."""
    readings, deliveries = check.ids("logistics_route_reading"), check.ids("logistics_delivery")
    for row in check.rows.get("logistics_route_reading", ()):
        cause = readings.get(row["causation_id"])
        if cause is None:
            message = deliveries.get(row["delivery_id"], {}).get("message_id")
            holds = row["sequence"] == 1 and row["causation_id"] == message
        else:
            holds = datetime.fromisoformat(cause["observed_at"]) < datetime.fromisoformat(row["observed_at"])
        check.expect("logistics_route_reading.causation_id earlier", row["entity_id"], holds)


def _delivered_readings(check: Check) -> None:
    """A delivery is delivered only with its delivery reading in the export (#1060)."""
    read = {row["delivery_id"] for row in check.rows.get("logistics_route_reading", ()) if row["kind"] == "delivered"}
    for row in check.rows.get("logistics_delivery", ()):
        if row["state"] == "delivered":
            check.expect("delivered logistics_delivery has its delivered reading", row["entity_id"],
                         row["entity_id"] in read)


def check(check: Check) -> None:
    _reading_causes(check)
    _delivered_readings(check)
