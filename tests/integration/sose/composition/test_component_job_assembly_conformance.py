"""#715: conformance of the attested component-job assembly (#496).

Complements ``test_attested_component_jobs`` (independent leases, restart, takeover,
plain/attested refusal, scheduled slots, replay and explicit recovery) with:

- a refused assembly, for any reason, persists nothing and fences nobody;
- every field of ``OrganizationJobAttestation`` is binding: a runner built from a
  definition that differs in any of them is refused before it claims the lease;
- two organizations in one namespace share no job, owner, lease or trigger record;
- the snapshot tells an absent, a present-but-unattested and an attested checkpoint
  apart.

Memory, SQLite incremental and (with ``SOSE_TEST_POSTGRES_DSN``) PostgreSQL.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from sose.composition import organization_jobs
from sose.composition.boundary import BoundaryConsumerRegistry
from sose.composition.organization import ProcessComponent, ScheduledJob
from sose.composition.organization_snapshot import snapshot_organization
from sose.examples.catalog import builtin_catalog
from sose.examples.process_manifest import builtin_process_manifests
from sose.jobs.persistent import PersistentJobRunner
from sose.jobs.runner import SimulationJob
from sose.persistence.memory import MemoryPersistence
from tests.integration.sose.composition.test_attested_component_jobs import (  # noqa: F401
    FULFILL,
    T0,
    WAREHOUSE,
    _backend,
    build,
    definition,
    observe,
    opener,
)

# ``opener`` is an imported fixture requested by name.
# ruff: noqa: F811
OTHER_FULFILL, OTHER_WAREHOUSE = "org-b:fulfill", "org-b:warehouse"


def durable(store, *job_ids):
    """Everything a job assembly or a refused runner could have written."""
    return (
        store.job_states(), store.events(), store.entities(), store.writer_epoch(),
        tuple(store.scoped_writer_epoch(job_id) for job_id in job_ids),
    )


def _misbound_last_job(spec):
    # Sorted by job_id, "org:warehouse" is built after "org:fulfill": the refusal
    # must still come before the first job is built.
    return replace(spec, jobs=(spec.jobs[0], ScheduledJob("org:zz", "warehouse", "t:w")))


def _unregistered_chart(spec):
    return replace(spec, components=(
        spec.components[0], replace(spec.components[1], statechart_types=("NoSuchChart",)),
    ))


REFUSED_ASSEMBLIES = {
    "job-not-its-owner": (_misbound_last_job, {}, "must use its component's process owner"),
    "unregistered-chart": (_unregistered_chart, {}, "NoSuchChart"),
    "blank-worker": (lambda spec: spec, {"worker": " "}, "worker_id"),
}


@pytest.mark.parametrize("case", sorted(REFUSED_ASSEMBLIES))
@pytest.mark.parametrize("registered", [False, True], ids=["fresh", "registered"])
def test_a_refused_assembly_persists_nothing_and_fences_nobody(opener, case, registered):
    store = opener()
    if registered:
        jobs = build(store)
        for job in jobs.values():
            job.runner.initialize({})
        jobs[FULFILL].runner.run_trigger(trigger_id="f-1", triggered_at=T0)
    before = durable(store, FULFILL, WAREHOUSE, "org:zz")
    make_spec, kwargs, message = REFUSED_ASSEMBLIES[case]
    with pytest.raises(ValueError, match=message):
        build(store, make_spec(definition()), **kwargs)
    assert durable(store, FULFILL, WAREHOUSE, "org:zz") == before


def test_an_invalid_job_parameter_refuses_the_assembly_without_writing(opener):
    store = opener()
    before = durable(store, FULFILL, WAREHOUSE)
    with pytest.raises(ValueError, match="ticks_per_trigger"):
        organization_jobs.build_attested_component_jobs(
            definition(), store, catalog=builtin_catalog(),
            manifests=builtin_process_manifests(), consumers=BoundaryConsumerRegistry(),
            backend_factory=_backend, worker_id="worker-1", ticks_per_trigger=0,
        )
    assert durable(store, FULFILL, WAREHOUSE) == before


def _rename_component(spec):
    return replace(
        spec,
        components=(replace(spec.components[0], component_id="fulfillment-2"),
                    spec.components[1]),
        jobs=(replace(spec.jobs[0], component_id="fulfillment-2"), spec.jobs[1]),
    )


def _swap_domain(spec):
    return replace(spec, components=(
        ProcessComponent("fulfillment", "warehouse_management", FULFILL,
                         ("WarehouseSiteChart",)),
        spec.components[1],
    ))


# Each changes exactly one input of the attestation of the fulfillment job.
ATTESTATION_FIELDS = {
    "organization_id": lambda spec: replace(spec, organization_id="org:other"),
    "definition_fingerprint": lambda spec: replace(spec, version=2),
    "fingerprint-via-trigger-namespace": lambda spec: replace(
        spec, jobs=(replace(spec.jobs[0], trigger_namespace="trigger:f2"), spec.jobs[1]),
    ),
    "config_epoch": lambda spec: replace(spec, config_epoch=1),
    "component_id": _rename_component,
    "domain_name": _swap_domain,
}


@pytest.mark.parametrize("field", sorted(ATTESTATION_FIELDS))
def test_every_attestation_field_binds_the_checkpoint(opener, field):
    store = opener()
    job = build(store)[FULFILL]
    job.runner.initialize({})
    job.runner.run_trigger(trigger_id="f-1", triggered_at=T0)
    other = ATTESTATION_FIELDS[field](definition())
    rebuilt = build(store, other)[FULFILL]
    assert rebuilt.attestation != job.attestation
    before = durable(store, FULFILL)

    with pytest.raises(ValueError, match="attestation differs"):
        rebuilt.runner.run_trigger(trigger_id="f-2", triggered_at=T0)
    with pytest.raises(ValueError, match="attestation differs"):
        rebuilt.run_scheduled_trigger(scheduled_for=T0)
    # Refused before the lease claim: the correctly bound worker keeps its epoch.
    assert durable(store, FULFILL) == before
    with pytest.raises(ValueError, match="another organizational binding|domain contradicts"):
        observe(store, other)
    assert store.job_state(FULFILL).organization_attestation == job.attestation


def _other_organization(*, fulfill_owner=OTHER_FULFILL):
    spec = definition()
    return replace(
        spec, organization_id="org:p496b-other",
        components=(replace(spec.components[0], owner_id=fulfill_owner),
                    replace(spec.components[1], owner_id=OTHER_WAREHOUSE)),
        jobs=(ScheduledJob(fulfill_owner, "fulfillment", "trigger:fulfill"),
              ScheduledJob(OTHER_WAREHOUSE, "warehouse", "trigger:warehouse")),
    )


def test_two_organizations_in_one_namespace_share_no_job_lease_or_trigger(opener):
    store = opener()
    first, second = build(store), build(store, _other_organization(), worker="worker-b")
    jobs = (first[FULFILL], second[OTHER_FULFILL], first[WAREHOUSE], second[OTHER_WAREHOUSE])
    for job in jobs:
        job.runner.initialize({})
    # Interleaved, with the same scheduled slot and the same free-form trigger id:
    # each job records its own occurrence, nobody waits for or fences anybody else.
    for job in jobs:
        job.run_scheduled_trigger(scheduled_for=T0)
        job.runner.run_trigger(trigger_id="shared-id", triggered_at=T0)
    for job in jobs:
        job.run_scheduled_trigger(scheduled_for=T0)              # replay: no new run
        state = store.job_state(job.scheduled.job_id)
        assert state.run_count == 2
        assert state.organization_attestation == job.attestation
        assert [record.trigger_id for record in state.completed_batch_triggers] == [
            job.trigger_id_for(T0), "shared-id",
        ]
        assert store.scoped_writer_epoch(job.scheduled.job_id) == 4
    assert store.writer_epoch() == 0
    assert [item.job_id for item in observe(store).jobs] == [FULFILL, WAREHOUSE]
    assert [item.attested for item in observe(store, _other_organization()).jobs] == [True, True]

    # An owner, hence a job, of one organization cannot be claimed by another one.
    intruder = build(store, _other_organization(fulfill_owner=FULFILL))[FULFILL]
    before = durable(store, FULFILL)
    with pytest.raises(ValueError, match="attestation differs"):
        intruder.run_scheduled_trigger(scheduled_for=T0)
    assert durable(store, FULFILL) == before


def test_the_snapshot_tells_absent_unattested_and_attested_checkpoints_apart(opener):
    store = opener()

    def checkpoints():
        snapshot = snapshot_organization(
            definition(), store, catalog=builtin_catalog(),
            manifests=builtin_process_manifests(), consumers=BoundaryConsumerRegistry(),
        )
        return [
            (job.job_id, job.checkpoint_present, job.attested, job.run_count)
            for component in snapshot.components for job in component.jobs
        ]

    assert checkpoints() == [(FULFILL, False, False, None), (WAREHOUSE, False, False, None)]
    plain = SimulationJob(job_id=WAREHOUSE, definition=builtin_catalog().get(
        "warehouse_management"), persistence=store, backend_factory=_backend)
    PersistentJobRunner(job=plain, owner_id="worker-plain").initialize({})
    build(store)[FULFILL].runner.initialize({})
    assert checkpoints() == [(FULFILL, True, True, 0), (WAREHOUSE, True, False, 0)]


def test_a_misbound_job_refuses_the_assembly_before_any_job_is_built(monkeypatch):
    built = []

    def record(**kwargs):
        built.append(kwargs["job_id"])
        return SimulationJob(**kwargs)

    monkeypatch.setattr(organization_jobs, "SimulationJob", record)
    with pytest.raises(ValueError, match="must use its component's process owner"):
        build(MemoryPersistence(), _misbound_last_job(definition()))
    assert built == []
    build(MemoryPersistence())
    assert built == [FULFILL, WAREHOUSE]
