"""Real hierarchical/parallel StateCharts for the probabilistic contract (#761).

The chart is a neutral test fixture, not a domain model. It has:

- a compound state ``active`` with an internal self transition (``poll``) and an
  eventless guarded transition (``running -> idle`` when overheated);
- a parallel state ``servicing`` with two regions that share the ``finish`` event;
- a guarded event (``repair_core``) that reads an event kwarg;
- an ancestor transition (``retire``) declared on both composite states;
- a done-state transition back to ``active`` once both regions are final.
"""

from __future__ import annotations

from statemachine import State, StateChart

from sose.probability import probabilistic_transitions

DONE_EVENTS = ("done_state_servicing", "done.state.servicing")


@probabilistic_transitions(
    {
        "start": 2.0,
        "pause": 1.0,
        "poll": 1.0,
        "fault": 1.0,
        "retire": 1.0,
        "finish": 1.0,
        "repair_core": 1.0,
        "repair_shell": 1.0,
    },
    excluded_events=DONE_EVENTS,
)
class DeviceChart(StateChart):
    class active(State.Compound):
        idle = State(initial=True)
        running = State()

        start = idle.to(running)
        pause = running.to(idle)
        poll = idle.to.itself(internal=True)
        # Eventless: taken automatically in the same macrostep when the guard holds.
        running.to(idle, cond="overheated")

    class servicing(State.Parallel):
        class core(State.Compound):
            core_open = State(initial=True)
            core_done = State(final=True)

            repair_core = core_open.to(core_done, cond="parts_ready")
            finish = core_open.to(core_done)

        class shell(State.Compound):
            shell_open = State(initial=True)
            shell_done = State(final=True)

            repair_shell = shell_open.to(shell_done)
            finish = shell_open.to(shell_done)

    retired = State(final=True)

    fault = active.to(servicing)
    retire = active.to(retired) | servicing.to(retired)
    done_state_servicing = servicing.to(active)

    def overheated(self) -> bool:
        return bool(self.model.attributes.get("overheated", False))

    def parts_ready(self, parts: bool = False, **_kwargs) -> bool:
        return parts


ACTIVE_IDLE = ("active", "idle")
ACTIVE_RUNNING = ("active", "running")
SERVICING_OPEN = ("core", "core_open", "servicing", "shell", "shell_open")
