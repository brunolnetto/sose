"""Invariants and operational metrics of a warehouse workload run (#744).

Everything is read back from the authoritative store: order entities and their
transition events, the workload lots and allocations, the resource definitions
and the reservation intervals stored on each order. Nominal capacity is used only
as the bound of the capacity invariant and the denominator of utilization; the
busy time is always the persisted reservation intervals.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta

from sose.core.entity_reads import entity_reads_of

from .workload import CASE_TYPE, STAGES, TERMINAL_STATES
from .workload_stock import ALLOCATION_TYPE, EPSILON, LOT_TYPE

TRANSITION = "entity.state_transition"
TERMINAL_EVENTS = frozenset({"ship", "cancel", "stock_out"})


@dataclass(frozen=True, slots=True)
class OrderRecord:
    order: object
    # trigger -> the times it occurred, in order
    events: dict[str, list[datetime]]

    def at(self, trigger: str) -> datetime | None:
        times = self.events.get(trigger)
        return times[0] if times else None


def order_records(persistence) -> list[OrderRecord]:
    persistence = entity_reads_of(persistence)
    events: dict[str, dict[str, list[datetime]]] = defaultdict(lambda: defaultdict(list))
    for event in sorted(persistence.events(), key=lambda e: (e.occurred_at, e.event_id)):
        if event.name == TRANSITION and event.entity_type == CASE_TYPE:
            events[event.entity_id][event.payload["trigger"]].append(event.occurred_at)
    orders = sorted((e for e in persistence.entities() if e.entity_type == CASE_TYPE),
                    key=lambda e: e.attributes["workload_index"])
    return [OrderRecord(order, dict(events[order.id])) for order in orders]


def unit_split(order) -> tuple[float, float, float]:
    """(shipped, short, cancelled) units of a terminal order."""
    allocated = float(order.attributes.get("units_allocated", 0.0))
    short = float(order.attributes.get("units_short", 0.0))
    if order.state == "shipped":
        return allocated, short, 0.0
    return 0.0, short, allocated


def _first_failure(records, check) -> tuple[bool, str | None]:
    for record in records:
        detail = check(record)
        if detail is not None:
            return False, f"order {record.order.attributes['workload_index']}: {detail}"
    return True, None


def _unit_conservation(record) -> str | None:
    order = record.order
    if order.state not in TERMINAL_STATES:
        return None
    shipped, short, cancelled = unit_split(order)
    if abs(float(order.attributes["units"]) - (shipped + short + cancelled)) > EPSILON:
        return f"units {order.attributes['units']} != shipped {shipped} + short {short} + cancelled {cancelled}"
    return None


def _single_terminal(record) -> str | None:
    terminal = sum(len(record.events.get(event, [])) for event in TERMINAL_EVENTS)
    expected = 1 if record.order.state in TERMINAL_STATES else 0
    if terminal != expected:
        return f"{terminal} terminal transitions in state {record.order.state!r}"
    return None


def _stage_order(record) -> str | None:
    """No stage starts before the previous one ends; each ends exactly when due."""
    previous = record.at("confirm")
    for stage in STAGES:
        started, ended = record.at(stage.start), record.at(stage.end)
        if started is None:
            return None if ended is None else f"{stage.end} without {stage.start}"
        if previous is None or started < previous:
            return f"{stage.start} before the previous stage ended"
        if ended is not None and ended != datetime.fromisoformat(record.order.attributes[f"{stage.name}_due_at"]):
            return f"{stage.end} at {ended.isoformat()} is not its due time"
        previous = ended
    return None


def _intervals(records, resource_stages) -> dict[str, list[tuple[datetime, datetime | None]]]:
    intervals: dict[str, list[tuple[datetime, datetime | None]]] = defaultdict(list)
    for record in records:
        for stage in resource_stages:
            acquired = record.order.attributes.get(f"{stage.name}_acquired_at")
            if acquired is None:
                continue
            released = record.order.attributes.get(f"{stage.name}_released_at")
            intervals[stage.resource].append((datetime.fromisoformat(acquired),
                                              None if released is None else datetime.fromisoformat(released)))
    return intervals


def reservation_intervals(persistence) -> dict[str, list[tuple[datetime, datetime | None]]]:
    """Per resource, the persisted ``(acquired, released)`` intervals; ``None`` while held."""
    return _intervals(order_records(persistence), STAGES)


def peak_holds(intervals) -> int:
    points = sorted([(start, 1) for start, _ in intervals]
                    + [(end, -1) for _, end in intervals if end is not None], key=lambda p: (p[0], p[1]))
    busy = peak = 0
    for _, delta in points:
        busy += delta
        peak = max(peak, busy)
    return peak


def _capacity(persistence) -> tuple[bool, str | None]:
    capacities = {d.name: d.capacity for d in persistence.resource_definitions()}
    for resource, intervals in sorted(reservation_intervals(persistence).items()):
        peak = peak_holds(intervals)
        if peak > capacities[resource]:
            return False, f"{resource} held {peak} times at once, capacity {capacities[resource]}"
    return True, None


def _allocations_by_order(persistence) -> dict[str, list]:
    persistence = entity_reads_of(persistence)
    allocations = defaultdict(list)
    for allocation in persistence.entities():
        if allocation.entity_type == ALLOCATION_TYPE:
            allocations[allocation.attributes["order_id"]].append(allocation)
    return allocations


_ALLOCATION_STATE = {"shipped": {"shipped"}, "cancelled": {"released"}}


def _order_allocations(order, owned, claimed: dict[str, str]) -> str | None:
    ids = list(order.attributes.get("allocation_ids", []))
    for aid in ids:
        if claimed.setdefault(aid, order.id) != order.id:
            return f"allocation {aid} is claimed by two orders"
    if sorted(a.id for a in owned) != sorted(ids):
        return f"order {order.id} indexes {len(ids)} allocations, {len(owned)} reference it"
    total = sum(float(a.attributes["quantity"]) for a in owned)
    if abs(total - float(order.attributes.get("units_allocated", 0.0))) > EPSILON:
        return f"order {order.id} allocations total {total}, not units_allocated"
    wanted = _ALLOCATION_STATE.get(order.state)
    if wanted is not None and any(a.state not in wanted for a in owned):
        return f"order {order.id} is {order.state} with allocations in other states"
    return None


def _allocation_exclusivity(persistence, records) -> tuple[bool, str | None]:
    """Each allocation belongs to one order and matches its quantity and state."""
    by_order = _allocations_by_order(persistence)
    claimed: dict[str, str] = {}
    for record in records:
        detail = _order_allocations(record.order, by_order.get(record.order.id, []), claimed)
        if detail is not None:
            return False, detail
    return True, None


def _allocated_per_lot(persistence) -> tuple[dict[str, float], dict[str, float]]:
    """(committed, picked or shipped) quantity per lot."""
    persistence = entity_reads_of(persistence)
    committed, picked = defaultdict(float), defaultdict(float)
    for allocation in persistence.entities():
        if allocation.entity_type == ALLOCATION_TYPE and allocation.state != "released":
            target = committed if allocation.state == "committed" else picked
            target[allocation.attributes["lot_id"]] += float(allocation.attributes["quantity"])
    return committed, picked


def _lot_balance(lot, committed: float, picked: float) -> str | None:
    on_hand, allocated = float(lot.attributes["on_hand"]), float(lot.attributes["allocated"])
    if not -EPSILON <= allocated <= on_hand + EPSILON:
        return f"lot {lot.id} has allocated {allocated} outside [0, on_hand {on_hand}]"
    if abs(float(lot.attributes["initial_on_hand"]) - on_hand - picked) > EPSILON:
        return f"lot {lot.id} on-hand {on_hand} does not account for {picked} picked"
    if abs(allocated - committed) > EPSILON:
        return f"lot {lot.id} allocated {allocated}, committed allocations {committed}"
    return None


def _stock_conservation(persistence) -> tuple[bool, str | None]:
    """Per lot: initial = on-hand + picked; allocated = committed; 0 <= allocated <= on-hand."""
    persistence = entity_reads_of(persistence)
    committed, picked = _allocated_per_lot(persistence)
    for lot in persistence.entities():
        if lot.entity_type == LOT_TYPE and "initial_on_hand" in lot.attributes:
            detail = _lot_balance(lot, committed[lot.id], picked[lot.id])
            if detail is not None:
                return False, detail
    return True, None


def check_invariants(persistence) -> dict[str, tuple[bool, str | None]]:
    """Per-order and aggregate invariants: name -> (holds, first violation)."""
    records = order_records(persistence)
    return {
        "unit_conservation": _first_failure(records, _unit_conservation),
        "single_terminal_state": _first_failure(records, _single_terminal),
        "stage_order_and_exact_durations": _first_failure(records, _stage_order),
        "resource_capacity": _capacity(persistence),
        "allocation_exclusivity": _allocation_exclusivity(persistence, records),
        "stock_conservation": _stock_conservation(persistence),
    }


def _on_time_rate(shipped) -> float | None:
    """Share of shipped orders with a declared promise that shipped by it."""
    promised = [r for r in shipped if r.order.attributes.get("promised_by") is not None]
    if not promised:
        return None
    on_time = [r for r in promised if r.at("ship") <= datetime.fromisoformat(r.order.attributes["promised_by"])]
    return len(on_time) / len(promised)


def _mean(values: list[timedelta]) -> timedelta | None:
    return sum(values, timedelta(0)) / len(values) if values else None


def _ratio(numerator: float, denominator: float) -> float | None:
    return numerator / denominator if denominator else None


def utilization(persistence, *, start_at: datetime, until: datetime) -> dict[str, float]:
    """Per resource: reserved time over capacity times the window; open holds count until ``until``."""
    window = until - start_at
    capacities = {d.name: d.capacity for d in persistence.resource_definitions()}
    return {
        resource: sum(((end or until) - begin for begin, end in spans), timedelta(0)) / (capacities[resource] * window)
        for resource, spans in reservation_intervals(persistence).items()
    }


def fulfillment_metrics(persistence, *, start_at: datetime, until: datetime) -> dict[str, object]:
    """Cycle time, on-time rate, fill rate, throughput and reservation utilization."""
    records = order_records(persistence)
    shipped = [r for r in records if r.order.state == "shipped"]
    # Fill rate is over the units customers kept ordering: cancellations are excluded.
    kept = [r.order for r in records if r.order.state in {"shipped", "stocked_out"}]
    cycle = [r.at("ship") - datetime.fromisoformat(r.order.attributes["arrived_at"]) for r in shipped]
    return {
        "orders": len(records),
        "shipped": len(shipped),
        "mean_cycle_time": _mean(cycle),
        "on_time_rate": _on_time_rate(shipped),
        "fill_rate": _ratio(sum(unit_split(o)[0] for o in kept), sum(float(o.attributes["units"]) for o in kept)),
        "throughput_per_hour": len(shipped) / ((until - start_at) / timedelta(hours=1)),
        "utilization": utilization(persistence, start_at=start_at, until=until),
    }
