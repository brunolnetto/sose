"""Scenario engine and probabilistic transition benchmarks (#724).

Workloads and timed regions:

- ``draw_uniform`` over N logical identities, counter (``CounterRandomSource``)
  and legacy (``RandomSource``) RNG models. Timed: the N draws.
- ``ScenarioEngine.evaluate`` of one tick signal as the registered scenarios
  grow (conditions, activation probability, durations). A fresh engine per round
  is built in ``pedantic(setup=...)``; timed: the evaluation. The replay of an
  already decided signal is timed separately.
- The same evaluation as the active activations grow, disjoint from or equal to
  the registered scenarios (``already_active`` re-entry guard).
- Effect resolution (``attribute`` and ``transition_weight_multiplier``) as the
  active activations grow.
- ``ProbabilisticTransitionGraph.distribution`` plus ``sample_draw`` as the graph
  grows, with a constant, a contextual callable and a scenario-transformed policy.
- ``Engine.choose_transition`` over StateChart entities with guards, with and
  without active scenario weight effects (read only: nothing is dispatched).
- ``Engine.dispatch_probabilistic`` for N persisted entities, with an
  event-triggered scenario evaluated for every transition. Fresh engine per round.
- ``Engine.advance_tick`` with tick scenarios as the scenario decision history
  held by the runtime grows. Fresh engine per round.

Assertions are checked on every call the benchmark actually made (counted, not
assumed from ROUNDS), so they hold with ``--benchmark-only`` and with
``--benchmark-disable`` (where pedantic runs the target once).
"""
from __future__ import annotations

import math
import os
from collections import Counter
from datetime import UTC, datetime, timedelta

import pytest
from statemachine import State, StateChart

from sose.core.clock import SimulationClock
from sose.core.context import SimulationContext
from sose.core.engine import Engine
from sose.core.randomness import CounterRandomSource, RandomSource, draw_uniform
from sose.core.scheduler import Scheduler
from sose.domain.entity import Entity
from sose.domain.registry import DomainRegistry, EntityType
from sose.persistence.memory import MemoryPersistence
from sose.probability import (
    CallableWeight,
    ProbabilisticTransitionGraph,
    StateConfiguration,
    TransitionGraphBuilder,
    TransitionPolicy,
    probabilistic_transitions,
)
from sose.scenarios import (
    AttributeEffect,
    CompositeEffect,
    EventTrigger,
    Scenario,
    ScenarioActivation,
    ScenarioDecision,
    ScenarioEngine,
    ScenarioRuntimeState,
    ScenarioSignal,
    ScenarioSignalKind,
    TickTrigger,
    TransitionWeightEffect,
)

QUICK = os.getenv("SOSE_BENCHMARK_MODE", "full") == "quick"
MODE = "quick" if QUICK else "full"
ROUNDS = 1 if QUICK else 5
SEED = 724
ORIGIN = datetime(2026, 1, 1, tzinfo=UTC)
STEP = timedelta(minutes=1)
OWNER_ID = "benchmark-scenarios"
ENTITY_TYPE = "review"

DRAW_CASES = (100,) if QUICK else (100, 10_000)
SCENARIO_CASES = (10, 100) if QUICK else (10, 100, 1_000)
ACTIVE_CASES = (0, 100) if QUICK else (0, 100, 1_000)
GRAPH_CASES = (10, 100) if QUICK else (10, 100, 1_000)
ENTITY_CASES = (10,) if QUICK else (10, 100)
HISTORY_CASES = (0, 1_000) if QUICK else (0, 1_000, 10_000, 50_000)
REGISTERED_FOR_ACTIVE = 20
TICK_SCENARIOS = 10
SAMPLES = 32


def _info(benchmark, **values) -> None:
    benchmark.extra_info.update({"adapter": "memory", "mode": MODE, **values})


def _measure(benchmark, fn, *args):
    """Time a side-effect-free call: one round in quick mode, calibrated in full."""
    if QUICK:
        return benchmark.pedantic(fn, args=args, rounds=ROUNDS, iterations=1)
    return benchmark(fn, *args)


def _counted(fn):
    """Wrap ``fn`` so each actual call's result is kept for the assertions."""
    results = []

    def run(*args, **kwargs):
        result = fn(*args, **kwargs)
        results.append(result)
        return result

    return run, results


# --------------------------------------------------------------------------- RNG


@pytest.mark.parametrize("rng_mode", ("counter", "legacy"))
@pytest.mark.parametrize("draws", DRAW_CASES)
def test_rng_draw_batch(benchmark, rng_mode, draws):
    def source():
        return CounterRandomSource(SEED) if rng_mode == "counter" else RandomSource(SEED)

    identities = [(ENTITY_TYPE, f"entity-{index:06d}") for index in range(draws)]

    def draw_all(rng):
        return [
            draw_uniform(
                rng,
                stream="transition",
                entity_id=identity,
                mechanism="statechart-transition",
                draw_index=3,
                legacy_scope=("transition", 3, *identity),
            )
            for identity in identities
        ]

    reference = draw_all(source())
    run, results = _counted(draw_all)
    rng = source()
    _measure(benchmark, run, rng)

    assert results
    for values in results:
        assert values == reference
    assert all(0.0 <= value < 1.0 for value in reference)
    # Order independence: each draw is keyed by its identity, not by call order.
    later = source()
    assert [
        draw_uniform(
            later,
            stream="transition",
            entity_id=identity,
            mechanism="statechart-transition",
            draw_index=3,
            legacy_scope=("transition", 3, *identity),
        )
        for identity in reversed(identities)
    ] == reference[::-1]
    _info(
        benchmark,
        rng_mode=rng_mode,
        draws=draws,
        distinct_values=len(set(reference)),
        calls=len(results),
        timed_region="draw_uniform x draws",
    )


# ------------------------------------------------------------ scenario engine


def _tick_signal(tick: int) -> ScenarioSignal:
    return ScenarioSignal(
        kind=ScenarioSignalKind.TICK,
        now=ORIGIN + STEP * tick,
        tick=tick,
    )


def _condition(evaluation) -> bool:
    return evaluation.scenario.priority % 4 != 0


def _tick_scenarios(count: int, *, prefix: str = "shock") -> list[Scenario]:
    return [
        Scenario(
            name=f"{prefix}-{index:05d}",
            trigger=TickTrigger(every=1),
            effects=(
                CompositeEffect(
                    (
                        AttributeEffect("risk", index),
                        TransitionWeightEffect(
                            "escalate", 1.5, entity_type=ENTITY_TYPE
                        ),
                    )
                ),
            ),
            condition=_condition,
            activation_probability=0.5,
            duration=timedelta(minutes=30),
            priority=index,
        )
        for index in range(count)
    ]


def _scenario_engine(tick: int = 1) -> ScenarioEngine:
    return ScenarioEngine(
        random_source=CounterRandomSource(SEED),
        now=lambda: ORIGIN + STEP * tick,
        tick=lambda: tick,
        context=lambda: None,
    )


def _assert_scenario_decisions(decisions, scenarios) -> Counter:
    assert len(decisions) == len(scenarios)
    by_name = {scenario.name: scenario for scenario in scenarios}
    reasons = Counter(decision.reason for decision in decisions)
    for decision in decisions:
        scenario = by_name[decision.scenario_name]
        if scenario.priority % 4 == 0:
            assert decision.reason == "condition_false"
            assert decision.draw is None and not decision.activated
        elif decision.activated:
            assert decision.reason == "activated"
            assert decision.draw < scenario.activation_probability
            assert decision.activation_id is not None
        else:
            assert decision.reason == "probability_miss"
            assert decision.draw >= scenario.activation_probability
    return reasons


@pytest.mark.parametrize("scenarios", SCENARIO_CASES)
def test_scenario_tick_evaluation_scaling(benchmark, scenarios):
    definitions = _tick_scenarios(scenarios)
    reference_engine = _scenario_engine()
    reference_engine.register_many(definitions)
    reference = reference_engine.evaluate(_tick_signal(1))

    def setup():
        engine = _scenario_engine()
        engine.register_many(definitions)
        return (engine,), {}

    def evaluate(engine):
        return engine, engine.evaluate(_tick_signal(1))

    run, results = _counted(evaluate)
    benchmark.pedantic(run, setup=setup, rounds=ROUNDS, iterations=1)

    assert results
    for engine, decisions in results:
        assert decisions == reference  # deterministic for the fixed seed
        reasons = _assert_scenario_decisions(decisions, definitions)
        assert len(engine.active_activations) == reasons["activated"]
    _info(
        benchmark,
        scenarios=scenarios,
        activated=reasons["activated"],
        condition_false=reasons["condition_false"],
        probability_miss=reasons["probability_miss"],
        calls=len(results),
        timed_region="ScenarioEngine.evaluate(tick signal)",
    )


@pytest.mark.parametrize("scenarios", SCENARIO_CASES)
def test_scenario_replay_of_decided_signal(benchmark, scenarios):
    definitions = _tick_scenarios(scenarios)
    engine = _scenario_engine()
    engine.register_many(definitions)
    first = engine.evaluate(_tick_signal(1))
    activations = engine.active_activations

    run, results = _counted(lambda: engine.evaluate(_tick_signal(1)))
    _measure(benchmark, run)

    assert results
    for decisions in results:
        assert decisions == first  # memoized: no new draw, no new activation
    assert engine.active_activations == activations
    assert len(engine.decisions) == scenarios
    _info(
        benchmark,
        scenarios=scenarios,
        activations=len(activations),
        calls=len(results),
        timed_region="ScenarioEngine.evaluate(already decided tick signal)",
    )


def _background_activations(count: int, names: list[str]) -> tuple[ScenarioActivation, ...]:
    return tuple(
        ScenarioActivation(
            activation_id=f"background-activation-{index:06d}",
            scenario_name=names[index % len(names)],
            activated_at=ORIGIN,
            expires_at=None,
            priority=1_000 + index,
            effects=(AttributeEffect("background", index),),
            trigger_key=("tick", 0),
        )
        for index in range(count)
    )


# "same" needs at least one activation: with none, nothing blocks a scenario.
ACTIVE_OVERLAP_CASES = tuple(
    (active, overlap)
    for active in ACTIVE_CASES
    for overlap in ("disjoint", "same")
    if active or overlap == "disjoint"
)


@pytest.mark.parametrize("active,overlap", ACTIVE_OVERLAP_CASES)
def test_scenario_evaluation_with_active_activations(benchmark, active, overlap):
    definitions = _tick_scenarios(REGISTERED_FOR_ACTIVE)
    names = (
        [scenario.name for scenario in definitions]
        if overlap == "same"
        else [f"background-{index:03d}" for index in range(7)]
    )
    background = ScenarioRuntimeState(activations=_background_activations(active, names))

    def setup():
        engine = _scenario_engine()
        engine.register_many(definitions)
        engine.restore_state(background)
        return (engine,), {}

    def evaluate(engine):
        return engine, engine.evaluate(_tick_signal(1))

    run, results = _counted(evaluate)
    benchmark.pedantic(run, setup=setup, rounds=ROUNDS, iterations=1)

    assert results
    for engine, decisions in results:
        if overlap == "same":
            assert len(decisions) == len(definitions)
            assert {decision.reason for decision in decisions} == {"already_active"}
            assert all(decision.draw is None for decision in decisions)
            activated = 0
        else:
            activated = _assert_scenario_decisions(decisions, definitions)["activated"]
        assert len(engine.active_activations) == active + activated
    _info(
        benchmark,
        registered_scenarios=len(definitions),
        active_activations=active,
        overlap=overlap,
        activated=activated,
        calls=len(results),
        timed_region="ScenarioEngine.evaluate(tick signal) with active activations",
    )


def _effect_engine(active: int) -> ScenarioEngine:
    engine = _scenario_engine(tick=10)
    activations = []
    for index in range(active):
        effects = [AttributeEffect("risk", f"value-{index:06d}")]
        if index % 10 == 0:
            effects.append(TransitionWeightEffect("approve", 1.01, entity_type=ENTITY_TYPE))
        if index % 10 == 1:
            # Another entity type: must be ignored for ENTITY_TYPE.
            effects.append(TransitionWeightEffect("approve", 0.0, entity_type="other"))
        activations.append(
            ScenarioActivation(
                activation_id=f"activation-{index:06d}",
                scenario_name=f"shock-{index:06d}",
                activated_at=ORIGIN + STEP * (index % 5),
                expires_at=None,
                priority=index % 3,
                effects=(CompositeEffect(tuple(effects)),),
                trigger_key=("tick", index),
            )
        )
    engine.restore_state(ScenarioRuntimeState(activations=tuple(activations)))
    return engine


def _expected_attribute(active: int):
    candidates = [
        (index % 3, -(index % 5), f"activation-{index:06d}", f"value-{index:06d}")
        for index in range(active)
    ]
    return min(candidates)[3] if candidates else "default"


@pytest.mark.parametrize("lookup", ("attribute", "transition_multiplier"))
@pytest.mark.parametrize("active", ACTIVE_CASES)
def test_scenario_effect_resolution(benchmark, active, lookup):
    engine = _effect_engine(active)
    if lookup == "attribute":
        target = lambda: engine.attribute("risk", "default")  # noqa: E731
        expected = _expected_attribute(active)
    else:
        target = lambda: engine.transition_weight_multiplier(ENTITY_TYPE, "approve")  # noqa: E731
        expected = 1.01 ** len(range(0, active, 10))

    run, results = _counted(target)
    _measure(benchmark, run)

    assert results
    for value in results:
        if lookup == "attribute":
            assert value == expected  # lowest priority, latest activation, smallest id
        else:
            assert math.isclose(value, expected)
    _info(
        benchmark,
        lookup=lookup,
        active_activations=active,
        weight_effects=len(range(0, active, 10)),
        calls=len(results),
        timed_region=f"ScenarioEngine.{lookup}",
    )


# ---------------------------------------------------- probabilistic transitions

GRAPH_EVENTS = ("advance", "skip", "back", "fail")
GRAPH_WEIGHTS = {"advance": 3.0, "skip": 1.0, "back": 1.0, "fail": 5.0}


def _ring_graph(states: int) -> ProbabilisticTransitionGraph:
    builder = TransitionGraphBuilder(f"ring-{states}")
    for index in range(states):
        source = f"s{index:05d}"
        builder.edge(source, "advance", f"s{(index + 1) % states:05d}")
        builder.edge(source, "advance", f"audit{index:05d}")  # fork: one event, two edges
        builder.edge(source, "skip", f"s{(index + 2) % states:05d}")
        builder.edge(source, "back", f"s{(index - 1) % states:05d}")
        builder.edge(source, "fail", "failed")
        builder.edge(source, None, f"s{index:05d}")  # eventless: never sampled
    return builder.build()


def _contextual_weight(evaluation) -> float:
    return GRAPH_WEIGHTS[evaluation.event] * evaluation.entity.attributes["appetite"]


def _graph_policy(kind: str):
    if kind == "contextual":
        return TransitionPolicy({event: CallableWeight(_contextual_weight) for event in GRAPH_EVENTS})
    return TransitionPolicy(GRAPH_WEIGHTS, strict=True)


def _graph_transform(kind: str):
    if kind != "scenario":
        return None
    engine = _scenario_engine()
    engine.register(
        Scenario(
            name="freeze-back",
            trigger=TickTrigger(),
            effects=(
                TransitionWeightEffect("back", 0.0, entity_type=ENTITY_TYPE),
                TransitionWeightEffect("skip", 2.0, entity_type=ENTITY_TYPE),
            ),
        )
    )
    engine.evaluate(_tick_signal(1))
    return engine.transform_transition_weight


EXPECTED_WEIGHTS = {
    "constant": {"advance": 3.0, "back": 1.0, "skip": 1.0},
    "contextual": {"advance": 6.0, "back": 2.0, "skip": 2.0},
    "scenario": {"advance": 3.0, "skip": 2.0},
}


@pytest.mark.parametrize("policy_kind", ("constant", "contextual", "scenario"))
@pytest.mark.parametrize("states", GRAPH_CASES)
def test_transition_distribution_and_sample(benchmark, states, policy_kind):
    graph = _ring_graph(states)
    middle = f"s{states // 2:05d}"
    configuration = StateConfiguration.from_values(middle)
    enabled = ("advance", "skip", "back")  # the "fail" guard is false
    policy = _graph_policy(policy_kind)
    transform = _graph_transform(policy_kind)
    entity = Entity(id="e-1", entity_type=ENTITY_TYPE, state=middle, attributes={"appetite": 2.0})
    rng = CounterRandomSource(SEED)
    draws = [
        rng.uniform(stream="bench", entity_id=index, mechanism="sample")
        for index in range(SAMPLES)
    ]
    legal_targets = {
        (edge.event, edge.targets) for edge in graph.outgoing(configuration)
    }

    def decide():
        distribution = graph.distribution(
            configuration=configuration,
            policy=policy,
            entity=entity,
            context=None,
            enabled_events=enabled,
            weight_transform=transform,
        )
        return distribution, [
            graph.sample_draw(distribution, draw=draw, configuration=configuration)
            for draw in draws
        ]

    reference_distribution, reference = decide()
    run, results = _counted(decide)
    _measure(benchmark, run)

    assert results
    expected = EXPECTED_WEIGHTS[policy_kind]
    total = sum(expected.values())
    for distribution, decisions in results:
        assert distribution == reference_distribution
        assert {option.event: option.weight for option in distribution} == expected
        assert math.isclose(sum(option.probability for option in distribution), 1.0)
        for option in distribution:
            assert math.isclose(option.probability, expected[option.event] / total)
        assert decisions == reference  # same draws, same decisions
        for decision in decisions:
            assert decision.event in expected  # never "fail" (guard) nor eventless
            for edge in decision.edges:
                assert edge.source == middle
                assert (edge.event, edge.targets) in legal_targets
    chosen = Counter(decision.event for decision in reference)
    _info(
        benchmark,
        states=states,
        edges=len(graph.edges),
        outgoing_edges=len(legal_targets),
        enabled_events=len(enabled),
        options=len(reference_distribution),
        policy=policy_kind,
        samples=SAMPLES,
        chosen=dict(sorted(chosen.items())),
        calls=len(results),
        timed_region="graph.distribution + sample_draw x samples",
    )


# ------------------------------------------------- StateChart + Engine integration


@probabilistic_transitions(
    {"approve": 3.0, "reject": 1.0, "escalate": 1.0},
    excluded_events=("reopen",),
)
class ReviewChart(StateChart):
    pending = State(initial=True)
    approved = State()
    rejected = State()
    escalated = State()

    approve = pending.to(approved, cond="has_budget")
    reject = pending.to(rejected)
    escalate = pending.to(escalated, cond="is_large")
    reopen = approved.to(pending) | rejected.to(pending) | escalated.to(pending)

    def has_budget(self, budget: int = 0, **kwargs) -> bool:
        return budget > 0

    def is_large(self, amount: int = 0, **kwargs) -> bool:
        return amount >= 1_000


LEGAL_TARGETS = {"approve": "approved", "reject": "rejected", "escalate": "escalated"}


def _guard_kwargs(index: int) -> dict:
    return {"budget": index % 2, "amount": 2_000 if index % 3 == 0 else 10}


def _enabled_for(kwargs: dict) -> set[str]:
    enabled = {"reject"}
    if kwargs["budget"] > 0:
        enabled.add("approve")
    if kwargs["amount"] >= 1_000:
        enabled.add("escalate")
    return enabled


def _engine(scenarios=()) -> tuple[MemoryPersistence, Engine]:
    persistence = MemoryPersistence()
    context = SimulationContext(
        clock=SimulationClock(now=ORIGIN, step=STEP),
        random=CounterRandomSource(SEED),
        scheduler=Scheduler(),
    )
    registry = DomainRegistry()
    registry.register(EntityType(ENTITY_TYPE, ReviewChart))
    engine = Engine(
        context=context,
        registry=registry,
        persistence=persistence,
        scenarios=scenarios,
        owner_id=OWNER_ID,
    )
    return persistence, engine


def _review_entities(count: int) -> list[Entity]:
    return [
        Entity(id=f"review-{index:06d}", entity_type=ENTITY_TYPE, state="pending")
        for index in range(count)
    ]


SHOCK = Scenario(
    name="approval-freeze",
    trigger=TickTrigger(),
    effects=(
        CompositeEffect(
            (
                TransitionWeightEffect("approve", 0.0, entity_type=ENTITY_TYPE),
                TransitionWeightEffect("escalate", 4.0, entity_type=ENTITY_TYPE),
            )
        ),
    ),
)


@pytest.mark.parametrize("shock", ("none", "approval_freeze"))
@pytest.mark.parametrize("entities", ENTITY_CASES)
def test_statechart_choose_transition_with_guards(benchmark, entities, shock):
    _persistence, engine = _engine(() if shock == "none" else (SHOCK,))
    if shock != "none":
        engine.context.scenarios.on_tick()
        assert len(engine.context.scenarios.active_activations) == 1
    population = _review_entities(entities)
    kwargs = [_guard_kwargs(index) for index in range(entities)]

    def choose_all():
        return [
            engine.choose_transition(entity, event_kwargs=kwargs[index])
            for index, entity in enumerate(population)
        ]

    reference = choose_all()
    run, results = _counted(choose_all)
    _measure(benchmark, run)

    assert results
    for decisions in results:
        assert decisions == reference  # same tick and seed: same draws
        for index, decision in enumerate(decisions):
            enabled = _enabled_for(kwargs[index])
            if shock != "none":
                enabled.discard("approve")
            assert decision.event in enabled  # guards applied before sampling
            assert decision.edges[0].targets == (LEGAL_TARGETS[decision.event],)
    assert all(entity.state == "pending" for entity in population)  # read only
    chosen = Counter(decision.event for decision in reference)
    _info(
        benchmark,
        entities=entities,
        shock=shock,
        active_activations=len(engine.context.scenarios.active_activations),
        chosen=dict(sorted(chosen.items())),
        calls=len(results),
        timed_region="Engine.choose_transition x entities",
    )


EVENT_SCENARIO = Scenario(
    name="transition-audit",
    trigger=EventTrigger(event="entity.state_transition", entity_type=ENTITY_TYPE),
    effects=(AttributeEffect("audit", True),),
    activation_probability=0.5,
    allow_reentry=True,
)


@pytest.mark.parametrize("entities", ENTITY_CASES)
def test_dispatch_probabilistic_batch(benchmark, entities):
    kwargs = [_guard_kwargs(index) for index in range(entities)]

    def setup():
        persistence, engine = _engine((EVENT_SCENARIO,))
        with persistence.transaction(owner_id=OWNER_ID) as uow:
            for entity in _review_entities(entities):
                uow.save_entity(entity)
        with persistence.read_snapshot() as snapshot:
            loaded = [
                snapshot.entity(ENTITY_TYPE, f"review-{index:06d}")
                for index in range(entities)
            ]
        return (persistence, engine, loaded), {}

    def dispatch_all(persistence, engine, loaded):
        decisions = [
            engine.dispatch_probabilistic(entity, event_kwargs=kwargs[index])
            for index, entity in enumerate(loaded)
        ]
        return persistence, engine, decisions

    run, results = _counted(dispatch_all)
    benchmark.pedantic(run, setup=setup, rounds=ROUNDS, iterations=1)

    assert results
    reference = [decision.event for decision in results[0][2]]
    for persistence, engine, decisions in results:
        assert [decision.event for decision in decisions] == reference
        with persistence.read_snapshot() as snapshot:
            for index, decision in enumerate(decisions):
                assert decision.event in _enabled_for(kwargs[index])
                stored = snapshot.entity(ENTITY_TYPE, f"review-{index:06d}")
                assert stored.state == LEGAL_TARGETS[decision.event]
            state = snapshot.scenario_state(owner_id=OWNER_ID)
        # One event-triggered scenario attempt per committed transition.
        assert len(state.decisions) == entities
        assert {decision.scenario_name for decision in state.decisions} == {"transition-audit"}
        activated = sum(decision.activated for decision in state.decisions)
        assert len(state.activations) == activated
    _info(
        benchmark,
        entities=entities,
        transitions=entities,
        scenario_decisions=entities,
        scenario_activations=activated,
        chosen=dict(sorted(Counter(reference).items())),
        calls=len(results),
        timed_region="Engine.dispatch_probabilistic x entities (one transaction each)",
    )


def _history(decisions: int) -> ScenarioRuntimeState:
    return ScenarioRuntimeState(
        decisions=tuple(
            ScenarioDecision(
                attempt_id=f"old-attempt-{index:07d}",
                scenario_name=f"old-{index % 50:02d}",
                activated=False,
                probability=0.5,
                draw=0.75,
                reason="probability_miss",
            )
            for index in range(decisions)
        )
    )


@pytest.mark.parametrize("history", HISTORY_CASES)
def test_advance_tick_with_scenario_history(benchmark, history):
    definitions = _tick_scenarios(TICK_SCENARIOS, prefix="tick")
    prior = _history(history)

    def build():
        persistence, engine = _engine(definitions)
        engine.context.scenarios.restore_state(prior)
        return persistence, engine

    def fresh_decisions(engine):
        return tuple(
            decision
            for decision in engine.context.scenarios.decisions
            if not decision.attempt_id.startswith("old-attempt-")
        )

    _reference_persistence, reference_engine = build()
    reference_engine.context.scenarios.restore_state(None)
    reference_engine.advance_tick()
    reference = fresh_decisions(reference_engine)

    def setup():
        return build(), {}

    def tick(persistence, engine):
        engine.advance_tick()
        return persistence, engine

    run, results = _counted(tick)
    benchmark.pedantic(run, setup=setup, rounds=ROUNDS, iterations=1)

    assert results
    for persistence, engine in results:
        assert engine.context.clock.tick == 1
        # The tick's decisions do not depend on the history held beside them.
        assert fresh_decisions(engine) == reference
        reasons = _assert_scenario_decisions(reference, definitions)
        with persistence.read_snapshot() as snapshot:
            state = snapshot.scenario_state(owner_id=OWNER_ID)
        assert len(state.decisions) == history + TICK_SCENARIOS
        assert len(state.activations) == reasons["activated"]
    _info(
        benchmark,
        history_decisions=history,
        tick_scenarios=TICK_SCENARIOS,
        activated=reasons["activated"],
        persisted_decisions=history + TICK_SCENARIOS,
        calls=len(results),
        timed_region="Engine.advance_tick (scenario evaluation + state persistence)",
    )
