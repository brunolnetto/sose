"""Topology and configuration of a REAL hierarchical/parallel StateChart (#761).

Every chart here is a python-statemachine ``StateChart`` instance; no fake
states and no hand-built ``StateConfiguration``.
"""

from __future__ import annotations

import pytest
from statemachine.orderedset import OrderedSet

from sose.domain.entity import Entity
from sose.probability import StateConfiguration, TransitionPolicy
from sose.probability.runtime import _configuration_values, _enabled_events
from sose.statecharts.topology import graph_from_statechart, policy_from_statechart
from tests.support.hierarchical_charts import (
    ACTIVE_IDLE,
    DONE_EVENTS,
    SERVICING_OPEN,
    DeviceChart,
)


def _chart(state=None, **attributes) -> DeviceChart:
    entity = Entity(id="device-1", entity_type="device", state=state, attributes=attributes)
    return DeviceChart(model=entity)


def _configuration(chart) -> StateConfiguration:
    return StateConfiguration.from_values(_configuration_values(chart))


def _distribution(chart, policy=None, **guard_kwargs):
    return graph_from_statechart(chart).distribution(
        configuration=_configuration(chart),
        policy=policy or policy_from_statechart(chart),
        entity=chart.model,
        context=None,
        enabled_events=_enabled_events(chart, guard_kwargs),
    )


def _probabilities(distribution) -> dict[str, float]:
    return {option.event: option.probability for option in distribution}


def test_recursive_topology_covers_nested_regions_and_all_transition_kinds():
    graph = graph_from_statechart(_chart())

    edges = {
        (e.source, e.event, e.targets, e.metadata["internal"], e.metadata["initial"])
        for e in graph.edges
    }

    assert edges == {
        # compound parent: exit transitions and its initial (entry) transition
        ("active", "fault", ("servicing",), False, False),
        ("active", "retire", ("retired",), False, False),
        ("active", None, ("idle",), False, True),
        # leaves of the compound: plain, internal self and eventless transitions
        ("idle", "start", ("running",), False, False),
        ("idle", "poll", ("idle",), True, False),
        ("running", "pause", ("idle",), False, False),
        ("running", None, ("idle",), False, False),
        # parallel parent: exit, done-state (two event aliases), region entries
        ("servicing", "retire", ("retired",), False, False),
        ("servicing", "done_state_servicing", ("active",), False, False),
        ("servicing", "done.state.servicing", ("active",), False, False),
        ("servicing", None, ("core",), False, True),
        ("servicing", None, ("shell",), False, True),
        # regions: initial entries plus their own events, `finish` in both
        ("core", None, ("core_open",), False, True),
        ("core_open", "repair_core", ("core_done",), False, False),
        ("core_open", "finish", ("core_done",), False, False),
        ("shell", None, ("shell_open",), False, True),
        ("shell_open", "repair_shell", ("shell_done",), False, False),
        ("shell_open", "finish", ("shell_done",), False, False),
    }


def test_topology_edge_ids_are_deterministic_across_chart_instances():
    first = graph_from_statechart(_chart())
    second = graph_from_statechart(_chart(state={"retired"}))

    assert [e.edge_id for e in first.edges] == [e.edge_id for e in second.edges]
    assert len({e.edge_id for e in first.edges}) == len(first.edges)


def test_active_configuration_holds_ancestors_and_leaves():
    chart = _chart()

    assert _configuration(chart).states == ACTIVE_IDLE
    assert set(chart.model.state) == set(ACTIVE_IDLE)

    chart.send("fault")

    # One active leaf per parallel region plus every ancestor.
    assert _configuration(chart).states == SERVICING_OPEN
    assert set(chart.model.state) == set(SERVICING_OPEN)


def test_configuration_is_independent_of_the_stored_value_order():
    # A plain set (what the codec can store) and a reversed OrderedSet.
    forward = _chart(state={"servicing", "core", "core_open", "shell", "shell_open"})
    reverse = _chart(state=OrderedSet(["shell_open", "shell", "core_open", "core", "servicing"]))

    assert _configuration(forward) == _configuration(reverse)
    assert _configuration(forward).states == SERVICING_OPEN


def test_ancestor_edges_are_available_from_a_leaf_configuration():
    chart = _chart()
    graph = graph_from_statechart(chart)

    grouped = graph.event_edges(_configuration(chart))

    # `fault` and `retire` are declared on the compound parent, `start`/`poll`
    # on the active leaf; eventless and initial edges are never grouped.
    assert set(grouped) == {"fault", "retire", "start", "poll"}
    assert [e.source for e in grouped["retire"]] == ["active"]


def test_event_shared_by_parallel_regions_is_one_option_with_one_edge_per_region():
    chart = _chart()
    chart.send("fault")

    distribution = _distribution(chart)
    finish = [option for option in distribution if option.event == "finish"]

    assert len(finish) == 1
    assert sorted((e.source, e.targets) for e in finish[0].edges) == [
        ("core_open", ("core_done",)),
        ("shell_open", ("shell_done",)),
    ]
    # Its weight is counted once, not once per region.
    assert finish[0].weight == 1.0


def test_shared_event_applies_in_every_region_then_done_state_runs_automatically():
    chart = _chart()
    chart.send("fault")

    chart.send("finish")

    # Both regions reached their final state in one macrostep, so the
    # done.state.servicing transition ran automatically back to `active`.
    assert _configuration(chart).states == ACTIVE_IDLE


def test_real_guards_filter_enabled_events_before_normalization():
    chart = _chart()
    chart.send("fault")

    without_parts = _probabilities(_distribution(chart))
    with_parts = _probabilities(_distribution(chart, parts=True))

    assert without_parts == pytest.approx(
        {"finish": 1 / 3, "repair_shell": 1 / 3, "retire": 1 / 3}
    )
    assert with_parts == pytest.approx(
        {"finish": 0.25, "repair_core": 0.25, "repair_shell": 0.25, "retire": 0.25}
    )


def test_weights_are_renormalized_over_enabled_events_only():
    chart = _chart()

    # start=2, poll=1, fault=1, retire=1 -> total 5.
    assert _probabilities(_distribution(chart)) == pytest.approx(
        {"start": 0.4, "poll": 0.2, "fault": 0.2, "retire": 0.2}
    )


def test_eventless_edges_are_in_the_topology_but_never_sampled():
    chart = _chart(overheated=False)
    chart.send("start")
    graph = graph_from_statechart(chart)

    eventless = [e for e in graph.outgoing(_configuration(chart)) if e.event is None]
    options = graph.distribution(
        configuration=_configuration(chart),
        policy=TransitionPolicy(),
        entity=chart.model,
        context=None,
        enabled_events=None,  # even with topology as the only filter
    )

    assert [(e.source, e.targets) for e in eventless] == [
        ("active", ("idle",)),
        ("running", ("idle",)),
    ]
    assert None not in {option.event for option in options}


def test_eventless_transition_runs_automatically_inside_the_same_macrostep():
    chart = _chart(overheated=True)

    chart.send("start")

    # `running` was entered and left again without a second event.
    assert _configuration(chart).states == ACTIVE_IDLE


def test_done_state_event_is_enabled_before_regions_finish():
    chart = _chart()
    chart.send("fault")

    enabled = _enabled_events(chart, {})
    assert set(DONE_EVENTS) <= enabled

    # Sending it from outside leaves `servicing` with both regions still open.
    chart.send("done.state.servicing")
    assert _configuration(chart).states == ACTIVE_IDLE


def test_chart_policy_excludes_done_state_aliases_from_sampling():
    chart = _chart()
    chart.send("fault")

    assert set(DONE_EVENTS).isdisjoint(_probabilities(_distribution(chart)))


@pytest.mark.xfail(
    strict=True,
    reason=(
        "#761 gap: a done_state_* transition is extracted as two events "
        "(done_state_X and done.state.X) and neither is excluded by default, "
        "so an unmarked chart samples an automatic transition, twice"
    ),
)
def test_done_state_transition_is_not_a_sampled_option_by_default():
    chart = _chart()
    chart.send("fault")

    options = _probabilities(_distribution(chart, policy=TransitionPolicy()))

    assert set(DONE_EVENTS).isdisjoint(options)


def test_a_compound_state_stored_as_one_string_is_an_incomplete_configuration():
    # Only `state=None` (initial activation) or a full configuration is valid.
    chart = _chart(state="active")

    assert _configuration(chart).states == ("active",)
    assert _enabled_events(chart, {}) == {"fault", "retire"}
