"""Per-case and aggregate invariants of one workload run (#699).

Each check returns ``(holds, detail)``; the detail names the first violation.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sose.statecharts.topology import graph_from_statechart
from sose.workload.arrivals import arrival_offset_us
from sose.workload.support import arrived_at_attribute


@dataclass(frozen=True, slots=True)
class InvariantCheck:
    name: str
    assumptions: tuple[str, ...]
    evaluate: object


def _index_continuity(observation):
    for case in observation.cases:
        if case.entity is None:
            return False, f"case {case.index} is missing"
        if case.entity.attributes.get("workload_index") != case.index:
            return False, f"case {case.index} carries index {case.entity.attributes.get('workload_index')!r}"
    return True, None


def _arrival_conservation(observation):
    command = observation.support.arrival_command
    for case in observation.cases:
        arrivals = [e for e in case.transitions if e.payload.get("trigger") == command]
        if len(arrivals) != 1:
            return False, f"case {case.index} has {len(arrivals)} arrival transitions"
    return True, None


def _arrival_offsets(observation):
    """Arrival offsets recomputed from the configuration, up to the window end."""
    window_us = observation.window // timedelta(microseconds=1)
    offsets, previous, index = [], 0, 0
    while (offset := arrival_offset_us(observation.spec, domain=observation.domain, index=index,
                                       previous_us=previous)) is not None and offset <= window_us:
        offsets.append(offset)
        previous, index = offset, index + 1
    return offsets


def _arrival_replay(observation):
    offsets = _arrival_offsets(observation)
    if len(offsets) != observation.created:
        return False, f"{observation.created} cases created, {len(offsets)} arrivals configured in the window"
    command = observation.support.arrival_command
    for case, offset in zip(observation.cases, offsets, strict=True):
        expected = observation.start_at + timedelta(microseconds=offset)
        if case.entity is None or case.entity.attributes.get("arrived_at") != arrived_at_attribute(expected):
            return False, f"case {case.index} arrived_at differs from the configured {expected.isoformat()}"
        times = [e.occurred_at for e in case.transitions if e.payload.get("trigger") == command]
        if any(t != expected for t in times):
            return False, f"case {case.index} arrival event is not at {expected.isoformat()}"
    return True, None


def _legal_edges(chart_cls):
    chart = chart_cls()
    initial = str(chart.current_state_value) if hasattr(chart, "current_state_value") else None
    edges = {(e.source, e.event, target) for e in graph_from_statechart(chart).edges for target in e.targets}
    return initial, edges


def _precedence(observation):
    initial, edges = _legal_edges(observation.support.case_entity_type.chart_factory)
    for case in observation.cases:
        state = initial
        for event in case.transitions:
            step = (event.payload.get("from_state"), event.payload.get("trigger"), event.payload.get("to_state"))
            if step[0] != state:
                return False, f"case {case.index}: {step[1]!r} leaves {step[0]!r}, but the case was in {state!r}"
            if step not in edges:
                return False, f"case {case.index}: {step} is not a transition of the chart"
            state = step[2]
        if case.entity is not None and case.entity.state != state:
            return False, f"case {case.index} is stored in {case.entity.state!r}, its events end in {state!r}"
    return True, None


def _horizon(observation):
    horizon = observation.spec.horizon
    if horizon is None:
        return True, None
    if horizon.max_cases is not None and observation.created > horizon.max_cases:
        return False, f"{observation.created} cases exceed max_cases {horizon.max_cases}"
    if horizon.until is not None:
        end = observation.start_at + horizon.until
        late = [c.index for c in observation.cases
                if c.entity is not None and datetime.fromisoformat(c.entity.attributes["arrived_at"]) > end]
        if late:
            return False, f"case {late[0]} arrives after the horizon"
    return True, None


CHECKS = (
    InvariantCheck("index_continuity", ("every created index has exactly its case",), _index_continuity),
    InvariantCheck("arrival_conservation", ("every case arrives exactly once",), _arrival_conservation),
    InvariantCheck("arrival_replay", ("arrivals are recomputed from the configuration and seed",),
                   _arrival_replay),
    InvariantCheck("transition_precedence", ("every transition leaves the case's current state",
                                             "every transition is an edge of the case chart"), _precedence),
    InvariantCheck("horizon", ("no case is created beyond the configured horizon",), _horizon),
)
