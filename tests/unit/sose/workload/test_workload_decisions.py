"""#698: sampled StateChart transitions at declared decision points (ADR-0012 §4)."""
from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta

import pytest
from statemachine import State, StateChart

from sose.api import Engine, Entity, EntityType, Scheduler, SimulationClock, SimulationContext
from sose.core.randomness import CounterRandomSource
from sose.domain.registry import DomainRegistry
from sose.examples.itsm.statecharts import IncidentChart
from sose.examples.mro.statecharts import WorkOrderChart
from sose.examples.tutorial_job.workload import (
    ADMISSION,
    TutorialWorkloadJobChart,
    workload_support,
)
from sose.persistence.memory import MemoryPersistence
from sose.probability import probabilistic_transitions
from sose.probability.graph import NoProbabilisticTransition
from sose.workload import WorkloadSpec, WorkloadSupport
from sose.workload.decisions import (
    DecisionPoint,
    decide,
    dispatch_decision,
    require_declared_weights,
    validate_overrides,
)
from sose.workload.support import WorkloadRun

T0 = datetime(2027, 1, 1, tzinfo=UTC)


@probabilistic_transitions({"go": 1.0, "stop": 1.0, "wait": 1.0}, excluded_events={"back"})
class GateChart(StateChart):
    a = State(initial=True)
    b = State(final=True)
    c = State(final=True)
    d = State()

    go = a.to(b, cond="is_open")
    stop = a.to(c)
    wait = a.to(d)
    back = d.to(a)

    def is_open(self, open_gate: bool = True) -> bool:
        return open_gate


@probabilistic_transitions({"go": 1.0})
class HalfWeightedChart(StateChart):
    a = State(initial=True)
    b = State(final=True)
    c = State(final=True)
    go = a.to(b)
    stop = a.to(c)


GATE = DecisionPoint("gate", frozenset({"go", "stop"}))


def _spec(seed=5, **decisions):
    return WorkloadSpec.model_validate({
        "arrival": {"kind": "schedule", "at": ["PT0S"]}, "seed": seed, "decisions": decisions,
    })


def _engine(chart, *, tick=0, now=T0, random_seed=1):
    context = SimulationContext(clock=SimulationClock(now=now, step=timedelta(hours=1), tick=tick),
                                random=CounterRandomSource(root_seed=random_seed), scheduler=Scheduler())
    registry = DomainRegistry()
    registry.register(EntityType("case", chart))
    return Engine(context=context, registry=registry, persistence=MemoryPersistence(), owner_id="o")


def _case(engine, index, state):
    case = Entity(id=f"case-{index}", entity_type="case", state=state,
                  attributes={"workload_index": index}, created_at=T0, updated_at=T0)
    with engine.persistence.transaction() as uow:
        uow.save_entity(case)
    return case


def _choices(chart, point, spec, state, n=2000, **kwargs):
    engine = _engine(chart)
    return [decide(engine, _case(engine, i, state), point=point, spec=spec, domain="d", **kwargs).event
            for i in range(n)]


# -- declaring decision points -------------------------------------------------

@pytest.mark.parametrize("kwargs, message", [
    ({"name": "", "candidates": frozenset({"a", "b"})}, "name cannot be empty"),
    ({"name": "p", "candidates": frozenset({"a"})}, "at least two"),
    ({"name": "p", "candidates": frozenset({"a", "b"}), "bounds": {"c": (0, 1)}}, "non-candidate"),
    ({"name": "p", "candidates": frozenset({"a", "b"}), "bounds": {"a": (2, 1)}}, "invalid bounds"),
    ({"name": "p", "candidates": frozenset({"a", "b"}), "bounds": {"a": (0, math.inf)}}, "invalid bounds"),
])
def test_an_ill_formed_decision_point_is_refused(kwargs, message):
    with pytest.raises(ValueError, match=message):
        DecisionPoint(**kwargs)


def test_an_annotated_chart_supports_its_weighted_decision_events():
    require_declared_weights(
        WorkOrderChart, DecisionPoint("dispatch", frozenset({"wait_for_material", "wait_for_resource", "cancel"})),
    )


@pytest.mark.parametrize("chart, events, message", [
    (WorkOrderChart, {"start", "cancel"}, "excludes decision events"),
    (IncidentChart, {"escalate", "resolve"}, "excludes decision events"),
    (HalfWeightedChart, {"go", "stop"}, "declares no weight"),
])
def test_a_chart_without_declared_weights_for_a_point_is_refused(chart, events, message):
    with pytest.raises(ValueError, match=message):
        require_declared_weights(chart, DecisionPoint("p", frozenset(events)))


def test_workload_support_refuses_an_undeclared_decision_point_at_construction():
    with pytest.raises(ValueError, match="excludes decision events"):
        WorkloadSupport(case_entity_type=EntityType("incident", IncidentChart), arrival_command="triage",
                        create_case=print, reconcile_cases=print,
                        decision_points={"route": DecisionPoint("route", frozenset({"escalate", "resolve"}))})
    with pytest.raises(ValueError, match="is named"):
        WorkloadSupport(case_entity_type=EntityType("case", GateChart), arrival_command="back",
                        create_case=print, reconcile_cases=print, decision_points={"other": GATE})


@pytest.mark.parametrize("overrides, message", [
    ({"wait": 1.0}, "no candidate events"),
    ({"go": -1.0}, "outside"),
    ({"go": float("nan")}, "outside"),
    ({"go": float("inf")}, "outside"),
])
def test_overrides_must_name_candidates_and_respect_bounds(overrides, message):
    with pytest.raises(ValueError, match=message):
        validate_overrides(GATE, overrides)
    bounded = DecisionPoint("gate", frozenset({"go", "stop"}), bounds={"go": (0.5, 2.0)})
    validate_overrides(bounded, {"go": 2.0})
    with pytest.raises(ValueError, match="outside"):
        validate_overrides(bounded, {"go": 0.25})


def test_the_workload_validates_decision_overrides_against_the_domain():
    for decisions, message in (({"triage": {"start": 1.0}}, "no decision point"),
                               ({"admission": {"finish": 1.0}}, "no candidate events")):
        with pytest.raises(ValueError, match=message):
            workload_support.validate(_spec(**decisions), domain="tutorial_job")
    workload_support.validate(_spec(admission={"cancel": 0.0}), domain="tutorial_job")


# -- choosing ------------------------------------------------------------------

def test_choices_stay_within_enabled_candidates():
    assert set(_choices(GateChart, GATE, _spec(), "a", n=300)) == {"go", "stop"}
    # A guard that disables "go" leaves only "stop"; "wait" is never a candidate.
    assert set(_choices(GateChart, GATE, _spec(), "a", n=300, event_kwargs={"open_gate": False})) == {"stop"}


def test_no_enabled_candidate_with_positive_weight_is_an_explicit_error():
    engine = _engine(GateChart)
    with pytest.raises(NoProbabilisticTransition, match="decision 'gate'"):
        decide(engine, _case(engine, 0, "d"), point=GATE, spec=_spec(), domain="d")
    with pytest.raises(NoProbabilisticTransition, match="decision 'gate'"):
        decide(engine, _case(engine, 1, "a"), point=GATE, spec=_spec(gate={"go": 0.0, "stop": 0.0}),
               domain="d")


def test_observed_frequencies_converge_to_normalized_weights():
    # Declared 0.9/0.1: over 4000 cases the cancel share has sd ~0.0047; the
    # tolerance of 0.02 (~4 sd) is declared before looking at the sample.
    choices = _choices(TutorialWorkloadJobChart, ADMISSION, _spec(), "queued", n=4000)
    assert math.isclose(choices.count("cancel") / len(choices), 0.1, abs_tol=0.02)
    overridden = _choices(TutorialWorkloadJobChart, ADMISSION, _spec(admission={"cancel": 0.9}),
                          "queued", n=4000)
    # Overrides renormalize with the declared weight they leave alone: 0.9 / (0.9 + 0.9).
    assert math.isclose(overridden.count("cancel") / len(overridden), 0.5, abs_tol=0.03)


def test_biased_weights_are_detected_by_the_frequency_check():
    # Mutation check: swapping the declared weights must fail the tolerance above.
    biased = _choices(TutorialWorkloadJobChart, ADMISSION, _spec(admission={"cancel": 0.9, "start": 0.1}),
                      "queued", n=4000)
    assert not math.isclose(biased.count("cancel") / len(biased), 0.1, abs_tol=0.02)


@pytest.mark.parametrize("weights, forced", [({"cancel": 0.0}, "start"), ({"start": 0.0, "cancel": 1.0}, "cancel")])
def test_degenerate_weights_force_a_configured_path(weights, forced):
    assert set(_choices(TutorialWorkloadJobChart, ADMISSION, _spec(admission=weights), "queued", n=500)) == {forced}


def test_a_draw_depends_on_seed_case_point_and_visit_not_on_tick_or_domain_seed():
    spec = _spec()

    def choice(engine, index, **kwargs):
        decision = decide(engine, _case(engine, index, "a"), point=GATE, spec=spec, domain="d", **kwargs)
        return decision.event, decision.draw

    base = [choice(_engine(GateChart), i) for i in range(50)]
    later = _engine(GateChart, tick=17, now=T0 + timedelta(days=3), random_seed=99)
    assert [choice(later, i) for i in range(50)] == base
    assert [choice(_engine(GateChart), i, visit=1) for i in range(50)] != base
    reseeded = _spec(seed=6)
    engine = _engine(GateChart)
    assert [decide(engine, _case(engine, i, "a"), point=GATE, spec=reseeded, domain="d").draw
            for i in range(50)] != [draw for _, draw in base]
    with pytest.raises(ValueError, match="visit"):
        choice(_engine(GateChart), 0, visit=-1)


def test_a_dispatched_decision_is_an_ordinary_recorded_transition():
    engine = _engine(GateChart)
    case = _case(engine, 3, "a")
    decision = dispatch_decision(engine, case, point=GATE, spec=_spec(), domain="d")
    stored = engine.persistence.entity("case", case.id)
    assert stored.state == {"go": "b", "stop": "c"}[decision.event]
    (event,) = engine.persistence.events()
    assert event.name == "entity.state_transition" and event.payload["trigger"] == decision.event
    assert event.correlation_id == case.id and event.causation_id is not None


def test_a_run_refuses_an_unknown_decision_point():
    run = WorkloadRun(spec=_spec(), domain="tutorial_job", support=workload_support)
    with pytest.raises(KeyError, match="no decision point 'triage'"):
        run.decide(None, None, "triage")
