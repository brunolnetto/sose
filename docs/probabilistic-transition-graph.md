# Probabilistic Transition Graph

SOSE v0.3 separates five concerns:

```text
StateChart
    = legal behavioral topology

Probabilistic Transition Graph
    = stochastic semantics over that topology

Scenario Engine
    = external conditions and interventions

Scheduler
    = temporal semantics

SOSE runtime
    = deterministic execution of all of the above
```

The probabilistic layer does **not** replace the StateChart. It projects the
StateChart's legal transition graph into a stochastic decision surface.

## Why weights, not stored probabilities

Suppose `released` has three legal events:

```text
start               weight 0.75
wait_for_material   weight 0.20
cancel              weight 0.05
```

If a StateChart guard disables `start`, SOSE does not keep stale probabilities.
It first asks the StateChart which events are enabled, then normalizes the
remaining weights:

```text
wait_for_material   0.20 / 0.25 = 0.80
cancel              0.05 / 0.25 = 0.20
```

Therefore the execution order is:

```text
active state configuration
        ↓
StateChart guards / enabled events
        ↓
legal enabled event set
        ↓
contextual transition weights
        ↓
normalization
        ↓
scoped deterministic RNG
        ↓
selected event
        ↓
StateChart.send(event)
```

## Attaching stochastic semantics to a StateChart

SOSE adds metadata around `python-statemachine`; it does not fork the library.

```python
from statemachine import State, StateChart
from sose.probability import probabilistic_transitions


@probabilistic_transitions({
    "start": 0.75,
    "wait_for_material": 0.20,
    "cancel": 0.05,
})
class WorkOrderChart(StateChart):
    released = State(initial=True)
    in_progress = State(final=True)
    waiting_material = State()
    cancelled = State(final=True)

    start = released.to(in_progress)
    wait_for_material = released.to(waiting_material)
    cancel = released.to(cancelled)
```

The class remains a normal `StateChart`. The decorator stores a SOSE
`TransitionPolicy` alongside it.

## StateChart topology extraction

`graph_from_statechart(chart)` traverses the StateChart states and their public
transition collections. Each legal transition becomes a `TransitionEdge` with:

- source state id;
- target state ids;
- triggering event;
- `internal` metadata;
- `initial` metadata.

Eventless transitions are included in the graph for analysis but are not sampled.
SCXML automatic microsteps remain owned by the StateChart runtime.

## Contextual weights

Weights can be functions of the entity and full simulation context:

```python
policy = probabilistic({
    "start": lambda ev: 8.0 if ev.entity.attributes["material_ready"] else 0.1,
    "wait": lambda ev: 0.1 if ev.entity.attributes["material_ready"] else 8.0,
    "cancel": 0.1,
})
```

The topology remains unchanged; only the stochastic semantics vary.

This supports future policies based on:

- inventory position;
- calendars and shifts;
- resource capacity;
- supplier reliability;
- SLA pressure;
- entity attributes;
- related-entity state;
- scenario interventions.

## Deterministic sampling

The runtime derives its PRNG from a scope containing at least:

```text
root seed
simulation tick
entity type
entity id
active state configuration
optional decision scope
```

The same simulation state and scope therefore yield the same stochastic decision,
which is essential for replay, debugging and idempotent retries.

## Hierarchical and parallel statecharts

`StateConfiguration` is represented as a set-like ordered tuple of active state ids,
not a single state string. This is deliberate: compound and parallel StateCharts can
have multiple active states at once.

The static graph stores legal edges by source state. A parent-state edge is therefore
available whenever that parent is part of the active hierarchical configuration.

For v0.3, selection is intentionally performed at **event** granularity. This avoids
double-counting one event when a parallel StateChart has multiple matching transition
edges. The StateChart itself remains responsible for resolving the exact SCXML
microsteps caused by the selected event.

## Supported StateChart shapes

This section is backed by executable tests (#761) that use a real compound and
parallel `StateChart` from the installed `python-statemachine`:

- `tests/unit/sose/statecharts/test_real_statechart_topology.py`
- `tests/integration/sose/probability/test_probabilistic_dispatch_contract.py`

The test chart is `tests/support/hierarchical_charts.py`.

### Supported

- **Compound states.** The active configuration holds every active ancestor and
  the active leaf, for example `("active", "idle")`. The runtime reads it from
  `chart.configuration_values`. Edges declared on a parent are available while
  any of its descendants is active.
- **Parallel states.** The configuration holds the parallel state, each region and
  one active leaf per region. `StateConfiguration` sorts the ids, so the stored
  order does not change the decision or the draw.
- **Recursive topology.** `graph_from_statechart()` walks nested states. It
  extracts exit transitions, entry (`initial`) transitions, internal self
  transitions, eventless transitions and region transitions.
- **Guards before weights.** `chart.enabled_events(**event_kwargs)` filters the
  events first. Only then are the weights normalized. The same `event_kwargs`
  are passed to the executed event.
- **Shared events.** An event declared in several parallel regions is one option
  with one weight. Its option lists one edge per region. One `send()` moves every
  region.
- **Eventless transitions.** They are part of the topology but are never sampled.
  The chart takes them automatically in the same macrostep as the sampled event.
  The same holds for `done.state.*` transitions that the chart raises itself.
- **Durable dispatch.** `Engine.dispatch_probabilistic()` commits the new
  configuration and every recorded transition in one transaction. Each
  microstep is one `entity.state_transition` event, all caused by one command.
- **Randomness.** With `CounterRandomSource`, the draw is keyed by the entity,
  the full sorted configuration, the decision scope and the tick. Another seed,
  scope or tick gives an independent draw. The same inputs give the same
  decision.
- **Retry after failure.** A failed dispatch rolls back the entity, the events
  and the pending in-memory events. A retry at the same tick and scope takes the
  same decision and records it once.
- **At-most-once execution.** A decision scheduled as a durable command and run
  with `Engine.dispatch_scheduled()` executes once. A second delivery returns
  `False`.

### Limitations

- **`entity.state` is not always a string.** The chart writes the configuration
  to `entity.state`. It stores a string when one state is active and an
  `OrderedSet` of ids otherwise. The durable codec stores that `OrderedSet` as a
  plain `set`, which the chart accepts back as its configuration, so durable
  backends round-trip it (#808).
- **Attestation covers flat charts only.** Receipts sign one source and one
  target state per transition, and attested dispatch requires exactly one
  transition event. A `transition_authority` therefore refuses a chart with
  compound or parallel states with a `ValueError`, before anything is written
  (#809).
- **Completion transitions are automatic.** `done.state.*` / `done_state_*` (and
  `done.invoke.*` / `done_invoke_*`) events are extracted as eventless edges, so
  they are never sampled; the chart still takes them when its regions finish
  (#810).
- **`dispatch_probabilistic()` is at most once per decision.** Its command id is
  derived from the tick, entity, configuration, scope and event, and a
  `engine.command_consumed` marker with a deterministic id is committed with the
  transition. Replaying the same decision (for example a self transition at the
  same tick and scope) does nothing (#811). `Engine.dispatch()` itself stays
  unchanged unless called with `once=True`.
- **Eventless steps have no trigger name.** Their transition event records the
  string `"None"` as `trigger`.
- **Entity creation.** A new compound entity must start with `state=None`, so the
  chart activates its initial configuration, or with a full configuration. A
  single compound id such as `"active"` is an incomplete configuration.

### Recommendations for chart authors

- Completion events (`done_state_*` / `done.state.*`) need no exclusion: they
  are never sampled (#810).
- Exclude readiness, acknowledgement and resource-result events too. They are
  outcomes, not choices.
- Give a shared parallel event one weight. It is one choice.
- Pass guard inputs as `event_kwargs`. Do not rely on state the guard cannot see.
- Keep compound and parallel charts on `MemoryPersistence` until the codec and
  attestation gaps are closed. Flat charts work on every backend.
- When a decision must survive a restart without duplication, schedule it as a
  durable command and run it with `dispatch_scheduled()`.

The workload decision layer (`sose.workload.decisions`, #698) reuses the same
graph, configuration reader and guard filter. It samples only declared
candidates, so `done.state.*` events cannot be chosen there. It dispatches
through `Engine.dispatch`, so the persistence and attestation limits above also
apply.

## Boundary with the Scenario Engine

The Scenario Engine is intentionally not responsible for picking ordinary lifecycle
branches anymore.

It will later influence the probabilistic layer by changing context, weights or
external commands:

```text
Scenario: supplier disruption
        ↓
lead time / availability context changes
        ↓
wait_for_material weight increases
        ↓
Probabilistic Transition Graph
        ↓
normal deterministic SOSE execution
```

This prevents the future Scenario Engine from duplicating StateChart decision logic.


## Direct probabilistic eligibility

StateChart legality and probabilistic-dispatch eligibility are separate concerns.

A transition may be legally present in the StateChart while still requiring durable
operational prerequisites that must be established by a reconciler before dispatch.
Such events can be excluded from direct stochastic sampling:

```python
@probabilistic_transitions(
    {
        "start": 0.78,
        "wait_for_material": 0.20,
        "cancel": 0.02,
    },
    excluded_events={"start", "material_ready", "resource_ready", "interrupt", "resume"},
)
class WorkOrderChart(StateChart):
    ...
```

A single string is accepted as one event, so `excluded_events="start"` is equivalent
to `excluded_events={"start"}`.

Excluded events remain legal StateChart events and can still be dispatched explicitly
after durable prerequisites are satisfied. They are simply absent from
`choose_transition()` / `dispatch_probabilistic()` distributions.

## Direct decision API

Once statecharts are bound through the engine, a decision can be requested without
executing it:

```python
decision = ctx.statecharts.decide(
    work_order,
    guard_kwargs={"material_available": True},
    scope=("normal-operation",),
)

print(decision.event)
print(decision.probability)
```

The decision does not mutate the chart. Sending or dispatching the selected event
remains an explicit operation. `Engine.choose_transition()` samples the same
decision through the engine, and `Engine.dispatch_probabilistic()` samples it and
dispatches the chosen event durably.

## Decision points in workload mode

In workload mode (ADR-0012, #698) a domain's reconciler takes sampled decisions
only at **decision points** it declares in its `WorkloadSupport`:

```python
ADMISSION = DecisionPoint("admission", frozenset({"start", "cancel"}))

WorkloadSupport(..., decision_points={ADMISSION.name: ADMISSION})

# in reconcile_cases(persistence, engine, backend, config, case_ids, run):
run.decide(engine, case, "admission")
```

The contract differs from the direct API above in four ways:

- **Only declared candidates.** The choice is among the point's candidates that
  the bound chart has enabled (guards see `event_kwargs`). Other enabled events,
  such as readiness, resource or acknowledgement events, are never chosen.
- **Explicit weights only.** Every candidate must carry an explicit weight in the
  chart's `@probabilistic_transitions` and must not be excluded from sampling;
  otherwise `WorkloadSupport` refuses the point when it is constructed. A default
  weight is not a modelling decision.
- **Overrides within bounds.** `[domain.workload.decisions.<point>]` overrides
  weights per event, within the point's declared `bounds`. A weight of 0 disables
  an event, so 0/1 weights force a configured path. Weights are normalized over
  the enabled candidates, as in `ProbabilisticTransitionGraph.distribution`.
- **Case-keyed draws.** The draw is keyed by the workload's fixed seed, the case
  index, the point and a visit index (for a point a case reaches more than once).
  It does not depend on the tick, the time or the domain's mutable
  `random_seed`, so restarts and `tick_step` changes replay the same choices.

The chosen event is dispatched through `Engine.dispatch` as an ordinary,
recorded transition, with the case as correlation.
