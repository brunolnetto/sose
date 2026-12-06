# P496-A — owner-qualified organizational boundary runtime

**Status:** implementation slice in Draft PR; it is not the complete #496 runtime.

## Scope

This increment adds an explicit organization/component binding to a durable
boundary publication and routes the delivery through the exact admitted
component pair. It composes existing SOSE primitives; it does not introduce a
super-StateChart, organization-wide clock, second business-state owner or
distributed transaction.

A v2 scoped **BoundaryMessage** carries:

- organization ID, admitted definition fingerprint and configuration epoch;
- producer component ID and immutable process owner ID;
- consumer component ID and immutable process owner ID.

All seven values are mandatory together. Partial bindings fail closed. The
v2 deterministic message identity includes the organization, definition
fingerprint, epoch, both component identities and both owner identities, so
the same semantic occurrence in a second organization or under another owner
cannot collide with the first.

Messages created without these fields retain the existing v1 message-ID
derivation. The persistence codec also omits the new optional None fields
for v1 messages, preserving their tagged serialization shape. The v1
domain-level **BoundaryConsumerRegistry** remains available and is not silently
upgraded into organization ownership evidence.

## Admission and execution path

**OrganizationBoundaryConsumerRegistry** is built from:

1. an immutable **OrganizationDefinition**;
2. the actual **DomainCatalog** and audited process manifests;
3. the existing domain-level **BoundaryConsumerRegistry**, used only as the
   audited contract catalogue.

The constructor reruns **validate_organization_admission**. A runtime handler
must then be registered for an exact (producer_component_id,
consumer_component_id, contract_name, contract_version) edge declared by
that definition. Dispatch verifies the message fingerprint and epoch,
component IDs, domains, owners and contract edge before returning the handler.

**OrganizationBoundaryService.publish** requires typed causation:

- a **DomainEvent** whose owner, entity type, correlation and logical time agree
  with the declared producer component; or
- a previously persisted, organization-scoped boundary message whose
  destination component/owner is exactly the next message's source
  component/owner and whose organization and correlation match.

The existing **BoundaryService** still owns durable publication, deterministic
delivery identity, causal ordering, lease epochs, ACK and atomic handler/ACK
transaction. The organization facade claims by exact **message_id**; it does
not use the generic domain-wide scan to pick a message that may belong to a
different component or organization.

## Explicit non-claims / remaining P496 work

This slice proves component-bound route identity and owner-qualified source
causation, not every acceptance criterion in #496.

- ~~It does not yet instantiate **SimulationJob** objects from **ScheduledJob**,
  persist organization/component attestation on job checkpoints, or run
  independent component triggers.~~ Done in **P496-B**; see below.
- ~~It does not yet provide the canonical multi-source organization snapshot
  across StateCharts, Commands, queues, boundary protocol, physical
  reservations and job positions.~~ Provided without physical reservations;
  see "Canonical organization snapshot" below.
- It does not admit operational policy/calendar/cost references or physical
  pools; static admission intentionally remains fail-closed for those.
- Static admission still rejects multiple components from the same domain
  participating in active boundaries because the audited process-manifest
  contract catalogue remains domain-keyed. The v2 router is component/owner
  qualified after admission; it does not silently waive that existing guard.
- Generic boundary paths refuse or skip v2 messages: `BoundaryService.publish`
  refuses a v2 message without a `scoped_validator`, `claim_next` never leases
  a v2 delivery without an `organization_scope`, and `BoundaryConsumerRegistry`
  will not resolve a v2 message. Only the organization facade supplies those
  hooks; the validator runs inside the advisory-locked `boundary_transaction`.
- **Trust contract:** `scoped_validator` and `organization_scope` are hooks for
  trusted in-process code, not a security boundary. Code that calls them with a
  permissive validator or another component's scope bypasses the router, just
  as it could write through the unit of work directly. A handler is likewise
  trusted domain code. This route envelope is not a protected writer-role/key
  boundary and does not replace #545 authority hardening.
- Routing isolation (scoped publish/claim/consume, end-to-end boundary chains)
  is tested on memory, SQLite and PostgreSQL. It does not prove PostgreSQL
  multi-worker/restart equivalence, finite shared pool arbitration or #477
  physical-causal admission; those remain separate gates.

The next P496 increment must bind each declared job to its exact organization,
component and owner through durable execution evidence, then compose a
consistent derived read model without a new writable organization aggregate.
P578/#477 remain the physical execution gates; P497 remains the O2C/MRO
heterogeneous falsifier. Frozen Manufacturing/O2C/MRO v1 evidence is untouched.

**Boundary conformance and recovery (#716).** The delivery guarantee (at-least-once
delivery, exactly-once logical effect inside the consume transaction), the failure
matrix publish → claim → consume → effect → ACK and its adversarial and crash/restart
evidence on memory, SQLite and PostgreSQL are in
[organization-boundary-delivery-guarantees.md](organization-boundary-delivery-guarantees.md).

## P496-B — attested, independently triggered component jobs

`sose.composition.organization_jobs.build_attested_component_jobs` admits an
**OrganizationDefinition** (rerunning **validate_organization_admission**) and builds
one **SimulationJob** per declared **ScheduledJob**. Each job runs behind its own
job-scoped writer lease (**PersistentJobRunner**). Components are triggered
independently: no organization-wide clock, global lock or namespace-wide lease is
taken, and a takeover of one component's job fences only that job.

**Attestation.** Each job's checkpoint carries an immutable
**OrganizationJobAttestation**:

- organization ID;
- admitted definition fingerprint;
- config epoch;
- component ID;
- owner ID;
- domain.

It works as follows:

- **Written once.** It is committed when the job is first registered, through
  `PersistentJobRunner.initialize`, inside the job's fenced transaction. Every
  later write keeps it, because job state changes go through `replace`.
- **Fail closed.** A runner whose binding differs is refused. This covers an
  attested job run by a plain runner, a plain job adopted by the organization, and
  another fingerprint or epoch.
  - **Before the lease.** Once a checkpoint exists, the check runs before the lease
    is claimed, so a refused runner cannot fence out the correctly bound worker.
  - **At first registration** there is no checkpoint to check against, so both
    runners pass the preflight, and the first writer wins the identity for good.
    If a misbound runner writes first, its binding is the one recorded, and the
    correctly bound runner is refused from then on: start the correct binding
    first, or remove the misbound checkpoint deliberately. The loser is refused by
    the recheck inside the registration transaction, but its claim may already
    have fenced the winner's in-flight initialization, which resumes on retry.
    The recorded binding is never mixed; only liveness is affected.
- **Observation.** `observe_organization_jobs` reports `attested`. It fails closed
  on a checkpoint attested to another binding.
- **Storage.** The field is optional and the codec omits it when `None`, so the
  checkpoints of unbound jobs keep their tagged bytes.

**Owner rule.** A **SimulationJob** writes as Engine owner `job_id`, so a declared
job must use its component's process `owner_id` as its `job_id`. Otherwise the
attested owner would not be the owner that writes, and the job is refused.
The rule is checked for every declared job before any job is built, so one misbound
job refuses the whole assembly. `owner_id` and `job_id` stay distinct logical
namespaces in the composition contract; this equality is a constraint of the current
`SimulationJob` runtime, not an identity of the two concepts. `worker_id` names the
lease holder only and is never an organizational owner.

**Assembly conformance (#715).**
`tests/integration/sose/composition/test_component_job_assembly_conformance.py`
(memory, SQLite incremental, PostgreSQL) adds to `test_attested_component_jobs.py`:

- **Nothing persisted on refusal.** A refused assembly (unadmitted definition, a job
  that is not its component's owner, a blank `worker_id`, an invalid
  `ticks_per_trigger`) writes no job state, event or entity and moves no writer
  epoch, whether the store is fresh or already holds the organization's jobs.
  Building runners writes nothing by itself: a job's checkpoint is first written by
  `PersistentJobRunner.initialize` or its first trigger, per job, under that job's
  own lease. There is no organization-wide registration step that could be left
  half done.
- **Every attestation field binds.** A runner built from a definition that differs
  only in organization ID, definition fingerprint (including a changed
  `trigger_namespace`), config epoch, component ID or domain is refused before it
  claims the lease, and `observe_organization_jobs` refuses that definition.
- **Two organizations in one namespace** run interleaved, with the same scheduled
  slot and the same free-form trigger ID, and share no job state, lease or trigger
  record; no namespace-wide writer epoch moves. An organization that declares
  another organization's owner is refused.
- **Snapshot checkpoints.** `snapshot_organization` reports an absent checkpoint
  (`checkpoint_present=False`), a present unattested one (`attested=False`) and an
  attested one apart.

The attestation remains an identity binding written by trusted in-process code; it
is not an authorization of an external origin (#545).

**Limitations of P496-B:**

- **A definition change locks the existing jobs.** The attestation stores the
  admitted fingerprint and `config_epoch`. The fingerprint covers the whole
  definition: components, boundaries, jobs and pools. Any admitted change therefore
  makes every existing component job refuse to run, and `observe_organization_jobs`
  refuse the organization. Examples are adding an unrelated component or boundary,
  or bumping `config_epoch`. Because `job_id` must equal the owner, the identity
  cannot be reused either. The explicit migration is
  `sose.composition.organization_reattest.reattest_component_jobs` (below).
- **One job per component.** The owner rule makes `job_id` equal the component's
  owner, so a component can have at most one job. ADR-0009 allows an organization
  to own several independently scheduled jobs. The runtime cannot honour that until
  a `SimulationJob` can write as an owner other than its `job_id`.
- **Older SOSE cannot read the namespace.** Decoding an attested checkpoint needs
  `OrganizationJobAttestation`. The SQLite, PostgreSQL and DuckDB adapters reload
  the whole namespace on refresh, so a SOSE version from before P496-B fails on
  every read of a namespace that holds one.
- **Partial lease API.** `PersistentJobRunner` has no `update_config`,
  `apply_config`, `pause` or `resume`. The `SimulationJob` versions of those
  operations still check and keep the attestation.

**Not claimed by P496-B:**

- **Not authority.** The attestation is an identity binding written by trusted
  in-process code, not a protected writer-role/key boundary; persistence-level
  authority remains #545.
- ~~**Not equivalence.**~~ PostgreSQL multi-worker and restart equivalence of the
  composed run is now tested (see "Composed run equivalence on PostgreSQL").
- ~~**No trigger use.**~~ `ScheduledJob.trigger_namespace` now names each
  component's slot triggers: `AttestedComponentJob.trigger_id_for(slot)` and
  `run_scheduled_trigger(scheduled_for=slot)` use `<trigger_namespace>:scheduled:<UTC
  slot>`. The namespace is unique within the admitted definition.
  - **Single scheduling path.** It is the only scheduling path for a component job.
    The job's own `job_id`-based `run_scheduled_trigger` refuses attested jobs,
    before it claims the lease. Otherwise one slot would get two identities and run
    twice.
  - **Replays.** Replaying a completed slot returns its record. A slot left open by
    a dead worker needs `recover=True`.
  - **Namespace changes.** If a re-attested definition changes a job's
    `trigger_namespace`, its slots get new identities. A slot already run under the
    old namespace would run again if it is replayed.

### Re-attesting jobs after a definition change (#496, N1)

`reattest_component_jobs(new_definition, persistence, expected_previous=(fingerprint,
config_epoch), ...)` is an explicit compare-and-swap that moves the declared jobs to
a new admitted definition.

1. **Admission.** It admits the new definition.
2. **Checks every declared job before writing anything.** A job is refused when:
   - its checkpoint is plain (never attested);
   - its component's identity changed: organization, component, owner or domain;
   - its recorded fingerprint and epoch are not exactly `expected_previous`;
   - an occurrence is in flight.

   A refusal at this stage writes nothing for any job and moves no epoch.
3. **Rewrite.** It swaps each job's attestation, one job at a time, under that
   job's own scoped lease. It refuses a job that changed after planning, checking
   once before the claim and again inside the fenced transaction. `job_id`, run
   counts and history are kept.

**The rewrite is per job, not atomic across jobs.** If it fails for one job (the job
changed after planning, a lease conflict, a database error), the jobs before it stay
re-attested and the rest keep the old binding. `observe_organization_jobs` then
refuses the organization under either definition. The recovery is to **run the same
call again**: re-attested jobs report `already_current` and the rest are moved.

**Result.** It returns one report per job: `reattested`, `already_current` (running it
again is a no-op) or `absent` (declared but never registered; it registers fresh
under the new definition).

**Operational notes:**
- Claiming the lease fences a worker still running the job under the old binding.
  That worker is then refused and must be rebuilt from the new definition.
- **Jobs the new definition no longer declares** keep their old attestation. A worker
  built from the old definition can still run them; stop them explicitly.
  `observe_organization_jobs` for the new definition does not see them.
- **What the identity rule allows.** Organization, component, owner and domain must
  stay the same; changing any of them is a different migration. `process_version`
  and `statechart_types` may change. Admission checks them against the deployed
  manifests, but re-attestation does not migrate or validate persisted StateChart
  or Engine state across such a change.
- **One previous definition per call.** `expected_previous` is a single
  (fingerprint, epoch). If jobs are split across two old definitions A and B, move
  A to B first (B's jobs report `already_current`), then B to the new one. That
  needs definition B.
- It is a library operation; there is no CLI command yet.

## Canonical organization snapshot

`sose.composition.organization_snapshot.snapshot_organization(definition, persistence,
...)` admits the definition. It then projects **one coherent** `read_snapshot()` view
of the namespace onto the admitted components. PostgreSQL takes it in a
`REPEATABLE READ, READ ONLY` transaction; the file adapters re-read their store. It
writes nothing.

**Per component (owner):**

- **Machines.** Entities carry no owner, so a machine is attributed to the owner
  whose transition events (`entity.state_transition`) moved it. Its state is the
  `to_state` of that owner's last transition, and it must equal the stored entity
  state. The snapshot fails closed in three cases:
  - **any** transition of the machine belongs to another owner, for example another
    organization in the same namespace, even if it restores the state;
  - an owner of this organization moves a StateChart type of another component,
    whether or not that machine is attributed;
  - the stored state contradicts the last transition. Entities of the components'
  types that none of the organization's owners transitioned (for example, seeded and
  never moved) are listed once as `unattributed_machines`, because there is no owner
  evidence for them.
- **Events and work.**
  - The owner's transition event ids, in commit order.
  - Its scheduled work, with the pending commands that work names (a work item naming
    a missing command fails closed).
- **Jobs.** The declared jobs' checkpoints, including `attested` (P496-B).

**For the organization:**

- **Boundary messages.** Its owner-qualified (v2) boundary messages, with delivery
  statuses and consumption. Each message carries the definition fingerprint it was
  published under.
- **Digest.** A SHA-256 digest over the canonical JSON of everything above. Tests
  check that the same durable workload gives an identical snapshot, and so an
  identical digest, on memory, SQLite incremental and PostgreSQL, and after a
  restart.

**Not included:**

- resource records without an owner (a standalone job's queue), or stamped with an
  owner outside this organization. They are not counted as any component's use and
  do not change the digest;
- physical pools, unless `physical_ledger=True` (PostgreSQL ledger only);
- operational policy/calendar/cost references;
- any authority claim (#545). The snapshot is a projection: it grants no resource,
  authorizes no transition and is not proof of an external authorization.

**Refused:**
- components that share one `owner_id`; admission allows it, but owner-qualified
  attribution needs distinct owners;
- jobs whose entities live in a domain warehouse rather than the namespace. Their
  transitioned machines have no stored state here, so the snapshot fails closed.

**What it is not:** an atomic cut across *separate* namespaces or databases.

### Snapshot conformance (#717)

Each field and its durable source, all read from the one `read_snapshot()` view:

| Field | Source | Attribution | Absent or not attributable |
| --- | --- | --- | --- |
| `machines` | `entity.state_transition` events and stored entities | the single admitted owner that moved the machine, of a type its component declares | `unattributed_machines` (seeded, or moved only by an owner outside the organization) |
| `transition_event_ids` | the owner's transition events, commit order | event `owner_id` and `entity_type` | not listed |
| `scheduled_work_ids`, `pending_commands` | the owner's `ScheduledWork` and the commands it names | `ScheduledWork.owner_id` | a work item naming a missing command fails closed |
| `jobs` | the declared jobs' checkpoints | the declared component; `attested` only for this exact binding | `checkpoint_present=False`, every observed field `None` |
| `resource_queue` | demands, reservations, release intents | the stamped `owner_id` | ownerless or foreign records are left out |
| `boundary` | v2 boundary messages, deliveries, consumptions | `organization_id` of the message | another organization's messages are left out |
| `physical_pools` | PostgreSQL resource ledger | admitted pool refs | only with `physical_ledger=True` |

The snapshot **fails closed** when a machine has transitions by two owners, when an
owner of the organization moves a type its component does not declare, when the
stored state contradicts the last transition, when an attributed transition's
`event_id` names more than one event in the view (SQLite and memory accept a
repeated id on write; PostgreSQL refuses it), when a checkpoint is attested to
another binding or names another domain, and when a work item names a missing
command.

**Release intent.** A `release_intent` record is a durable request to release, not a
release. While it is pending, the reservation it targets is still listed; both
leave the snapshot only when the release is finalized.

**Read-only.** All reads go through the coherent view; no write transaction is
opened and no durable family changes. The result is an immutable value.

**Digest.** SHA-256 over canonical JSON (sorted keys, compact separators, UTF-8) of
every field except `digest`. `resource_queue` and `physical_pools` enter only when
nonempty, so snapshots without them keep their earlier digest.

**Temporal scope.** The snapshot is one coherent read of one store
(`REPEATABLE READ, READ ONLY` on PostgreSQL; one read transaction on SQLite
incremental; the current committed state on memory). Each component keeps its own logical clock, and the snapshot orders
nothing across components. It is not a global consistent snapshot of the
components' clocks.

Evidence: `tests/integration/sose/composition/test_organization_snapshot.py` and
`test_organization_snapshot_conformance.py`, on memory, SQLite incremental and
PostgreSQL.

## Composed run equivalence on PostgreSQL

`tests/integration/sose/composition/test_organization_postgres_equivalence.py`
compares every PostgreSQL run below with a reference: the composed run on memory,
two components, four triggers each. It uses two oracles:

- **The canonical snapshot.** Every chart of both domains is declared, so it
  attributes all 28 transitions of the run. It covers machines, transition events,
  work, jobs with `attested`, boundary records and the digest.
- **The durable state of these families.** Events per owner, entities with
  version and attributes, resource demands, reservations and release intents,
  simulation positions, scheduled work, and the full job checkpoints, including
  their batch fields. Commands (beyond the snapshot's pending commands), scenario
  states, committed ticks and domain deliveries are not compared yet.

- **Concurrent OS workers.** Each component runs in its own spawned process, at the
  same time, under its own job-scoped lease.
- **A worker killed during a trigger.** The fulfillment process exits (`os._exit`)
  after the 1st, 12th or 24th committed transaction of its third trigger, while the
  warehouse process keeps running. The test separates two stages:
  - **Tick open** (1st and 12th commit): the occurrence is open. At the 1st
    commit only the batch claim has committed; at the 12th the child tick is in
    its reconcile phase, with `next_tick` already advanced. A replacement without
    explicit recovery is refused (a dedicated exit code asserts the reason) and
    commits no job progress, though its lease claim moves the epoch. A
    replacement with `recover=True` resumes the occurrence.
  - **Batch closing** (24th commit): the tick has completed and must not run again.
    Only the batch is left open, and a plain replacement closes it.

**Bug found.** The complete durable-state oracle found that a batch recovered
after its worker died during a child tick recorded a wrong start (fixed; see the
CHANGELOG). The snapshot alone did not see it.

**Not covered:**
- killing at every commit;
- network partitions or a PostgreSQL restart; those are the chaos gates;
- physical resource pools (#477).


## Multi-organization isolation and rebuild on SQLite and PostgreSQL (#718)

`tests/integration/sose/composition/test_organization_multiorg_equivalence.py`
extends the equivalence above to several organizations. Each organization is
compared with its own reference run, alone on memory. Two oracles are used:

- **Canonical snapshot**, including its digest.
- **Full durable families.** A namespace must hold exactly the union of the reference
  runs of the organizations it hosts. No record may be missing, duplicated,
  rewritten or attributed to another owner. Each owner's correlation and causation
  identities must be disjoint from those of every other owner.

The test IDs name the adapter, the layout and the crash point. The workload is
deterministic and has no random seed. Each job runs in its own worker.

**Layouts:**

- **One namespace, disjoint domains.** Organization A declares only fulfillment;
  organization B declares only warehouse management.
- **Two namespaces of one database, same domains.** Organizations C and D each
  declare both components.

### What both adapters support

| Scenario | Memory | SQLite incremental | PostgreSQL |
| --- | --- | --- | --- |
| A/B and C/D interleaved trigger by trigger in one process | yes | yes | yes |
| Rebuild: a reopened store gives the same snapshot, digest and causal DAG | trivially (same object) | yes | yes |
| Concurrent OS workers, one per job, across organizations | not applicable | yes | yes |
| A worker of one organization killed after 1, 12 or all but one commit of a trigger; the other organization untouched; replacement refused without `recover`; recovered run equals the reference | not applicable | yes | yes |
| Two workers racing for one job next to another organization's worker: each loser is fenced (dedicated exit code) or refused; a finisher reaches the reference; no occurrence runs twice | not applicable | yes | yes |
| A worker killed with a resource demand pending; another owner's worker runs; the demand stays pending until its owner recovers | not applicable | yes | yes |
| Boundary messages of two organizations in one namespace: distinct identities, no cross-claim or cross-causation, lease expiry and reclaim fence only the stale holder, same snapshot after reopen | yes | yes | yes |

**Commit counts differ.** A fulfillment trigger commits one transaction less on
SQLite than on PostgreSQL, because the SQLite scoped lease claim is not a
`transaction()`. The "batch closing" crash point is therefore relative: all but the
last commit.

**Bug found and fixed.** The racing-workers test found that
`DurableResourceManager.rebuild_backend` committed the grant of **any** pending
demand in the namespace. A job of another owner could do it, including a job of
another organization. The grant was then committed by that job, at that job's
logical clock (for example the warehouse origin, 2026-01-01). The owner's recovery
then failed: it could not schedule the work from that instant.

An owned manager (an organization-attested job) now still restores another owner's
demand in the ephemeral queue, so the demand keeps its place and its capacity. Only
the demand's owner commits its grant.

**Second bug, same cause.** A repeated run of the crash test failed once on SQLite
(1 run in 60). There, a job of one owner, during its rebuild, finalized another
owner's release intent while that owner was finalizing it live. SQLite has no release
guard, so the rebuild cannot tell a live release from an interrupted one; the live
owner then failed with "resource release intent changed". An owned manager now
finalizes only its own interrupted release intents. Another owner's intent and its
reservation stay as they are until that owner rebuilds; a pending intent is not a
release.

The following behavior is unchanged:

- unowned managers (standalone jobs);
- ownerless demands and intents;
- reservations, which every rebuild restores as held capacity.

`tests/unit/sose/core/test_resource_owner_grants.py` pins both rules in-process.

### Out of contract, made explicit

- **Same domain in one namespace.** Two organizations that run the same domain
  must not share a namespace. Domain seed identities are not organization-qualified,
  so the two organizations alias the same entities and each moves the other's
  machines. The snapshot refuses both organizations ("transitioned by two owners"),
  so the leak is never reported as an isolated state. Use one namespace per
  organization, or organizations with disjoint domains. Organization-qualified
  domain identities are a runtime change and are not part of this issue.
- **Shared resource ledger.** Resource definitions and capacity are per namespace,
  so organizations that share a namespace also share capacity. With the fixes above,
  a dead owner's pending demand, or its unfinished release, holds its queue place or
  capacity until that owner recovers.
- **Not covered:**
  - killing at every commit (only 1, 12 and all but one; a one-off manual sweep of
    every commit recovered for triggers 0 to 3 on SQLite and trigger 0 on PostgreSQL,
    but it is not a test);
  - network partitions and database restarts;
  - boundary delivery driven by component jobs. Boundary messages are tested
    through the facade only, because the jobs publish none.
