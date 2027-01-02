"""Sleeping barber, as a block and as a standalone canonical (ADR-0025).

``sleeping_barber_block(prefix)`` is the mechanism: a ``barber`` resource of
``capacity`` chairs and an ``abandoned`` store, with the port ``arrive`` (queue for
the barber), ``turn_away`` and ``serve``. ``definition`` is the standalone canonical
rebuilt on ``sleeping_barber_block(None)``, byte for byte.
"""

from __future__ import annotations

from dataclasses import dataclass

from pydantic import Field

from sose.core.runtime import ResourceDefinition, StoreDefinition
from sose.core.stores import DurableStoreManager

from .blocks import CanonicalBlock, CanonicalBlockConfig, Namespace, standalone_definition
from .common import CanonicalConfig

KIND = "sleeping_barber"


class SleepingBarberBlockConfig(CanonicalBlockConfig):
    participants: int = 5
    capacity: int = 1
    waiting_chairs: int = Field(default=3, ge=0)

    def block(self, prefix: str | None) -> CanonicalBlock:
        return sleeping_barber_block(prefix)


class SleepingBarberConfig(CanonicalConfig):
    participants: int = 5
    capacity: int = 1
    waiting_chairs: int = Field(default=3, ge=0)


@dataclass(frozen=True, slots=True)
class BarberPort:
    """Customers arrive at, are turned away from, or are served by the barber."""

    block: CanonicalBlock
    persistence: object
    engine: object
    backend: object
    config: object

    @property
    def barber(self) -> str:
        return self.block.namespace.name("barber")

    def arrive(self, customer: str) -> None:
        self.engine.resources.ensure_requested(
            self.backend,
            resource_name=self.barber,
            request_id=self.block.namespace.name(customer),
            requested_at=self.engine.context.clock.now,
        )

    def turn_away(self, customer: str, value: dict[str, object]) -> None:
        DurableStoreManager(self.persistence).ensure_put(
            self.backend,
            store_name=self.block.namespace.name("abandoned"),
            item_id=self.block.namespace.name(customer),
            value=value,
            requested_at=self.engine.context.clock.now,
        )

    def serve(self, request_id: str) -> None:
        """Release the barber's chair held by ``request_id`` (a namespaced request id)."""
        reservation = self.engine.resources.reservation_for(request_id)
        if reservation is not None:
            self.engine.resources.release(self.backend, reservation.reservation_id)

    def next_served(self) -> str | None:
        """The request id in the chair longest, or None."""
        reservations = sorted(
            (
                entry
                for entry in self.persistence.resource_reservations()
                if entry.resource_name == self.barber
            ),
            key=lambda reservation: (reservation.sequence, reservation.request_id),
        )
        return reservations[0].request_id if reservations else None

    def idle(self) -> bool:
        """No customer waits for or sits in the barber's chair."""
        return not any(
            entry.resource_name == self.barber
            for entry in (
                *self.persistence.resource_demands(),
                *self.persistence.resource_reservations(),
            )
        )


def _candidate_for_state(port, *, current) -> str:
    if current.state == "ready":
        return "ready"
    if current.state != "active":
        return "noop"
    return f"active:{port.next_served() or 'noop'}"


def _reconcile_ready_action(block, port, engine, config, *, current) -> bool:
    if current.state != "ready":
        return False
    accepted = min(config.participants, config.waiting_chairs + config.capacity)
    for index in range(accepted, config.participants):
        port.turn_away(f"customer-{index}", {"customer": index})
    for index in range(accepted):
        port.arrive(f"customer-{index}")
    block.transition(engine, current, "advance")
    return True


def _reconcile_active_action(block, port, engine, *, current, action) -> None:
    if current.state != "active":
        return
    target = action.removeprefix("active:")
    if target != "noop":
        port.serve(target)
    if port.idle():
        block.transition(engine, current, "finish")


def drive(block, persistence, engine, backend, config, current) -> None:
    """The synthetic driver of the standalone canonical, through the port."""
    port = block.port(persistence, engine, backend, config)
    action = block.resolve_action(
        persistence, engine, backend, _candidate_for_state(port, current=current)
    )
    if action == "ready":
        _reconcile_ready_action(block, port, engine, config, current=current)
    elif action.startswith("active:"):
        _reconcile_active_action(block, port, engine, current=current, action=action)


def sleeping_barber_block(prefix: str | None) -> CanonicalBlock:
    namespace = Namespace(prefix)
    return CanonicalBlock(
        kind=KIND,
        namespace=namespace,
        config_model=SleepingBarberBlockConfig,
        port_factory=BarberPort,
        case_attributes=lambda config: {
            "customers": config.participants,
            "waiting_chairs": config.waiting_chairs,
        },
        stores=lambda _config: (StoreDefinition(namespace.name("abandoned")),),
        resources=lambda config: (ResourceDefinition(namespace.name("barber"), config.capacity),),
    )


definition = standalone_definition(
    sleeping_barber_block(None),
    SleepingBarberConfig,
    driver=drive,
    description="Canonical sleeping-barber queue demonstrating capacity, waiting-room admission, and durable Resource ownership.",
    empty_check=frozenset({"resources"}),
)
# The standalone entry points, as module attributes as before.
build_runtime = definition.build_runtime
seed = definition.seed
reconcile = definition.reconcile_tick
