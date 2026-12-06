"""Maintenance demand series of MRO workload mode (#756, ADR-0016 adapter).

The operational demand of the MRO domain is the stream of maintenance work
requests: workload work orders, each created by the seeded arrival process at
its authoritative ``arrived_at`` with a drawn ``repair_minutes`` work content.
Neither value is changed by planning, stock, technicians, bays, preemption or
cancellation, so both are observable before and independently of any forecast.

Not demand (see ``docs/architecture/operations-demand-forecast.md``):

- completed or closed work orders, technician hours actually worked: throughput,
  censored by capacity and cancellation;
- ``part_demand`` records: dependent demand, raised only on a stock shortage.
"""

from __future__ import annotations

from sose.workload.forecast_target import ForecastTarget

from .workload_flow import CASE_TYPE, DEFAULT_REPAIR_MINUTES


def requested_repair_minutes(case, config) -> float:
    """Work content the request asks for; the workload default when not drawn."""
    return float(case.attributes.get("repair_minutes", DEFAULT_REPAIR_MINUTES))


WORK_ORDERS_REQUESTED = ForecastTarget(
    name="mro.work_orders_requested", unit="work_orders",
    history_source=f"{CASE_TYPE} arrivals: count of work orders whose arrived_at is in the bucket",
    demand=lambda case, config: 1.0, poisson_counts=True,
)
REPAIR_MINUTES_REQUESTED = ForecastTarget(
    name="mro.repair_minutes_requested", unit="technician_minutes",
    history_source=(f"{CASE_TYPE} arrivals: sum of requested repair_minutes (default "
                    f"{DEFAULT_REPAIR_MINUTES:g}) of work orders whose arrived_at is in the bucket"),
    demand=requested_repair_minutes,
)
FORECAST_TARGETS = {target.name: target for target in (WORK_ORDERS_REQUESTED, REPAIR_MINUTES_REQUESTED)}
