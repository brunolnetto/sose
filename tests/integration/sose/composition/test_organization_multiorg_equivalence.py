"""#718 (#496.4): multi-organization isolation and rebuild on SQLite and PostgreSQL.

Complements, without repeating:

- ``test_organization_postgres_equivalence``: one organization, concurrent OS workers
  and a worker killed mid-trigger, PostgreSQL only;
- ``test_organization_snapshot``: one organization's digest across adapters/restart;
- ``test_component_job_assembly_conformance``: two organizations in one namespace
  share no job state, lease or trigger record (job records only, no snapshot);
- ``test_organization_boundary_backends``: one organization's boundary routing.

What this file adds, each against an independent per-organization reference run on
memory (canonical snapshot with digest + the full durable families):

- organizations A and B interleaved in one namespace (disjoint domains) and C and D
  in separate namespaces of one database (same domains): no entity, event, job,
  causal chain or simulation position of one organization appears in the other;
- the same, run by concurrent OS workers (one per job) on SQLite and PostgreSQL;
- a worker of one organization killed after a partial commit while the other keeps
  running: the other is untouched, the replacement is refused without explicit
  recovery and the recovered run equals the reference (no tick runs twice);
- a reopened store (rebuild) gives the same snapshot, digest and causal DAG;
- two organizations' boundary messages in one namespace: same occurrence, distinct
  identities, no cross-claim, lease expiry and reclaim fence only the stale holder;
- out of contract, made explicit: two organizations running the same domain in ONE
  namespace alias that domain's entity identities; the snapshot refuses both
  organizations instead of reporting an isolated state.

Test IDs carry the adapter, the layout (namespaces) and the crash point; the
workload is deterministic (no random seed) and each job runs in its own worker.
"""
from __future__ import annotations

import os
import re
from dataclasses import replace
from datetime import timedelta
from multiprocessing import get_context
from uuid import uuid4

import pytest

from sose.composition.boundary import DeliveryStatus, StaleBoundaryClaimError
from sose.composition.model import BoundaryMessage
from sose.composition.organization import ProcessComponent
from sose.composition.organization_runtime import OrganizationBoundaryService
from sose.composition.organization_snapshot import snapshot_organization
from sose.core.events import DomainEvent
from sose.persistence.memory import MemoryPersistence
from tests.integration.sose.composition import test_organization_boundary_backends as p496a
from tests.support import multi_organization_workers as multi
from tests.support import organization_workers as org

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
needs_postgres = pytest.mark.skipif(not DSN, reason="SOSE_TEST_POSTGRES_DSN required")

# Disjoint domains: A runs only fulfillment, B only warehouse management.
A = multi.definition("a", ("fulfillment",))
B = multi.definition("b", ("warehouse",))
# Same domains: C and D both run both components (only in separate namespaces).
C = multi.definition("c")
D = multi.definition("d")
# Layout: the organizations of each namespace.
LAYOUTS = {
    "one-namespace-disjoint-domains": ((A, B),),
    "two-namespaces-same-domains": ((C,), (D,)),
}


def _sorted(records):
    return sorted(records, key=repr)


def _normalized(state):
    """Order across organizations is commit order, not semantics; records are kept whole."""
    return {key: value if key in {"events_by_owner", "simulation_positions"} else _sorted(value)
            for key, value in state.items()}


def _merged(states):
    merged = {}
    for state in states:
        for key, value in state.items():
            if isinstance(value, dict):
                assert not set(value) & set(merged.get(key, {})), f"{key} overlaps"
                merged[key] = {**merged.get(key, {}), **value}
            else:
                merged[key] = [*merged.get(key, []), *value]
    return _normalized(merged)


_REFERENCES: dict = {}


def _reference(spec):
    """The organization run alone on memory: snapshot and durable state."""
    if spec.organization_id not in _REFERENCES:
        store = MemoryPersistence()
        multi.run_interleaved(store, [spec])
        _REFERENCES[spec.organization_id] = (
            multi.snapshot(spec, store), multi.durable_state(store, multi.owners(spec)),
        )
    return _REFERENCES[spec.organization_id]


def _causal_chains(state):
    """Per owner: the correlation and causation identities its events hang from."""
    return {owner: ({event.correlation_id for event in events},
                    {event.causation_id for event in events})
            for owner, events in state["events_by_owner"].items()}


def _assert_namespace_matches_references(store, specs):
    owners = [owner for spec in specs for owner in multi.owners(spec)]
    state = multi.durable_state(store, owners)
    for spec in specs:
        reference_snapshot, _ = _reference(spec)
        assert multi.snapshot(spec, store) == reference_snapshot
    # The namespace holds exactly the union of the solo runs: nothing written by one
    # organization is missing, duplicated, rewritten or attributed to the other.
    assert _normalized(state) == _merged(_reference(spec)[1] for spec in specs)
    assert set(state["events_by_owner"]) == set(owners)
    chains = _causal_chains(state)
    for left in owners:
        for right in owners:
            if left != right:
                assert not chains[left][0] & chains[right][0], "shared correlation"
                assert not chains[left][1] & chains[right][1], "shared causation"


@pytest.fixture(params=["memory", "sqlite", pytest.param("postgres", marks=needs_postgres)])
def namespaces(request, tmp_path):
    """Return open(index): a fresh handle on namespace ``index`` of ONE database."""
    opened, memory = [], {}
    run = uuid4().hex[:10]

    def open_namespace(index=0):
        if request.param == "memory":
            return memory.setdefault(index, MemoryPersistence())
        location = ("sqlite", str(tmp_path / "orgs.sqlite3"), f"orgs_{run}_{index}")
        if request.param == "postgres":
            location = ("postgres", DSN, f"orgs_{run}_{index}")
        handle = multi.open_store(location)
        opened.append(handle)
        return handle

    open_namespace.adapter = request.param
    yield open_namespace
    for handle in opened:
        handle.close()


@pytest.mark.parametrize("layout", LAYOUTS)
def test_interleaved_organizations_match_their_solo_references(namespaces, layout):
    groups = LAYOUTS[layout]
    every = [spec for group in groups for spec in group]
    stores = [namespaces(index) for index in range(len(groups))]
    # One trigger of every job of every organization at a time, across namespaces.
    runners = [(stores[index], multi.runner(stores[index], spec, job_id, "worker"))
               for index, group in enumerate(groups) for spec in group
               for job_id in multi.owners(spec)]
    for _, component in runners:
        component.initialize({})
    for trigger in range(org.TRIGGERS):
        for _, component in runners:
            component.run_trigger(trigger_id=org.trigger_id(component.job.job_id, trigger),
                                  triggered_at=org.T0)
    for store, group in zip(stores, groups, strict=True):
        _assert_namespace_matches_references(store, group)
    assert len({spec.organization_id for spec in every}) == len(every)


@pytest.mark.parametrize("layout", LAYOUTS)
def test_a_rebuilt_store_has_the_same_snapshot_digest_and_causal_dag(namespaces, layout):
    groups = LAYOUTS[layout]
    before = {}
    for index, group in enumerate(groups):
        store = namespaces(index)
        multi.run_interleaved(store, group)
        owners = [owner for spec in group for owner in multi.owners(spec)]
        before[index] = ({spec.organization_id: multi.snapshot(spec, store) for spec in group},
                         multi.durable_state(store, owners))
        if namespaces.adapter != "memory":   # memory: the "reopened" store is the same one
            store.close()
    for index, group in enumerate(groups):
        reopened = namespaces(index)
        owners = [owner for spec in group for owner in multi.owners(spec)]
        snapshots, state = before[index]
        for spec in group:
            rebuilt = multi.snapshot(spec, reopened)
            assert rebuilt == snapshots[spec.organization_id]
            assert rebuilt.digest == _reference(spec)[0].digest
        # Events are compared whole: identity, causation, correlation, tick, payload.
        assert multi.durable_state(reopened, owners) == state
        _assert_namespace_matches_references(reopened, group)


def test_same_domain_organizations_in_one_namespace_are_refused_not_reported(namespaces):
    """Out of contract: domain entity identities are not organization-qualified.

    C and D both run warehouse_fulfillment and warehouse_management. Their seeded
    entity identities coincide, so in one namespace each moves the other's machines.
    The snapshot must refuse both organizations rather than report isolated states.
    """
    store = namespaces()
    multi.run_interleaved(store, [C, D])
    for spec in (C, D):
        with pytest.raises(ValueError, match="transitioned by two owners"):
            multi.snapshot(spec, store)


# --- concurrent OS workers --------------------------------------------------------

def _location(adapter, tmp_path, namespace):
    if adapter == "sqlite":
        return ("sqlite", str(tmp_path / "workers.sqlite3"), namespace)
    return ("postgres", DSN, namespace)


def _spawn(location, spec, job_id, worker, **kwargs):
    components = tuple(component.component_id for component in spec.components)
    name = spec.organization_id.removeprefix("org:")
    process = get_context("spawn").Process(
        target=multi.component_worker,
        args=(location, name, components, job_id, worker), kwargs=kwargs,
    )
    process.start()
    return process


def _join(*processes):
    for process in processes:
        process.join(timeout=180)
        if process.is_alive():
            process.kill()
            process.join()
            pytest.fail("component worker hung")


ADAPTERS = ["sqlite", pytest.param("postgres", marks=needs_postgres)]


def _layout_locations(adapter, tmp_path, layout):
    run = uuid4().hex[:10]
    return [_location(adapter, tmp_path, f"orgw_{run}_{index}")
            for index in range(len(LAYOUTS[layout]))]


def _check(locations, layout):
    for location, group in zip(locations, LAYOUTS[layout], strict=True):
        with multi.open_store(location) as store:
            _assert_namespace_matches_references(store, group)


@pytest.mark.parametrize("layout", LAYOUTS)
@pytest.mark.parametrize("adapter", ADAPTERS)
def test_concurrent_workers_of_two_organizations_match_their_references(
    adapter, layout, tmp_path,
):
    locations = _layout_locations(adapter, tmp_path, layout)
    workers = [
        _spawn(location, spec, job_id, f"worker-{job_id}")
        for location, group in zip(locations, LAYOUTS[layout], strict=True)
        for spec in group for job_id in multi.owners(spec)
    ]
    _join(*workers)
    assert [worker.exitcode for worker in workers] == [0] * len(workers)
    _check(locations, layout)


def _job_states(location, job_ids):
    with multi.open_store(location) as store:
        return {job_id: store.job_state(job_id) for job_id in job_ids}


# The crashed job is the first organization's fulfillment. Its trigger 2 commits 25
# transactions on PostgreSQL and 24 on SQLite (whose scoped lease claim is not a
# ``transaction()``); its single tick completes before the last few, which close the
# batch. "batch-closing" kills it right before the last commit.
TRIGGER_2_COMMITS = {"sqlite": 24, "postgres": 25}


@pytest.mark.parametrize("crash_point, stage", [
    ("1", "tick-open"), ("12", "tick-open"), ("last-1", "batch-closing"),
])
@pytest.mark.parametrize("layout", LAYOUTS)
@pytest.mark.parametrize("adapter", ADAPTERS)
def test_a_crash_in_one_organization_is_recovered_without_touching_the_other(
    adapter, layout, crash_point, stage, tmp_path,
):
    crash_commits = (TRIGGER_2_COMMITS[adapter] - 1 if crash_point == "last-1"
                     else int(crash_point))
    locations = _layout_locations(adapter, tmp_path, layout)
    groups = LAYOUTS[layout]
    victim_spec = groups[0][0]
    victim = multi.owner(victim_spec.organization_id.removeprefix("org:"), "fulfillment")
    victim_location = locations[0]
    workers = []
    for location, group in zip(locations, groups, strict=True):
        for spec in group:
            for job_id in multi.owners(spec):
                crash = ({"crash_trigger": 2, "crash_commits": crash_commits}
                         if job_id == victim else {})
                workers.append((job_id, _spawn(location, spec, job_id, f"w-{job_id}", **crash)))
    _join(*(process for _, process in workers))
    assert {job_id: process.exitcode for job_id, process in workers} == {
        job_id: org.CRASH_EXIT if job_id == victim else 0 for job_id, _ in workers
    }

    # Every other organization already equals its reference: the crash leaked nowhere.
    for location, group in zip(locations, groups, strict=True):
        for spec in group:
            if spec is victim_spec:
                continue
            with multi.open_store(location) as store:
                assert multi.snapshot(spec, store) == _reference(spec)[0]

    interrupted = _job_states(victim_location, [victim])[victim]
    open_ids = (interrupted.active_trigger_id, interrupted.active_batch_trigger_id)
    if stage == "tick-open":
        assert interrupted.run_count == 2
        assert org.trigger_id(victim, 2) in open_ids
        refused = _spawn(victim_location, victim_spec, victim, "w-refused")
        _join(refused)
        assert refused.exitcode == org.REFUSED_EXIT
        assert _job_states(victim_location, [victim])[victim] == interrupted
        recovery = {"recover_trigger": 2}
    else:
        # The tick completed and must not run again; only the batch is left open.
        assert interrupted.run_count == 3
        assert open_ids == (None, org.trigger_id(victim, 2))
        recovery = {}

    replacement = _spawn(victim_location, victim_spec, victim, "w-replacement", **recovery)
    _join(replacement)
    assert replacement.exitcode == 0
    _check(locations, layout)
    assert _job_states(victim_location, [victim])[victim].run_count == org.TRIGGERS



@pytest.mark.parametrize("adapter", ADAPTERS)
def test_another_owner_never_grants_a_dead_workers_pending_demand(adapter, tmp_path):
    """Found by the racing-workers test: a rebuild granted another owner's demand.

    A's worker dies right after its first resource demand commits. B's worker, in
    the same namespace, rebuilds the namespace's resource ledger on every tick. It
    must not grant A's demand: the grant would be committed by B, at B's logical
    clock (2026-01-01, the warehouse origin), and A's recovery could not schedule the
    pick from that instant. A's own recovered worker grants it, at A's clock.
    """
    [location] = _layout_locations(adapter, tmp_path, "one-namespace-disjoint-domains")
    victim, other = multi.owner("a", "fulfillment"), multi.owner("b", "warehouse")
    crashed = _spawn(location, A, victim, "w-a", crash_trigger=0,
                     crash_on_pending_demand=True)
    _join(crashed)
    assert crashed.exitcode == org.CRASH_EXIT
    with multi.open_store(location) as store:
        [pending] = store.resource_demands()
        assert pending.owner_id == victim and store.resource_reservations() == ()

    b_worker = _spawn(location, B, other, "w-b")
    _join(b_worker)
    assert b_worker.exitcode == 0
    with multi.open_store(location) as store:
        assert store.resource_demands() == (pending,)
        assert store.resource_reservations() == ()
        assert multi.snapshot(B, store) == _reference(B)[0]

    recovered = _spawn(location, A, victim, "w-a2", recover_trigger=0)
    _join(recovered)
    assert recovered.exitcode == 0
    _check([location], "one-namespace-disjoint-domains")


# --- boundary messages of two organizations in one namespace -----------------------

B_OWNERS = {"fulfillment": "b:fulfillment", "warehouse": "b:warehouse",
            "logistics": "b:logistics"}


def _boundary_definitions():
    first = p496a._definition()
    second = replace(
        first, organization_id="organization:backend-test-b",
        components=tuple(
            ProcessComponent(component.component_id, component.domain,
                             B_OWNERS[component.component_id], component.statechart_types)
            for component in first.components
        ),
    )
    return first, second


def _request(definition, owners, cause):
    return BoundaryMessage.create(
        contract_name=p496a.REQUEST, contract_version=1,
        source_domain="warehouse_fulfillment", source_identity="order:42",
        destination_domain="warehouse_management", occurrence_key="request",
        correlation_id="flow:42", causation_id=cause, causation_kind="event",
        produced_at=p496a.NOW, payload={"order_id": "42", "step": "request"},
        organization_id=definition.organization_id,
        definition_fingerprint=definition.fingerprint(),
        config_epoch=definition.config_epoch,
        source_component_id="fulfillment", source_owner_id=owners["fulfillment"],
        destination_component_id="warehouse", destination_owner_id=owners["warehouse"],
    )


def _boundary_snapshot(definition, store):
    return snapshot_organization(
        definition, store, catalog=p496a._catalog(), manifests=p496a._manifests(),
        consumers=p496a._domain_contracts(),
    )


def test_boundary_messages_of_two_organizations_lease_and_reclaim_independently(namespaces):
    store = namespaces()
    first, second = _boundary_definitions()
    a_service = OrganizationBoundaryService(store, p496a._router(first))
    b_service = OrganizationBoundaryService(store, p496a._router(second))
    p496a._seed_source_event(store)
    with store.transaction() as uow:
        uow.append_event(DomainEvent(
            event_id="event:b:fulfillment:42", name="fulfillment.reservation_requested",
            entity_type="warehouse_fulfillment_order", entity_id="42",
            occurred_at=p496a.NOW, correlation_id="flow:42", owner_id=B_OWNERS["fulfillment"],
        ))
    # The same semantic occurrence (contract, key, correlation) in two organizations.
    a_request = _request(first, p496a._OWNERS, "event:fulfillment:42")
    b_request = _request(second, B_OWNERS, "event:b:fulfillment:42")
    assert a_request.message_id != b_request.message_id
    a_service.publish(a_request)
    b_service.publish(b_request)
    # Neither organization can claim, nor cause from, the other's message or event.
    with pytest.raises(ValueError, match="different organization definition"):
        a_service.claim(message_id=b_request.message_id, owner_id="worker:a",
                        now=p496a.NOW, lease_duration=timedelta(seconds=30))
    with pytest.raises(PermissionError):
        b_service.publish(_request(second, B_OWNERS, "event:fulfillment:42"))

    lease = timedelta(seconds=30)
    start = p496a.NOW + timedelta(seconds=1)
    held = a_service.claim(message_id=a_request.message_id, owner_id="worker:a1",
                           now=start, lease_duration=lease)
    assert held is not None
    # A's live lease blocks a second A worker, and blocks nothing in B.
    assert a_service.claim(message_id=a_request.message_id, owner_id="worker:a2",
                           now=start + timedelta(seconds=10), lease_duration=lease) is None
    b_receipt = p496a._claim_and_consume(b_service, b_request, start + timedelta(seconds=10))
    # After expiry another worker reclaims A's delivery; the stale holder is fenced.
    expired = start + lease + timedelta(seconds=1)
    reclaimed = a_service.claim(message_id=a_request.message_id, owner_id="worker:a2",
                                now=expired, lease_duration=lease)
    assert reclaimed is not None and reclaimed.epoch > held.epoch
    with pytest.raises(StaleBoundaryClaimError):
        a_service.consume(lease=held, now=expired + timedelta(seconds=1))
    a_receipt = a_service.consume(lease=reclaimed, now=expired + timedelta(seconds=1))
    assert (a_receipt.consumer_effect_id, b_receipt.consumer_effect_id) == (
        f"{p496a.REQUEST}:request", f"{p496a.REQUEST}:request",
    )
    assert a_service.publish(a_request).status is DeliveryStatus.CONSUMED

    snapshots = {}
    for definition, message in ((first, a_request), (second, b_request)):
        result = _boundary_snapshot(definition, store)
        assert [(r.message_id, r.consumed) for r in result.boundary] == [
            (message.message_id, True),
        ]
        snapshots[definition.organization_id] = result
    assert snapshots[first.organization_id].digest != snapshots[second.organization_id].digest
    if namespaces.adapter != "memory":
        store.close()
        reopened = namespaces()
        for definition in (first, second):
            assert _boundary_snapshot(definition, reopened) == snapshots[
                definition.organization_id
            ]


@pytest.mark.parametrize("adapter", ADAPTERS)
def test_two_workers_racing_for_one_job_never_run_an_occurrence_twice(adapter, tmp_path):
    """Writer lease/fencing under a real race, next to another organization's worker.

    Two OS workers run the same job of A at once; B's worker runs alongside. A
    loser is fenced (any write after a takeover is refused) or refused an occurrence
    the winner left open; it never commits a second execution of a tick. A finishing
    worker, with explicit recovery only for an occurrence actually left open, must
    reach A's reference state exactly.
    """
    [location] = _layout_locations(adapter, tmp_path, "one-namespace-disjoint-domains")
    victim = multi.owner("a", "fulfillment")
    racers = [_spawn(location, A, victim, f"racer-{index}") for index in range(2)]
    other = _spawn(location, B, multi.owner("b", "warehouse"), "w-b")
    _join(*racers, other)
    assert other.exitcode == 0
    # Each racer completes, is fenced by the other's takeover, or is refused an
    # occurrence the other left open; no other outcome is accepted.
    assert {racer.exitcode for racer in racers} <= {0, multi.FENCED_EXIT, org.REFUSED_EXIT}
    state = _job_states(location, [victim])[victim]
    # An open occurrence is "<job>:trigger-<n>" (batch) or "<job>:trigger-<n>:tick:<k>".
    open_trigger = state.active_batch_trigger_id or state.active_trigger_id
    recovery = {}
    if open_trigger is not None:
        index = int(re.search(r":trigger-(\d+)", open_trigger).group(1))
        recovery = {"recover_trigger": index}
    finisher = _spawn(location, A, victim, "w-finisher", **recovery)
    _join(finisher)
    assert finisher.exitcode == 0, (location, [r.exitcode for r in racers], state)
    _check([location], "one-namespace-disjoint-domains")
    assert _job_states(location, [victim])[victim].run_count == org.TRIGGERS
