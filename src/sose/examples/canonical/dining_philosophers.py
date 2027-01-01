"""Dining philosophers, as a block and as a standalone canonical (ADR-0025).

``dining_philosophers_block(prefix)`` is the mechanism: one ``fork-{i}`` resource per
philosopher, taken in ascending fork order so no cycle of waits can form. Its port
is ``acquire_all`` (request the next fork of the ordered pair) and ``release_all``.
``definition`` is the standalone canonical rebuilt on
``dining_philosophers_block(None)``, byte for byte.
"""

from __future__ import annotations

from dataclasses import dataclass

from sose.core.runtime import ResourceDefinition

from .blocks import CanonicalBlock, CanonicalBlockConfig, Namespace, standalone_definition
from .common import CanonicalConfig

KIND = "dining_philosophers"


class DiningPhilosophersBlockConfig(CanonicalBlockConfig):
    participants: int = 5

    def block(self, prefix: str | None) -> CanonicalBlock:
        return dining_philosophers_block(prefix)


class DiningPhilosophersConfig(CanonicalConfig):
    participants: int = 5


def _fork_pair(philosopher: int, participants: int) -> tuple[int, int]:
    return tuple(sorted((philosopher, (philosopher + 1) % participants)))


@dataclass(frozen=True, slots=True)
class ForksPort:
    """Philosophers acquire their two forks in ascending order and release both."""

    block: CanonicalBlock
    persistence: object
    engine: object
    backend: object
    config: DiningPhilosophersBlockConfig

    @property
    def participants(self) -> int:
        return self.config.participants

    def _request(self, philosopher: int, fork: int) -> str:
        return self.block.namespace.name(f"p{philosopher}-fork-{fork}")

    def requests(self, philosopher: int) -> tuple[str, str]:
        first, second = _fork_pair(philosopher, self.participants)
        return self._request(philosopher, first), self._request(philosopher, second)

    def holds(self, request_id: str) -> bool:
        return self.engine.resources.reservation_for(request_id) is not None

    def acquire_all(self, philosopher: int) -> None:
        """Request the first fork of the ordered pair not yet requested."""
        resources = self.engine.resources
        for fork in _fork_pair(philosopher, self.participants):
            request_id = self._request(philosopher, fork)
            if not resources.has_request(request_id):
                resources.ensure_requested(
                    self.backend,
                    resource_name=self.block.namespace.name(f"fork-{fork}"),
                    request_id=request_id,
                    requested_at=self.engine.context.clock.now,
                )
                return

    def release_all(self, philosopher: int) -> None:
        """Release every fork the philosopher holds, in fork order."""
        resources = self.engine.resources
        for request_id in self.requests(philosopher):
            reservation = resources.reservation_for(request_id)
            if reservation is not None:
                resources.release(self.backend, reservation.reservation_id)

    def idle(self) -> bool:
        forks = {self.block.namespace.name(f"fork-{fork}") for fork in range(self.participants)}
        return not any(
            entry.resource_name in forks
            for entry in (
                *self.persistence.resource_demands(),
                *self.persistence.resource_reservations(),
            )
        )


def _active_candidate(port, participants: int) -> str:
    for philosopher in range(participants):
        if any(port.holds(request_id) for request_id in port.requests(philosopher)):
            return f"active:p{philosopher}"
    return "active:noop"


def _step_philosopher(port, philosopher: int) -> None:
    first_id, second_id = port.requests(philosopher)
    holds_first = port.holds(first_id)
    if holds_first and not port.engine.resources.has_request(second_id):
        port.acquire_all(philosopher)
    holds_second = port.holds(second_id)
    if holds_second:  # both forks, or a second fork left after the first
        port.release_all(philosopher)


def _candidate_for_state(port, *, current, participants: int) -> str:
    if current.state == "ready":
        return "ready"
    if current.state == "active":
        return _active_candidate(port, participants)
    return "noop"


def _reconcile_ready_action(block, port, engine, *, current, participants: int) -> None:
    if current.state != "ready":
        return
    for philosopher in range(participants):
        port.acquire_all(philosopher)
    block.transition(engine, current, "advance")


def _reconcile_active_action(block, port, engine, *, current, action: str) -> None:
    if current.state != "active":
        return
    target = action.removeprefix("active:")
    if target != "noop":
        _step_philosopher(port, int(target[1:]))
    if port.idle():
        block.transition(engine, current, "finish")


def drive(block, persistence, engine, backend, config, current) -> None:
    """The synthetic driver of the standalone canonical, through the port."""
    port = block.port(persistence, engine, backend, config)
    candidate = _candidate_for_state(port, current=current, participants=config.participants)
    action = block.resolve_action(persistence, engine, backend, candidate)
    if action == "ready":
        _reconcile_ready_action(
            block, port, engine, current=current, participants=config.participants
        )
    elif action.startswith("active:"):
        _reconcile_active_action(block, port, engine, current=current, action=action)


def dining_philosophers_block(prefix: str | None) -> CanonicalBlock:
    namespace = Namespace(prefix)
    return CanonicalBlock(
        kind=KIND,
        namespace=namespace,
        config_model=DiningPhilosophersBlockConfig,
        port_factory=ForksPort,
        case_attributes=lambda config: {"philosophers": config.participants},
        resources=lambda config: tuple(
            ResourceDefinition(namespace.name(f"fork-{index}"), 1)
            for index in range(config.participants)
        ),
    )


definition = standalone_definition(
    dining_philosophers_block(None),
    DiningPhilosophersConfig,
    driver=drive,
    description="Canonical dining-philosophers problem demonstrating ordered durable Resource acquisition and contention.",
    empty_check=frozenset({"resources"}),
)
# The standalone entry points, as module attributes as before.
build_runtime = definition.build_runtime
seed = definition.seed
reconcile = definition.reconcile_tick
