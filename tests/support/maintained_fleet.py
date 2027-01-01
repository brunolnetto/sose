"""The example rotation whose grounded aircraft MRO maintains (#1077).

Both legs fail their inspection, so the aircraft is grounded twice and MRO opens
two work orders; the second completes inside the cut.
"""

from __future__ import annotations

from sose.examples.maintained_fleet import MaintainedFleet

INTAKE = {"failure_repair_time": "PT7H30M"}  # off the hour, so a completion falls between ticks
TRIGGERS = 24


def initialize(store) -> MaintainedFleet:
    fleet = MaintainedFleet(store)
    fleet.initialize(aviation_config={"inspection_fail": True}, mro_config={"maintenance_intake": INTAKE})
    return fleet


def run(store, *, triggers: int = TRIGGERS, restart_with=None) -> MaintainedFleet:
    """Run both jobs to the cut; ``restart_with(store)`` reopens the store before every trigger."""
    fleet = initialize(store)
    for index in range(triggers):
        if restart_with is not None:
            store = restart_with(store)
            fleet = MaintainedFleet(store)
        fleet.run_trigger(f"t{index}")
    return fleet
