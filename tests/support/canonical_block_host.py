"""A small host domain that embeds canonical blocks by delegation (ADR-0025 §1, #1093).

The host owns one ``host_site`` entity. Its config holds three opt-in blocks: a
keyed readers/writers lock (``count_locks``) and the same producer/consumer block
twice (``inbound``, ``outbound``). Each tick the host first runs its own step,
which drives the ports from a fixed script, then calls every set block's
``reconcile`` in field order: that position is fixed for this host.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from statemachine import State, StateChart

from sose.api import (
    DomainRegistry,
    Engine,
    EntityType,
    Scheduler,
    SimulationClock,
    SimulationContext,
    probabilistic_transitions,
)
from sose.core.randomness import CounterRandomSource
from sose.domain.config import DomainConfig, DomainDefinition
from sose.examples.canonical.blocks import check_collisions, host_blocks
from sose.examples.canonical.common import ORIGIN
from sose.examples.canonical.producer_consumer import ProducerConsumerBlockConfig
from sose.examples.canonical.readers_writers_lock import (
    ReadersWritersBlockConfig,
    readers_writers_block,
)

HOST_TYPE = "host_site"
MINUTE = timedelta(minutes=1)

# tick -> (mode, key, holder, hold): the host holds a grant for ``hold`` (None: until a
# ``("release", key, holder, mode)`` step) and then releases it itself; the block
# keeps no timers.
SCENARIOS: dict[str, dict[int, tuple[tuple[str, object, str, object], ...]]] = {
    # A read every tick, each held two ticks, and one write at tick 2.
    "reader_stream": {
        **{tick: (("read", ("wh1", "sku1"), f"pick-{tick}", 2 * MINUTE),) for tick in range(1, 9)},
        2: (
            ("read", ("wh1", "sku1"), "pick-2", 2 * MINUTE),
            ("write", ("wh1", "sku1"), "count", MINUTE),
        ),
    },
    # A write, a read, then another write, all at tick 1 on one key.
    "mixed_queue": {
        1: (
            ("write", "sku1", "count-a", 2 * MINUTE),
            ("read", "sku1", "pick", MINUTE),
            ("write", "sku1", "count-b", MINUTE),
        ),
    },
    # A holder asks again after the host released its first write; a read held
    # until the host releases it keeps a writer waiting on another key.
    "reacquire": {
        1: (("write", "sku1", "count", MINUTE), ("read", "sku2", "pick", None)),
        2: (("write", "sku2", "count-2", MINUTE),),
        3: (("write", "sku1", "count", MINUTE), ("release", "sku2", "pick", "read")),
    },
}


@probabilistic_transitions({}, excluded_events={"close"})
class SiteChart(StateChart):
    open = State(initial=True)
    closed = State(final=True)
    close = open.to(closed)


class HostConfig(DomainConfig):
    start_at: datetime = ORIGIN
    tick_step: timedelta = MINUTE
    random_seed: int = 7
    scenario: str = "reader_stream"
    count_locks: ReadersWritersBlockConfig | None = None
    inbound: ProducerConsumerBlockConfig | None = None
    outbound: ProducerConsumerBlockConfig | None = None


def build_runtime(persistence, config: HostConfig, now=None, tick: int = 0, *, owner_id: str):
    blocks = check_collisions({HOST_TYPE}, config)
    context = SimulationContext(
        clock=SimulationClock(
            now=config.start_at if now is None else now, step=config.tick_step, tick=tick
        ),
        random=CounterRandomSource(root_seed=config.random_seed),
        scheduler=Scheduler(),
    )
    registry = DomainRegistry()
    registry.register(EntityType(HOST_TYPE, SiteChart))
    for block in blocks.values():
        for entity_type in block.entity_types:
            registry.register(entity_type)
    return context, Engine(
        context=context, registry=registry, persistence=persistence, owner_id=owner_id
    )


def seed(persistence, config: HostConfig, *, owner_id: str):
    context, _ = build_runtime(persistence, config, config.start_at, 0, owner_id=owner_id)
    site = context.entities.create(key=("host", "site"), entity_type=HOST_TYPE, state="open")
    with persistence.transaction() as uow:
        uow.save_entity(site)
    for field, block in host_blocks(config).items():
        block.seed(persistence, context, getattr(config, field), owner_id=owner_id)
    return site


def _release_held(port, script, tick: int, now) -> None:
    """Release every grant the host has held for its scripted hold."""
    for at in sorted(step for step in script if step < tick):
        for mode, key, holder, hold in script[at]:
            request = None if mode == "release" or hold is None else port.active(key, holder, mode)
            if request is not None and port.granted(request):
                granted_at = datetime.fromisoformat(port.facts(request)["granted_at"])
                if now - granted_at >= hold:
                    port.release(request)


def _drive_locks(port, script, tick: int, now) -> None:
    """The retry-safe host pattern: every step reads the lock's state first.

    ``read`` / ``write`` return the holder's active request when it has one, and
    ``release(active(...))`` does nothing once the request is released, so a tick
    recovered after a crash repeats none of them.
    """
    _release_held(port, script, tick, now)
    for mode, key, holder, hold in script.get(tick, ()):
        if mode == "release":
            port.release(port.active(key, holder, hold))
        else:
            getattr(port, mode)(key, holder)


def reconcile(persistence, engine, backend, config: HostConfig, site) -> None:
    tick = engine.context.clock.tick
    blocks = host_blocks(config)
    if "count_locks" in blocks:
        port = blocks["count_locks"].port(persistence, engine, backend, config.count_locks)
        _drive_locks(port, SCENARIOS[config.scenario], tick, engine.context.clock.now)
    for field in ("inbound", "outbound"):
        if field in blocks:
            port = blocks[field].port(persistence, engine, backend, getattr(config, field))
            port.offer(f"item-{tick}", {"tick": tick})
            port.take(f"take-{tick}")
    for field, block in blocks.items():  # the blocks' fixed position: after the host step
        block.reconcile(persistence, engine, backend, getattr(config, field))


def definition_for(name: str = "canonical_block_host", **defaults) -> DomainDefinition:
    """The host domain with ``defaults`` as its config defaults."""
    config_model = HostConfig
    if defaults:
        config_model = type(
            "DefaultedHostConfig",
            (HostConfig,),
            {
                "__annotations__": {
                    field: HostConfig.model_fields[field].annotation for field in defaults
                },
                **defaults,
            },
        )
    return DomainDefinition(
        name=name,
        description="A test host embedding canonical blocks.",
        config_model=config_model,
        build_runtime=build_runtime,
        seed=seed,
        reconcile_tick=reconcile,
        export_attributes=readers_writers_block("count_locks").export_attributes,
    )
