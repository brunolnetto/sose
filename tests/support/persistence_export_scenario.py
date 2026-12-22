"""A run whose canonical export exercises the event log, entities and resource history.

Built for the export byte-identity guarantee of #907, on the #926 pattern: the same
run is persisted in an adapter, reopened, exported, and compared byte for byte with
the run on the canonical backend (``MemoryPersistence``).

The run holds a case entity that enters one state twice within one tick (entry
ordinals follow the tick, then the event-log order) and a preemptive resource whose
grant is preempted and resumed, so a lost, duplicated or reordered record changes the
exported bytes.
"""
from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from sose.backends.simpy import SimPyBackend
from sose.core.preemption import DurablePreemptiveResourceManager
from sose.core.runtime import PreemptiveResourceDefinition
from sose.export.identity import store_namespace
from sose.sinks.canonical_export import export_run
from tests.support.canonical_export import OWNER, T0, entity, state, transition

BAY = PreemptiveResourceDefinition("bay", capacity=1)
TRANSITIONS = (
    transition("c1", "new", "open", tick=0),
    transition("c1", "open", "in_progress", tick=1, minutes=60),
    transition("c1", "in_progress", "open", tick=1, minutes=90, trigger="reopen"),
    transition("c1", "open", "in_progress", tick=1, minutes=100),
    transition("c1", "in_progress", "resolved", tick=2, minutes=120),
)


def _manager(store):
    backend = SimPyBackend(origin=T0)
    manager = DurablePreemptiveResourceManager(store, owner_id=OWNER)
    manager.rebuild_backend(backend)
    backend.run_until(backend.now)
    return manager, backend


def _request(manager, backend, request_id, *, priority, preempt):
    return manager.ensure_requested(backend, resource_name="bay", request_id=request_id,
                                    requested_at=backend.now, priority=priority,
                                    preempt=preempt)


def build_run(store) -> None:
    """Persist the run in ``store`` through its public transaction surface."""
    with store.transaction() as uow:
        uow.save_preemptive_resource_definition(BAY)
        uow.save_job_state(state())
        uow.save_entity(entity("c1", state="resolved"))
        for event in TRANSITIONS[:2]:
            uow.append_event(event)
    with store.transaction() as uow:
        for event in TRANSITIONS[2:]:
            uow.append_event(event)
    manager, backend = _manager(store)
    _request(manager, backend, "routine", priority=100, preempt=False)
    backend.run_until(T0 + timedelta(minutes=10))
    emergency = _request(manager, backend, "emergency", priority=1, preempt=True)
    backend.run_until(T0 + timedelta(minutes=20))
    manager.release(backend, emergency.reservation_id)
    backend.run_until(T0 + timedelta(minutes=30))
    _request(manager, backend, "routine", priority=100, preempt=False)


def export_bytes(store, root: Path, *, namespace: str | None = None) -> dict[str, bytes]:
    """Every published file of the run's export, by relative path."""
    result = export_run(store, store, job_id=OWNER, root=root, namespace=namespace)
    return {str(path.relative_to(result.path)): path.read_bytes()
            for path in sorted(result.path.rglob("*")) if path.is_file()}


def canonical_reference(root: Path, *, namespace_of) -> dict[str, bytes]:
    """The run on the canonical backend, exported under ``namespace_of``'s namespace.

    A run's identity names its store namespace; the memory reference takes the
    namespace of the store it is compared with, so only the persisted records differ.
    """
    from sose.persistence.memory import MemoryPersistence

    reference = MemoryPersistence()
    build_run(reference)
    return export_bytes(reference, root, namespace=store_namespace(namespace_of))
