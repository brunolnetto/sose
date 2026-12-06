"""The integrated Fleet scenarios (#769): one normal, four alternatives.

Each scenario is data: a seed, a script of ``scenarios.Step`` at logical ticks (one
tick is one hour after the dataset's ``start_at``) and the vehicle transitions the
script yields with that seed. Vehicles, drivers, assignments and trips are named by
index and ordinal, so their identities follow from the seed (#771, #764, #766). The
seeds were chosen so that the sampled branches take the path in ``summary``; the
weights are the charts' own. See ``docs/examples/fleet-management/scenarios.md``.
"""

from __future__ import annotations

from collections.abc import Mapping

from .scenarios import FleetScenario, Step, step


def _drive(vehicle: int, trip: int, assignment: int, tick: int) -> tuple[Step, ...]:
    """Plan and start a trip at ``tick``; take up to three sampled branches after it."""
    return (step(tick, "trip", vehicle=vehicle, trip=trip, assignment=assignment),
            *(step(tick + 1 + decision, "advance", vehicle=vehicle, trip=trip,
                   decision=decision) for decision in range(3)))


def _ordered(*groups: tuple[Step, ...] | Step) -> tuple[Step, ...]:
    """The steps of ``groups`` by tick; steps of one tick keep their written order."""
    flat = [item for group in groups
            for item in (group if isinstance(group, tuple) else (group,))]
    return tuple(sorted(flat, key=lambda item: item.tick))


REGULAR_OPERATION = FleetScenario(
    name="regular_operation", kind="normal", seed=3,
    summary=("Two drivers on two vehicles. Each trip completes; a fuel purchase and a "
             "toll occur during trips and are reported later; the assignments end."),
    steps=_ordered(
        step(0, "assign", ordinal=0, vehicle=0, driver=0),
        step(0, "assign", ordinal=1, vehicle=1, driver=1),
        _drive(0, 0, 0, 1),
        _drive(1, 0, 1, 2),
        step(5, "fuel", vehicle=0, external_id="F-100", occurred=1, minute=40, recorded=2,
             volume_ml=60_000, amount_minor=35_940),
        _drive(0, 1, 0, 6),
        step(6, "end_assignment", ordinal=1),
        step(10, "toll", vehicle=0, external_id="T-200", occurred=6, minute=20, posted=7,
             amount_minor=1_250),
        step(11, "end_assignment", ordinal=0),
    ),
    vehicle_triggers=(
        ("assign", "depart", "arrive", "depart", "arrive", "release"),
        ("assign", "depart", "arrive", "release"),
    ),
)

SCHEDULED_MAINTENANCE = FleetScenario(
    name="scheduled_maintenance", kind="alternative", seed=3,
    summary=("Maintenance falls due between two trips: Fleet raises an MRO work order, "
             "the vehicle is out of service until MRO completes it, then drives again."),
    steps=_ordered(
        step(0, "assign", ordinal=0, vehicle=0, driver=0),
        _drive(0, 0, 0, 1),
        step(5, "maintenance", vehicle=0, ordinal=0),
        step(6, "mro", vehicle=0, ordinal=0, events=("release", "start")),
        step(8, "mro", vehicle=0, ordinal=0, events=("complete",)),
        step(9, "reconcile"),
        step(10, "mro", vehicle=0, ordinal=0, events=("close",)),
        _drive(0, 1, 0, 10),
        step(14, "end_assignment", ordinal=0),
    ),
    vehicle_triggers=(
        ("assign", "depart", "arrive", "schedule_maintenance", "maintenance_completed",
         "depart", "arrive", "release"),
        (),
    ),
)

BREAKDOWN = FleetScenario(
    name="breakdown", kind="alternative", seed=203,
    summary=("A trip is interrupted and aborted: the vehicle breaks down. The reaction "
             "passes report the fault, triage it to the workshop and raise an MRO work "
             "order; MRO completes it and the vehicle returns to its open assignment."),
    steps=_ordered(
        step(0, "assign", ordinal=0, vehicle=0, driver=0),
        step(1, "trip", vehicle=0, trip=0, assignment=0),
        step(2, "advance", vehicle=0, trip=0, decision=0),
        step(3, "advance", vehicle=0, trip=0, decision=1),
        step(4, "reconcile"),
        step(5, "reconcile"),
        step(6, "reconcile"),
        step(7, "mro", vehicle=0, ordinal=0, events=("release", "start")),
        step(9, "mro", vehicle=0, ordinal=0, events=("complete",)),
        step(10, "reconcile"),
        step(10, "mro", vehicle=0, ordinal=0, events=("close",)),
        _drive(0, 1, 0, 11),
        step(15, "end_assignment", ordinal=0),
    ),
    vehicle_triggers=(
        ("assign", "depart", "arrive", "report_fault", "request_maintenance",
         "maintenance_completed", "depart", "arrive", "release"),
        (),
    ),
)

VEHICLE_TRANSFER = FleetScenario(
    name="vehicle_transfer", kind="alternative", seed=3,
    summary=("The driver's vehicle goes to the workshop: the assignment is transferred "
             "to the other vehicle, which takes the next trip; the first vehicle "
             "returns to service unassigned."),
    steps=_ordered(
        step(0, "assign", ordinal=0, vehicle=0, driver=0),
        _drive(0, 0, 0, 1),
        step(5, "maintenance", vehicle=0, ordinal=0),
        step(6, "transfer", ordinal=0, successor=1, vehicle=1),
        _drive(1, 0, 1, 7),
        step(8, "mro", vehicle=0, ordinal=0, events=("release", "start")),
        step(10, "mro", vehicle=0, ordinal=0, events=("complete",)),
        step(11, "reconcile"),
        step(11, "mro", vehicle=0, ordinal=0, events=("close",)),
        step(12, "end_assignment", ordinal=1),
    ),
    vehicle_triggers=(
        ("assign", "depart", "arrive", "schedule_maintenance", "maintenance_completed"),
        ("assign", "depart", "arrive", "release"),
    ),
)

LATE_TRANSACTIONS = FleetScenario(
    name="late_transactions", kind="alternative", seed=3,
    summary=("Third parties report after the fact: a fuel purchase is ingested after "
             "the assignment ended, a toll is posted a day late, the purchase is "
             "corrected later still, and a toll outside any trip has no trip."),
    steps=_ordered(
        step(0, "assign", ordinal=0, vehicle=0, driver=0),
        _drive(0, 0, 0, 1),
        step(5, "end_assignment", ordinal=0),
        step(6, "toll", vehicle=0, external_id="T-1", occurred=5, minute=30, posted=6,
             amount_minor=980),
        step(8, "fuel", vehicle=0, external_id="F-1", occurred=1, minute=30, recorded=3,
             volume_ml=45_500, amount_minor=27_254),
        step(24, "toll", vehicle=0, external_id="T-2", occurred=1, minute=45, posted=20,
             amount_minor=1_430),
        step(30, "fuel", vehicle=0, external_id="F-2", occurred=1, minute=30, recorded=30,
             volume_ml=45_000, amount_minor=26_955, kind="correction", supersedes="F-1"),
    ),
    vehicle_triggers=(("assign", "depart", "arrive", "release"), ()),
)

SCENARIOS: Mapping[str, FleetScenario] = {
    item.name: item for item in (REGULAR_OPERATION, SCHEDULED_MAINTENANCE, BREAKDOWN,
                                 VEHICLE_TRANSFER, LATE_TRANSACTIONS)
}
