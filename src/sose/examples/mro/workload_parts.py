"""Spare parts of MRO workload work orders: kitting, part demands and procurement.

Parts are a constraint, never a sampled decision. Released work orders draw
``part_quantity`` from the durable ``spare_parts`` container first come first
served: while an earlier order waits for material, a later one waits too, so
procured stock reaches orders in arrival order. A waiting order raises a
canonical ``part_demand`` whose procurement puts the same quantity back into the
container ``part_lead_minutes`` after it was raised (received at the first tick
boundary at or after that time). Stock on hand plus outstanding procurement
therefore always covers the material-waiting orders, so no order starves.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sose.core.entity_reads import entity_reads_of
from sose.core.identity import deterministic_id
from sose.domain.entity import Entity

from .simulation_runtime import PART_SKU

PART_DEMAND_TYPE = "part_demand"
PART_CONTAINER = "spare_parts"
DEFAULT_PART_QUANTITY = 1.0
DEFAULT_PART_LEAD_MINUTES = 240.0


@dataclass(slots=True)
class PartsPass:
    """What one reconcile pass knows about part requests and the FIFO queue."""

    requests: set[str] = field(default_factory=set)
    blocked: bool = False


def issue_request_id(case_id: str) -> str:
    return f"mro-workload:issue:{case_id}"


def restock_request_id(case_id: str) -> str:
    return f"mro-workload:restock:{case_id}"


def part_demand_key(case_id: str) -> tuple[object, ...]:
    return ("mro-workload", case_id, "part-demand")


def part_demand_id(case_id: str) -> str:
    return deterministic_id("entity", PART_DEMAND_TYPE, *part_demand_key(case_id))


def part_quantity(case) -> float:
    return float(case.attributes.get("part_quantity", DEFAULT_PART_QUANTITY))


def stock_level(persistence) -> float:
    return next(s.level for s in persistence.container_states() if s.name == PART_CONTAINER)


def start_pass(persistence) -> PartsPass:
    requests = {i.request_id for i in persistence.container_operation_intents()}
    requests |= {r.request_id for r in persistence.container_operation_results()}
    return PartsPass(requests=requests)


def dispatch(engine, entity, event: str) -> None:
    # The version makes the key unique per visit of a state.
    command = engine.context.commands.create(
        event, target=entity, correlation_id=entity.id,
        key=("mro-workload", entity.id, event, entity.version),
    )
    engine.dispatch(command)


def receive_procurements(persistence, engine, backend, cases, parts: PartsPass) -> None:
    """Put every procured quantity that is due into stock, once."""
    persistence = entity_reads_of(persistence)
    now = engine.context.clock.now
    for case in cases:
        request_id = restock_request_id(case.id)
        if request_id in parts.requests:
            continue
        demand = persistence.entity(PART_DEMAND_TYPE, part_demand_id(case.id))
        due = None if demand is None else demand.attributes.get("procurement_due_at")
        if due is None or datetime.fromisoformat(due) > now:
            continue
        engine.containers.put(
            backend, container_name=PART_CONTAINER, request_id=request_id,
            amount=float(demand.attributes["quantity"]), requested_at=backend.now,
        )
        parts.requests.add(request_id)
    backend.run_until(backend.now)


def _demand(persistence, engine, case, *, procure: bool) -> Entity:
    """The case's part demand; a new one procures its quantity when ``procure``."""
    persistence = entity_reads_of(persistence)
    existing = persistence.entity(PART_DEMAND_TYPE, part_demand_id(case.id))
    if existing is not None:
        return existing
    now = engine.context.clock.now
    attributes: dict[str, object] = {"sku": PART_SKU, "quantity": part_quantity(case), "work_order_id": case.id}
    if procure:
        lead = timedelta(minutes=float(case.attributes.get("part_lead_minutes", DEFAULT_PART_LEAD_MINUTES)))
        attributes["procurement_due_at"] = (now + lead).isoformat()
    demand = engine.context.entities.create(
        Entity, key=part_demand_key(case.id), entity_type=PART_DEMAND_TYPE, state="open",
        attributes=attributes,
    )
    with persistence.transaction(owner_id=engine.owner_id) as uow:
        uow.save_entity(demand)
    return demand


def _wait_for_material(persistence, engine, case) -> None:
    demand = _demand(persistence, engine, case, procure=True)
    if demand.state == "open":
        dispatch(engine, demand, "wait")
    if case.state == "released":
        dispatch(engine, case, "wait_for_material")


def kit(persistence, engine, backend, case, parts: PartsPass) -> bool:
    """Issue the case's parts if stock and queue allow; True once it has them."""
    request_id = issue_request_id(case.id)
    if request_id not in parts.requests:
        if parts.blocked or stock_level(persistence) < part_quantity(case):
            parts.blocked = True
            _wait_for_material(persistence, engine, case)
            return False
        engine.containers.get(
            backend, container_name=PART_CONTAINER, request_id=request_id,
            amount=part_quantity(case), requested_at=backend.now,
        )
        parts.requests.add(request_id)
        backend.run_until(backend.now)
    demand = _demand(persistence, engine, case, procure=False)
    if demand.state in {"open", "waiting_inventory"}:
        dispatch(engine, demand, "allocate")
    if case.state == "waiting_material":
        dispatch(engine, case, "material_ready")
    return True


def consume(persistence, engine, case) -> None:
    persistence = entity_reads_of(persistence)
    demand = persistence.entity(PART_DEMAND_TYPE, part_demand_id(case.id))
    if demand is not None and demand.state == "allocated":
        dispatch(engine, demand, "consume")
