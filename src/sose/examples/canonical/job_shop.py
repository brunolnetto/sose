"""Job shop, as a block and as a standalone canonical (ADR-0025).

``job_shop_block(prefix)`` is the mechanism: ``machines`` single-capacity
``machine-{i}`` resources and a ``completed_operations`` store. A job is a route of
two machines; its port is ``submit(job, route)``, ``complete(request)`` and
``admit_next(job, route)``. ``definition`` is the standalone canonical rebuilt on
``job_shop_block(None)``, byte for byte.
"""

from __future__ import annotations

from dataclasses import dataclass

from pydantic import Field

from sose.core.runtime import ResourceDefinition, StoreDefinition
from sose.core.stores import DurableStoreManager

from .blocks import CanonicalBlock, CanonicalBlockConfig, Namespace, standalone_definition
from .common import CanonicalConfig

KIND = "job_shop"


class JobShopBlockConfig(CanonicalBlockConfig):
    participants: int = 3
    machines: int = Field(default=2, ge=1)

    def block(self, prefix: str | None) -> CanonicalBlock:
        return job_shop_block(prefix)


class JobShopConfig(CanonicalConfig):
    participants: int = 3
    machines: int = Field(default=2, ge=1)


def _route(job: int, machines: int) -> tuple[int, int]:
    return (job % machines, (job + 1) % machines)


@dataclass(frozen=True, slots=True)
class MachinesPort:
    """Jobs take their route's machines one operation at a time."""

    block: CanonicalBlock
    persistence: object
    engine: object
    backend: object
    config: JobShopBlockConfig

    def operation(self, job: int, operation: int) -> str:
        return self.block.namespace.name(f"job-{job}-op-{operation}")

    def _request(self, job: int, operation: int, machine: int) -> None:
        self.engine.resources.ensure_requested(
            self.backend,
            resource_name=self.block.namespace.name(f"machine-{machine}"),
            request_id=self.operation(job, operation),
            requested_at=self.engine.context.clock.now,
        )

    def submit(self, job: int, route: tuple[int, int]) -> None:
        """Queue the job's first operation on the first machine of its route."""
        self._request(job, 0, route[0])

    def completed(self) -> set[str]:
        store = self.block.namespace.name("completed_operations")
        return {item.item_id for item in self.persistence.store_items() if item.store_name == store}

    def complete(self, request_id: str) -> None:
        """Record the operation ``request_id`` (``...job-{j}-op-{o}``) done and free its machine."""
        _, job, _, operation = request_id.rsplit("-", 3)
        DurableStoreManager(self.persistence).ensure_put(
            self.backend,
            store_name=self.block.namespace.name("completed_operations"),
            item_id=f"{request_id}-done",
            value={"job": int(job), "operation": int(operation)},
            requested_at=self.engine.context.clock.now,
        )
        reservation = self.engine.resources.reservation_for(request_id)
        if reservation is not None:
            self.engine.resources.release(self.backend, reservation.reservation_id)

    def admit_next(self, job: int, route: tuple[int, int], completed: set[str]) -> None:
        """Queue the job's second operation once its first is done."""
        successor = self.operation(job, 1)
        if f"{self.operation(job, 0)}-done" not in completed or f"{successor}-done" in completed:
            return
        if not self.engine.resources.has_request(successor):
            self._request(job, 1, route[1])

    def in_progress(self) -> str | None:
        for job in range(self.config.participants):
            for operation in (0, 1):
                if (
                    self.engine.resources.reservation_for(self.operation(job, operation))
                    is not None
                ):
                    return self.operation(job, operation)
        return None


def _candidate_state(*, current_state: str, port) -> str:
    if current_state == "ready":
        return "ready"
    if current_state != "active":
        return "noop"
    target = port.in_progress()
    if target is not None:
        return f"active:{target}"
    completed = port.completed()
    if all(
        f"{port.operation(job, 1)}-done" in completed for job in range(port.config.participants)
    ):
        return "active:finish"
    return "active:admit-successors"


def _reconcile_active(block, port, engine, config, *, current, action: str) -> None:
    active_action = action.removeprefix("active:")
    if active_action == "admit-successors":
        completed = port.completed()
        for job in range(config.participants):
            port.admit_next(job, _route(job, config.machines), completed)
    elif active_action == "finish":
        block.transition(engine, current, "finish")
    elif active_action.startswith(block.namespace.name("job-")):
        port.complete(active_action)


def drive(block, persistence, engine, backend, config, current) -> None:
    """The synthetic driver of the standalone canonical, through the port."""
    port = block.port(persistence, engine, backend, config)
    action = block.resolve_action(
        persistence, engine, backend, _candidate_state(current_state=current.state, port=port)
    )
    if action == "ready":
        if current.state != "ready":
            return
        for job in range(config.participants):
            port.submit(job, _route(job, config.machines))
        block.transition(engine, current, "advance")
    elif action.startswith("active:") and current.state == "active":
        _reconcile_active(block, port, engine, config, current=current, action=action)


def job_shop_block(prefix: str | None) -> CanonicalBlock:
    namespace = Namespace(prefix)
    return CanonicalBlock(
        kind=KIND,
        namespace=namespace,
        config_model=JobShopBlockConfig,
        port_factory=MachinesPort,
        case_attributes=lambda config: {"jobs": config.participants, "machines": config.machines},
        stores=lambda _config: (StoreDefinition(namespace.name("completed_operations")),),
        resources=lambda config: tuple(
            ResourceDefinition(namespace.name(f"machine-{index}"), 1)
            for index in range(config.machines)
        ),
    )


definition = standalone_definition(
    job_shop_block(None),
    JobShopConfig,
    driver=drive,
    description="Canonical job-shop scheduling problem demonstrating deterministic multi-machine Resource contention.",
    empty_check=frozenset({"resources"}),
)
# The standalone entry points, as module attributes as before.
build_runtime = definition.build_runtime
seed = definition.seed
reconcile = definition.reconcile_tick
