"""Per-job workload driver: the cursor entity and the pre-advance top-up (TRD-0007 §3.3)."""

from __future__ import annotations

from bisect import bisect_right
from datetime import datetime, timedelta
from itertools import accumulate

from statemachine import State, StateChart

from sose.core.entity_reads import entity_reads_of
from sose.core.identity import deterministic_id
from sose.domain.entity import Entity
from sose.domain.registry import EntityType
from sose.probability import probabilistic_transitions
from sose.workload.arrivals import arrival_offset_us, draw
from sose.workload.spec import CategoricalAttribute, UniformAttribute, WorkloadSpec
from sose.workload.support import WorkloadSupport, arrived_at_attribute

CURSOR_TYPE = "sose.workload_cursor"
ARRIVAL_PRIORITY = 50


@probabilistic_transitions({}, excluded_events={"close"})
class WorkloadCursorChart(StateChart):
    """Bookkeeping only: the cursor takes no transitions while the job runs."""

    open = State(initial=True)
    closed = State(final=True)
    close = open.to(closed)


def register_workload_types(registry, support: WorkloadSupport) -> None:
    for entity_type in (EntityType(CURSOR_TYPE, WorkloadCursorChart), support.case_entity_type):
        if not registry.supports(entity_type.name):
            registry.register(entity_type)


def cursor_id(owner_id: str) -> str:
    return deterministic_id("entity", CURSOR_TYPE, "sose.workload.cursor", owner_id)


def case_key(owner_id: str, domain: str, spec: WorkloadSpec, index: int) -> tuple[object, ...]:
    return ("sose.workload.case", owner_id, domain, spec.stream, index)


def case_id(owner_id: str, domain: str, spec: WorkloadSpec, support: WorkloadSupport, index: int) -> str:
    key = case_key(owner_id, domain, spec, index)
    return deterministic_id("entity", support.case_entity_type.name, *key)


def draw_attributes(spec: WorkloadSpec, *, domain: str, index: int) -> dict[str, object]:
    values: dict[str, object] = {}
    for name in sorted(spec.attributes):
        attribute = spec.attributes[name]
        if isinstance(attribute, CategoricalAttribute):
            # Zero weights are never drawn; the clamp guards float rounding at the top.
            labels = sorted(label for label, weight in attribute.weights.items() if weight > 0)
            cumulative = list(accumulate(attribute.weights[label] for label in labels))
            u = draw(spec, domain=domain, index=index, mechanism=f"attribute:{name}")
            position = min(bisect_right(cumulative, u * cumulative[-1]), len(labels) - 1)
            values[name] = labels[position]
        elif isinstance(attribute, UniformAttribute):
            u = draw(spec, domain=domain, index=index, mechanism=f"attribute:{name}")
            values[name] = attribute.low + u * (attribute.high - attribute.low)
        else:
            values[name] = attribute.value
    return values


def _new_cursor(engine) -> Entity:
    return Entity(
        id=cursor_id(engine.owner_id),
        entity_type=CURSOR_TYPE,
        state="open",
        attributes={"next_index": 0, "last_offset_us": 0, "exhausted": False,
                    "tick": -1, "tick_first": 0, "tick_last": 0},
        created_at=engine.context.clock.now,
        updated_at=engine.context.clock.now,
    )


def top_up(engine, *, spec: WorkloadSpec, support: WorkloadSupport, domain: str,
           start_at: datetime) -> range:
    """Create and schedule every arrival due by the end of the tick about to run.

    Runs before ``Engine.advance_tick()`` in one owner transaction with the
    cursor. Idempotent per logical tick: a retried advance finds the cursor
    already at this tick and changes nothing. Returns the case indexes scheduled
    for this tick.
    """
    clock = engine.context.clock
    tick_end = clock.now + clock.step
    owner = engine.owner_id
    with engine.persistence.transaction(owner_id=owner) as uow:
        cursor = uow.get_entity(CURSOR_TYPE, cursor_id(owner)) or _new_cursor(engine)
        state = dict(cursor.attributes)
        if state["tick"] == clock.tick:
            return range(state["tick_first"], state["tick_last"])
        first = index = state["next_index"]
        previous = state["last_offset_us"]
        commands = []
        while not state["exhausted"]:
            offset = arrival_offset_us(spec, domain=domain, index=index, previous_us=previous)
            if offset is None:
                state["exhausted"] = True
                break
            arrived_at = start_at + timedelta(microseconds=offset)
            if arrived_at > tick_end:
                break
            if arrived_at < clock.now:
                raise RuntimeError(f"workload arrival {index} is before the current tick")
            commands.append(_create_case(engine, uow, spec=spec, support=support, domain=domain,
                                         index=index, arrived_at=arrived_at))
            index, previous = index + 1, offset
        engine.scheduler.schedule_in(uow, tuple(commands), priority=ARRIVAL_PRIORITY)
        state.update(next_index=index, last_offset_us=previous, tick=clock.tick,
                     tick_first=first, tick_last=index)
        cursor.attributes = state
        cursor.updated_at = clock.now
        uow.save_entity(cursor)
    return range(first, index)


def _create_case(engine, uow, *, spec, support, domain, index, arrived_at):
    key = case_key(engine.owner_id, domain, spec, index)
    case = support.create_case(
        engine.context,
        key=key,
        index=index,
        arrived_at=arrived_at,
        attributes=draw_attributes(spec, domain=domain, index=index),
    )
    if case.entity_type != support.case_entity_type.name or case.id != case_id(
        engine.owner_id, domain, spec, support, index,
    ):
        raise ValueError("create_case must create the declared case type with the given key")
    if uow.get_entity(case.entity_type, case.id) is not None:
        raise RuntimeError(f"workload case {index} exists beyond the cursor: {case.id}")
    case.attributes.setdefault("workload_index", index)
    case.attributes.setdefault("arrived_at", arrived_at_attribute(arrived_at))
    uow.save_entity(case)
    return engine.context.commands.create(
        support.arrival_command,
        target=case,
        due_at=arrived_at,
        correlation_id=case.id,
        payload={"workload_index": index},
        key=("sose.workload.arrival", domain, spec.stream, index),
    )


def tick_case_ids(persistence, *, owner_id: str, spec: WorkloadSpec, support: WorkloadSupport,
                  domain: str) -> tuple[str, ...]:
    """IDs of the cases scheduled for the most recent topped-up tick."""
    cursor = entity_reads_of(persistence).entity(CURSOR_TYPE, cursor_id(owner_id))
    if cursor is None:
        return ()
    first, last = cursor.attributes["tick_first"], cursor.attributes["tick_last"]
    return tuple(case_id(owner_id, domain, spec, support, i) for i in range(first, last))
