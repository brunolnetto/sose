"""Bounded-buffer producer/consumer, as a block and as a standalone canonical (ADR-0025).

``producer_consumer_block(prefix)`` is the mechanism: a FIFO store of ``capacity``
items with the port ``offer`` / ``take``. ``definition`` is the standalone canonical
rebuilt on ``producer_consumer_block(None)``, byte for byte: its synthetic driver
offers one item per participant, then takes one per participant.
"""

from __future__ import annotations

from dataclasses import dataclass

from sose.core.runtime import StoreDefinition
from sose.core.stores import DurableStoreManager

from .blocks import CanonicalBlock, CanonicalBlockConfig, Namespace, standalone_definition
from .common import CanonicalConfig

KIND = "producer_consumer"


class ProducerConsumerBlockConfig(CanonicalBlockConfig):
    # The standalone config's own constraints, so the standalone accepts what it did.
    participants: int = 4
    capacity: int = 2

    def block(self, prefix: str | None) -> CanonicalBlock:
        return producer_consumer_block(prefix)


class ProducerConsumerConfig(CanonicalConfig):
    participants: int = 4
    capacity: int = 2


@dataclass(frozen=True, slots=True)
class BufferPort:
    """Offer items to the bounded buffer and take them, in FIFO order."""

    block: CanonicalBlock
    persistence: object
    engine: object
    backend: object
    config: object

    @property
    def store(self) -> str:
        return self.block.namespace.name("buffer")

    def offer(self, item: str, value: dict[str, object]) -> None:
        DurableStoreManager(self.persistence).ensure_put(
            self.backend,
            store_name=self.store,
            item_id=self.block.namespace.name(item),
            value=value,
            requested_at=self.engine.context.clock.now,
        )

    def take(self, request: str) -> None:
        DurableStoreManager(self.persistence).ensure_selection(
            self.backend,
            store_name=self.store,
            request_id=self.block.namespace.name(request),
            requested_at=self.engine.context.clock.now,
        )

    def taken(self) -> int:
        """How many takes the buffer has answered."""
        return len(
            [
                result
                for result in self.persistence.store_get_results()
                if result.store_name == self.store
            ]
        )


def _candidate_for_state(current) -> str:
    return current.state if current.state in {"ready", "active"} else "noop"


def _reconcile_ready(block, port, engine, config, *, current) -> None:
    if current.state != "ready":
        return
    for index in range(config.participants):
        port.offer(f"item-{index}", {"producer": index})
    block.transition(engine, current, "advance")


def _reconcile_active(block, port, engine, config, *, current) -> None:
    if current.state != "active":
        return
    for index in range(config.participants):
        port.take(f"consumer-{index}")
    if port.taken() == config.participants:
        block.transition(engine, current, "finish")


def drive(block, persistence, engine, backend, config, current) -> None:
    """The synthetic driver of the standalone canonical, through the port."""
    action = block.resolve_action(persistence, engine, backend, _candidate_for_state(current))
    port = block.port(persistence, engine, backend, config)
    if action == "ready":
        _reconcile_ready(block, port, engine, config, current=current)
    elif action == "active":
        _reconcile_active(block, port, engine, config, current=current)


def producer_consumer_block(prefix: str | None) -> CanonicalBlock:
    namespace = Namespace(prefix)
    return CanonicalBlock(
        kind=KIND,
        namespace=namespace,
        config_model=ProducerConsumerBlockConfig,
        port_factory=BufferPort,
        case_attributes=lambda config: {"capacity": config.capacity},
        stores=lambda config: (
            StoreDefinition(namespace.name("buffer"), kind="fifo", capacity=config.capacity),
        ),
    )


definition = standalone_definition(
    producer_consumer_block(None),
    ProducerConsumerConfig,
    driver=drive,
    description="Canonical bounded-buffer producer/consumer problem demonstrating durable Store backpressure.",
    empty_check=frozenset({"stores"}),
)
# The standalone entry points, as module attributes as before.
build_runtime = definition.build_runtime
seed = definition.seed
reconcile = definition.reconcile_tick
