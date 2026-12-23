# Build your first durable SOSE domain

This guide builds the smallest useful SOSE model: one `TutorialJob` that moves

```text
queued -> running -> completed
```

The completion happens at a future logical time and must still happen after the
ephemeral backend is rebuilt.

The complete executable example lives in
`sose.examples.tutorial_job`.

## 1. Define durable domain state

```python
from dataclasses import dataclass

from sose.api import Entity


@dataclass(slots=True)
class TutorialJob(Entity):
    entity_type: str = "tutorial_job"
```

The entity is semantic truth. It is not a SimPy process or callback.

## 2. Define legal behavior

```python
from statemachine import State, StateChart

from sose.api import probabilistic_transitions


@probabilistic_transitions({}, excluded_events={"start", "finish"})
class TutorialJobChart(StateChart):
    queued = State(initial=True)
    running = State()
    completed = State(final=True)

    start = queued.to(running)
    finish = running.to(completed)
```

The StateChart answers **what is legal**. The example is deterministic, so both
events are excluded from stochastic selection and are dispatched explicitly.

## 3. Build the runtime from the public API

Pick a fixed logical origin and a persistence. The in-memory adapter keeps the
example self-contained; step 9 swaps it for a file:

```python
from datetime import UTC, datetime

from sose.api import MemoryPersistence

ORIGIN = datetime(2027, 4, 1, 9, tzinfo=UTC)
persistence = MemoryPersistence()
```

Then assemble the context, the registry and the engine over that persistence:

```python
from datetime import timedelta

from sose.api import (
    DomainRegistry,
    Engine,
    EntityType,
    RandomSource,
    Scheduler,
    SimulationClock,
    SimulationContext,
)

context = SimulationContext(
    clock=SimulationClock(now=ORIGIN, step=timedelta(hours=1)),
    random=RandomSource(root_seed=1701),
    scheduler=Scheduler(),
)

registry = DomainRegistry()
registry.register(EntityType("tutorial_job", TutorialJobChart))

engine = Engine(
    context=context,
    registry=registry,
    persistence=persistence,
    owner_id="tutorial",
)
```

`owner_id` names the durable owner of this runtime's records. A restarted
runtime must use the same owner to resume them.

Domain authors should prefer `sose.api` for compatibility-relevant concepts.
A concrete optional backend is imported explicitly because it is an execution
choice:

```python
from sose.backends.simpy import SimPyBackend
```

## 4. Persist the entity

Create through the context factory, then save it transactionally:

```python
job = context.entities.create(
    TutorialJob,
    key=("tutorial-job", "example"),
    state="queued",
    attributes={"job_key": "example"},
)

with persistence.transaction() as uow:
    uow.save_entity(job)
```

Factories give identities and timestamps deterministic runtime semantics.

## 5. Dispatch the immediate transition

Commands express intention. The engine applies the command through the bound
StateChart and persists the resulting state/event transactionally:

```python
start = engine.context.commands.create(
    "start",
    target=job,
    correlation_id=job.id,
    key=("tutorial-job", job.id, "start"),
)
engine.dispatch(start)
```

Do not assign `job.state = "running"` as process orchestration.

## 6. Schedule durable future meaning

Create a command for the future and submit it through
`context.schedules`:

```python
complete_at = ORIGIN + timedelta(hours=2)

finish = engine.context.commands.create(
    "finish",
    target=job,
    due_at=complete_at,
    correlation_id=job.id,
    key=("tutorial-job", job.id, "finish"),
)
engine.context.schedules.at(complete_at, command=finish)
```

The durable scheduler persists the command and ScheduledWork. The backend merely
receives a reconstructible callback.

Avoid the lower-level compatibility-only `context.scheduler` queue for new
domain code.

## 7. Attach an ephemeral backend

```python
backend = SimPyBackend(origin=ORIGIN)
engine.rebuild_backend(backend)
backend.run_until(ORIGIN + timedelta(hours=1))
```

The backend receives the pending `finish` from the durable ScheduledWork and
advances one hour. The job is still `running`: its completion is due at
`complete_at`, an hour later. Suppose the process stops here.

## 8. Prove restart semantics

The important test is not only that the happy path works. A restart discards the
context, the engine and the backend, and builds new ones over the same persistence
and owner. The backend's clock is ephemeral; the durable truth knows only the last
committed simulation position. The new runtime therefore starts at that position,
or at the origin when nothing has committed yet, and `rebuild_backend` refuses a
backend whose clock disagrees with it:

```python
position = persistence.simulation_position(owner_id="tutorial")
restart_at = position.logical_time if position is not None else ORIGIN
restart_tick = position.logical_tick if position is not None else 0

restarted_context = SimulationContext(
    clock=SimulationClock(now=restart_at, step=timedelta(hours=1), tick=restart_tick),
    random=RandomSource(root_seed=1701),
    scheduler=Scheduler(),
)
restarted_engine = Engine(
    context=restarted_context,
    registry=registry,
    persistence=persistence,
    owner_id="tutorial",
)
restarted_backend = SimPyBackend(origin=restart_at)
restarted_engine.rebuild_backend(restarted_backend)
restarted_backend.run_until(complete_at)
```

Nothing in memory survives: the pending `finish` is rebuilt from the durable
ScheduledWork and fires at `complete_at`. The job is now `completed` and the
ScheduledWork is consumed. Here no scheduled work had committed before the stop, so
the restart starts at `ORIGIN`; the hour the old backend advanced is lost, which is
correct, because it changed no durable truth. Tests can do the same with the
helper `sose.testing.restart.restart_reference_runtime`, as
`tests/unit/sose/examples/tutorial_job/test_tutorial_job.py` does.

The result must be the same durable truth.

This is the core SOSE architecture:

```text
durable entity + command + ScheduledWork
            |
            | reconstruct
            v
      ephemeral backend
```

## 9. Move to a real persistence boundary

For a file-backed model:

```python
from sose.api import SQLitePersistence

persistence = SQLitePersistence("simulation.sqlite3")
```

The domain and engine code do not change. Run the second block of step 3 and steps
4 to 8 again, and the job completes in `simulation.sqlite3`.

## What to learn next

Once this minimal flow is clear:

- resources/contention: Manufacturing, Hospitals, Field Service;
- Store ownership: Insurance, Airports, Warehouse;
- preemption: Aviation;
- immutable occurrences: Telecom, Energy, Transit;
- interval ownership: Hospitality;
- future-effective intent: Subscription/SaaS;
- persistence contract: `docs/architecture/persistence-conformance.md`;
- public compatibility tiers: `docs/architecture/public-api.md`.

A new domain should introduce semantic pressure rather than duplicate an
existing Reference with different nouns.
