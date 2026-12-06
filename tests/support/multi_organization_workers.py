"""Process entry points for multi-organization equivalence tests (#718, #496).

Generalizes ``organization_workers`` to several organizations: each one has its own
``organization_id`` and owner/job identities (``<name>:fulfill``, ``<name>:warehouse``)
and may declare both components or only one of them. Spawned child processes import
this module, so it holds the definitions, the workload, the store openers and the
crash hook.
"""
from __future__ import annotations

import os
from contextlib import contextmanager

from sose.composition.organization import OrganizationDefinition, ProcessComponent, ScheduledJob
from sose.composition.organization_jobs import build_attested_component_jobs
from sose.composition.organization_snapshot import snapshot_organization
from tests.support import organization_workers as org

FENCED_EXIT = 96
COMPONENTS = {
    "fulfillment": ("warehouse_fulfillment", "fulfill", org.FULFILLMENT_CHARTS),
    "warehouse": ("warehouse_management", "warehouse", org.WAREHOUSE_CHARTS),
}


def owner(name: str, component: str) -> str:
    """The component's owner, which is also its job ID (P496-B owner rule)."""
    return f"{name}:{COMPONENTS[component][1]}"


def definition(name: str, components: tuple[str, ...] = ("fulfillment", "warehouse"),
               ) -> OrganizationDefinition:
    return OrganizationDefinition(
        organization_id=f"org:{name}", version=1,
        components=tuple(
            ProcessComponent(component, COMPONENTS[component][0], owner(name, component),
                             COMPONENTS[component][2])
            for component in components
        ),
        jobs=tuple(
            ScheduledJob(owner(name, component), component, f"trigger:{component}")
            for component in components
        ),
    )


def owners(spec: OrganizationDefinition) -> tuple[str, ...]:
    return tuple(component.owner_id for component in spec.components)


def snapshot(spec: OrganizationDefinition, persistence):
    return snapshot_organization(spec, persistence, **org.admission())


def runner(persistence, spec: OrganizationDefinition, job_id: str, worker: str):
    jobs = build_attested_component_jobs(
        spec, persistence, backend_factory=org._backend, worker_id=worker, **org.admission(),
    )
    return {job.scheduled.job_id: job for job in jobs}[job_id].runner


def run_interleaved(persistence, specs, worker: str = "worker") -> None:
    """Every job of every organization, trigger by trigger, in one store."""
    runners = [runner(persistence, spec, job_id, worker)
               for spec in specs for job_id in owners(spec)]
    for component in runners:
        component.initialize({})
    for index in range(org.TRIGGERS):
        for component in runners:
            component.run_trigger(
                trigger_id=org.trigger_id(component.job.job_id, index), triggered_at=org.T0,
            )


def durable_state(persistence, owner_ids) -> dict:
    """``organization_workers.durable_state`` for arbitrary owners (one coherent view)."""
    with persistence.read_snapshot() as view:
        events = view.events()
        return {
            "events_by_owner": {
                key: [event for event in events if event.owner_id == key]
                for key in sorted({event.owner_id for event in events})
            },
            "entities": sorted(view.entities(), key=lambda e: (e.entity_type, e.id)),
            "resource_demands": view.resource_demands(),
            "resource_reservations": view.resource_reservations(),
            "resource_release_intents": view.resource_release_intents(),
            "simulation_positions": {
                key: view.simulation_position(owner_id=key) for key in sorted(owner_ids)
            },
            "job_states": sorted(view.job_states(), key=lambda state: state.job_id),
            "scheduled_work": view.scheduled_work(),
        }


def open_store(location: tuple[str, str, str]):
    """``("postgres", dsn, namespace)`` or ``("sqlite", path, namespace)``."""
    kind, target, namespace = location
    if kind == "sqlite":
        from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

        return SQLiteIncrementalPersistence(target, namespace=namespace)
    from sose.persistence.postgres import PostgresPersistence

    return PostgresPersistence(target, namespace=namespace)


@contextmanager
def _crash_on_pending_demand(persistence, owner_id: str):
    """Exit right after the first commit that leaves a demand of ``owner_id`` pending.

    That is the window between a durable ``ResourceDemand`` and its grant, whatever
    the adapter's commit count.
    """
    original = persistence.transaction

    @contextmanager
    def watching(*args, **kwargs):
        with original(*args, **kwargs) as uow:
            yield uow
        if any(demand.owner_id == owner_id for demand in persistence.resource_demands()):
            os._exit(org.CRASH_EXIT)

    persistence.transaction = watching
    try:
        yield
    finally:
        persistence.transaction = original


def component_worker(location, name: str, components: tuple[str, ...], job_id: str,
                     worker: str, crash_trigger: int | None = None, crash_commits: int = 2,
                     recover_trigger: int | None = None,
                     crash_on_pending_demand: bool = False) -> None:
    """Child process: run one component of one organization; optionally die mid-trigger.

    Same contract as ``organization_workers.component_worker`` (exit codes, explicit
    recovery), for any organization and for the SQLite or PostgreSQL adapter. With
    ``crash_on_pending_demand`` the crash comes right after the job's first resource
    demand commits, instead of after ``crash_commits`` commits. A worker fenced by
    another worker's takeover exits with ``FENCED_EXIT``.
    """
    spec = definition(name, components)
    with open_store(location) as persistence:
        try:
            _run_component(persistence, spec, job_id, worker, crash_trigger, crash_commits,
                           recover_trigger, crash_on_pending_demand)
        except RuntimeError as error:
            if "requires explicit recovery" in str(error):
                os._exit(org.REFUSED_EXIT)
            if type(error).__name__ == "StaleWriterError":
                os._exit(FENCED_EXIT)
            raise


def _run_component(persistence, spec, job_id, worker, crash_trigger, crash_commits,
                   recover_trigger, crash_on_pending_demand) -> None:
    component = runner(persistence, spec, job_id, worker)
    component.initialize({})
    for index in range(org.TRIGGERS):
        trigger = org.trigger_id(job_id, index)
        if index == crash_trigger:
            hook = (_crash_on_pending_demand(persistence, job_id) if crash_on_pending_demand
                    else org._crash_after(persistence, crash_commits))
            with hook:
                component.run_trigger(trigger_id=trigger, triggered_at=org.T0)
            raise AssertionError("the crash hook did not fire inside the occurrence")
        component.run_trigger(trigger_id=trigger, triggered_at=org.T0,
                              recover=index == recover_trigger)
