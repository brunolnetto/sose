"""Chart, resources and decision points of Manufacturing workload mode (#742).

See ``sose.examples.manufacturing.workload`` for the process the chart drives.
"""

from __future__ import annotations

from statemachine import State, StateChart

from sose.api import probabilistic_transitions
from sose.workload.decisions import DecisionPoint

from .simulation_runtime import MATERIAL_CAPACITY

CASE_TYPE = "manufacturing_workload_order"
MACHINE = "machine"
OPERATOR = "operator"
RAW_MATERIAL = "raw_material"
FINISHED_GOODS = "finished_goods"
# The canonical topology: one machine and one operator (``seed_happy_path``).
MACHINE_CAPACITY = 1
OPERATOR_CAPACITY = 1
# Opening raw-material stock: the canonical container's capacity. It also bounds
# total output, so the finished-goods container can never overflow.
RAW_MATERIAL_STOCK = MATERIAL_CAPACITY

# Events the reconciler takes deterministically; they are never sampled.
_DETERMINISTIC = {
    "arrive", "wait_for_material", "material_ready", "begin_setup", "repair",
    "begin_inspection", "rework_order", "resume_rework",
}


# Decision weights are model parameters (MECHANISTIC), not empirical frequencies.
@probabilistic_transitions(
    {
        "release": 0.95, "cancel": 0.05,
        "start_production": 0.9, "breakdown": 0.1,
        "complete": 0.8, "hold_quality": 0.2,
    },
    excluded_events=_DETERMINISTIC,
)
class ManufacturingWorkloadOrderChart(StateChart):
    pending = State(initial=True)
    planned = State()
    released = State()
    waiting_material = State()
    setup = State()
    producing = State()
    machine_down = State()
    inspection = State()
    quality_hold = State()
    rework = State()
    completed = State(final=True)
    cancelled = State(final=True)

    arrive = pending.to(planned)
    release = planned.to(released)
    wait_for_material = released.to(waiting_material)
    material_ready = waiting_material.to(released)
    begin_setup = released.to(setup)
    start_production = setup.to(producing)
    breakdown = setup.to(machine_down) | producing.to(machine_down)
    repair = machine_down.to(setup)
    begin_inspection = producing.to(inspection)
    hold_quality = inspection.to(quality_hold)
    rework_order = quality_hold.to(rework)
    resume_rework = rework.to(producing)
    complete = inspection.to(completed)
    cancel = planned.to(cancelled) | released.to(cancelled) | waiting_material.to(cancelled)


# The decisions are taken only in ``planned``, ``setup`` and ``inspection``,
# where the chart enables every candidate unconditionally.
RELEASE = DecisionPoint("release", frozenset({"release", "cancel"}), always_enabled=True)
SETUP = DecisionPoint("setup", frozenset({"start_production", "breakdown"}), always_enabled=True)
INSPECTION = DecisionPoint("inspection", frozenset({"complete", "hold_quality"}), always_enabled=True)

TERMINAL_STATES = frozenset({"completed", "cancelled"})
# States in which an order's issued material is work in process.
WIP_STATES = frozenset({"setup", "producing", "machine_down", "inspection", "quality_hold", "rework"})
