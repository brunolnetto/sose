# Audit, CAPA and Complaints Domain Specification

## Status

**Executable reference domain (v1.0), admitted by `metric_domain_catalog`, not by
`builtin_catalog`.**

- **Issue:** #738 (child of #711; derivation plan #704)
- **Version:** 1.0. Renaming a state, event or entity, changing a cardinality or
  removing an invariant is a new major version. Adding a term, an invariant or an
  ambiguity is a minor version.
- **Code:** `src/sose/examples/audit_capa_complaints/`
- **Related:** [metric catalog derivation plan](../../architecture/metric-catalog-derivation.md),
  [ADR-0012](../../architecture/decisions/adr-0012-seeded-domain-workload-generation.md)
  (workload mode), [exogenous input contract](../../architecture/exogenous-input-contract.md),
  [Manufacturing](../manufacturing/specification.md), [ITSM](../itsm/specification.md),
  [metric derivations](metrics.md).

The builtin catalog is pinned domain-for-domain by the canonical byte-identity
baseline of #702 (`tests/fixtures/canonical_byte_identity/baseline.json`), which only a
reviewed decision may regenerate. This domain is therefore admitted by the explicit
registry `sose.examples.catalog.metric_domain_catalog()` and runs through the same
`DomainDefinition` and `SimulationJob` APIs as the builtin domains. No builtin domain,
fixture or baseline changes.

## 1. Purpose and scope

The domain models how a quality management system detects and corrects problems: by
auditing itself and by listening to its customers. It is the causal source of three
`quality.*` metrics of the derivation plan: every count, date and share a metric reads
is a recorded transition or a recorded attribute.

Two intakes feed one corrective loop. An **internal audit** examines a sample of
requirements and raises **findings**; a finding graded a **nonconformity** opens a
**CAPA** (corrective and preventive action). A **customer complaint** is screened,
investigated by a quality engineer and, when upheld, either corrected on the spot or
escalated to a CAPA. A CAPA is investigated for its root cause, planned, implemented
and verified for effectiveness; a failed check sends it back to implementation. The
CAPA closes only when a check confirms it worked, and only then are the finding or the
complaint behind it closed.

Inside the domain: the audit programme, fieldwork, findings and their grading, the
auditee's dispute of a nonconformity, complaint screening (duplicates), investigation,
the finite pool of quality engineers, CAPA root cause, plan, implementation,
effectiveness verification, cancellation and closure.

Outside the domain:

- the products, deliveries and units shipped. The complaint rate needs a delivery
  volume, which this domain takes as an exogenous, assumed input
  (`delivered_units_per_day`) and never simulates;
- the cost of a nonconformity or a complaint (`quality.cost_of_poor_quality` is a
  Manufacturing metric);
- external certification audits, regulators, supplier audits and field recalls;
- the shop-floor defects themselves (Manufacturing): a finding or a complaint is the
  observation, not the defect.

## 2. Operational story

On day 1 the lead auditor opens a two-day audit of supplier quality and samples twenty
requirements. The supplier-evaluation clause has no evidence at all (a major
nonconformity); the next day the calibration records turn out incomplete (a minor one)
and the record-retention practice earns an observation. At the report on day 3 two
CAPAs open, due in twelve and twenty days. Both plans are approved three days later,
implemented within four days and checked three days after that; both checks fail and
the actions are reworked. Both pass on day 20: the minor one was on time, the major
one five days late, so the audit closes on day 20. A one-day production-floor audit on
day 5 raises a minor nonconformity that the auditee disputes; two days after the
report it is withdrawn and its CAPA cancelled. A document-control audit finds nothing
and closes at its report; a design-controls audit is cancelled for a change of scope.

Meanwhile customers complain. Two complaints arrive on day 2, are screened the next
day and investigated by the two engineers for two days: one valve leak is upheld and
escalated to a CAPA, the other rejected (no defect found) and answered the next day. A
pump complaint received on day 3 waits a day for a free engineer, is upheld and only
corrected. A repeat call about the leaking valve is merged into the first complaint at
screening. A second pump complaint on day 6 opens a CAPA whose action fails its check
twice; it closes on day 33, nine days late.

## 3. Glossary

- **Audit:** a planned, internal examination of a sample of **requirements** (clauses
  of the quality system), led by a **lead auditor**, in **fieldwork** that ends with a
  **report**.
- **Finding:** what the fieldwork records against one requirement. At the report it is
  graded a **nonconformity** (`major` or `minor`: a requirement is not met) or kept as
  an **observation** (a risk or an improvement, no requirement breached).
- **Dispute:** the auditee contests a nonconformity; an upheld dispute **withdraws** it.
- **Complaint:** a customer's report of a problem with a product. **Screening** merges a
  **duplicate** (a repeat of an earlier complaint) into it; otherwise an engineer
  **investigates** and the complaint is **substantiated** (upheld, with a root cause) or
  **unsubstantiated** (rejected, with a reason).
- **Correction:** an immediate fix for one customer, without a CAPA.
- **CAPA:** a corrective and preventive action that removes a root cause: **root-cause
  investigation** and an approved **plan**, **implementation** with evidence, and an
  **effectiveness check** that **closes** it or **reopens** implementation.
- **Due date:** a CAPA's opening plus the **allowance** of its **basis** (`major`,
  `minor` or `complaint`): a policy deadline set when it opens, never an outcome.
- **Quality engineer:** a member of the finite pool that investigates complaints.

## 4. Entities and data model

Identities are `deterministic_id`s over the owning job and configured ordinals, or
over the record a child belongs to (`identity.py`). Lifecycle timestamps are not
stored: they are the `occurred_at` of `entity.state_transition` events, or a record's
`created_at` for the moment it came into being. Every record carries `owner_id`, the
job that owns it.

### 4.1 Audit

`acc_audit`: `ordinal`, `area`, `scheduled_at`, `requirements` (the configured sample,
an input), and the facts its transitions record: `lead_auditor`,
`requirements_audited`, `cancel_reason`. Created at seed (the programme is known in
advance), `planned` until its scheduled start.

### 4.2 Finding

`acc_finding`: `ordinal` (per audit), `audit_id`, `requirement`, and the facts its
transitions record: `grade` and `capa_id`, or `rationale`; `withdrawal_reason`;
`verification`. Created when raised during fieldwork (`created_at` = raised_at).

### 4.3 Complaint

`acc_complaint`: `ordinal`, `product`, `channel`, and the facts its transitions
record: `duplicate_of`, `engineer_request`, `root_cause` and `capa_id`,
`dismissal_reason`, `resolution`. Created when received (`created_at` = received_at).

### 4.4 CAPA

`acc_capa`: `source_type` (`finding` or `complaint`), `source_entity_type`,
`source_id`, `basis`, `due_at` (opening plus the allowance of its basis), `rounds` (the
failed effectiveness checks so far), and the facts its transitions record:
`root_cause`, `action_plan`, `evidence`, `last_gap`, `verification`, `cancel_reason`.
Created when its nonconformity is confirmed or its complaint upheld with a CAPA
(`created_at` = opened_at). At most one per source.

### 4.5 Quality-engineer pool

The durable resource `acc_quality_engineers` with capacity `engineers`. A complaint
asks for one engineer (request `acc-engineer:<complaint id>`) when it has been screened
and is not a duplicate, holds it from `assign` until its verdict, and waits in FIFO
order while every engineer is busy. It is the only resource (section 13).

### 4.6 Entity relationship diagram

```mermaid
erDiagram
    acc_audit ||--o{ acc_finding : "raises in fieldwork"
    acc_finding ||--o| acc_capa : "opens when graded a nonconformity"
    acc_complaint ||--o| acc_capa : "opens when upheld and escalated"
    acc_complaint }o--o| acc_complaint : "merged into (duplicate_of)"
    acc_complaint }o--o| acc_quality_engineers : "holds one engineer while investigated"
    acc_capa }o--|| CAPA_ALLOWANCE : "due date from basis"
```

## 5. StateCharts

Every chart refuses an event its state or a guard does not allow
(`allow_event_without_transition = False`). Guards read event keywords only, never
another aggregate: the caller passes what it observed.

### 5.1 Audit

```mermaid
stateDiagram-v2
    [*] --> planned
    planned --> fieldwork: start
    fieldwork --> reported: report
    reported --> closed: close
    planned --> cancelled: cancel
    closed --> [*]
    cancelled --> [*]
```

`start` needs a `lead_auditor`; `report` needs `requirements_audited`, a positive
integer; `close` needs `open_nonconformities = 0`; `cancel` needs a reason in
`scope_change`, `auditee_unavailable`.

### 5.2 Finding

```mermaid
stateDiagram-v2
    [*] --> raised
    raised --> nonconformity: confirm
    raised --> observation: note
    nonconformity --> withdrawn: withdraw
    nonconformity --> closed: close
    observation --> [*]
    withdrawn --> [*]
    closed --> [*]
```

`confirm` needs a `grade` in `major`, `minor` and the `capa_id` opened for it; `note`
needs a `rationale`; `withdraw` needs a reason in `evidence_misread`,
`requirement_not_applicable`; `close` needs the `verification` that closed its CAPA.

### 5.3 Complaint

```mermaid
stateDiagram-v2
    [*] --> received
    received --> merged: merge
    received --> investigating: assign
    investigating --> substantiated: substantiate
    investigating --> unsubstantiated: dismiss
    unsubstantiated --> closed: close
    substantiated --> closed: close
    merged --> [*]
    closed --> [*]
```

`merge` needs the `duplicate_of` complaint; `assign` needs the engineer reservation it
holds (`engineer_reserved = true`); `substantiate` needs a `root_cause` and names the
`capa_id` it opened, or none; `dismiss` needs a reason in `no_defect_found`, `misuse`,
`outside_warranty`. `close` from `unsubstantiated` needs `resolution = response_sent`;
from `substantiated` a resolution in `corrected`, `capa_closed`, `capa_cancelled`.

### 5.4 CAPA

```mermaid
stateDiagram-v2
    [*] --> investigating
    investigating --> implementing: approve_plan
    implementing --> verifying: submit
    verifying --> closed: confirm_effective
    verifying --> implementing: reopen
    investigating --> cancelled: cancel
    implementing --> cancelled: cancel
    verifying --> cancelled: cancel
    closed --> [*]
    cancelled --> [*]
```

`approve_plan` needs a `root_cause` and an `action_plan`; `submit` needs `evidence`;
`confirm_effective` needs a `verification`; `reopen` needs the `gap` the check found
(and counts one more `rounds`); `cancel` needs a reason in `finding_withdrawn`,
`superseded`.

### 5.5 Workload complaint

`acc_workload_complaint` (workload mode only, section 12): the complaint chart with
`pending` and `arrive` before `received`, and self-loops that record the sampled
decisions. The guards are those of 5.3.

```mermaid
stateDiagram-v2
    [*] --> pending
    pending --> received: arrive
    received --> merged: merge
    received --> investigating: assign
    investigating --> investigating: uphold
    investigating --> investigating: reject
    investigating --> investigating: raise_capa
    investigating --> investigating: correct
    investigating --> substantiated: substantiate
    investigating --> unsubstantiated: dismiss
    substantiated --> substantiated: effective
    substantiated --> substantiated: ineffective
    unsubstantiated --> closed: close
    substantiated --> closed: close
    merged --> [*]
    closed --> [*]
```

## 6. Process

### 6.1 Process diagram

```mermaid
flowchart LR
    plan[audit scheduled] --> start{cancelled?}
    start -- yes --> cancelled[audit cancelled]
    start -- no --> fieldwork[fieldwork: findings raised]
    fieldwork --> grade{graded at the report}
    grade -- observation --> noted[observation noted]
    grade -- major or minor --> nc[nonconformity: CAPA opened, due date set]
    nc --> dispute{disputed?}
    dispute -- yes, after delays.dispute --> withdrawn[withdrawn; CAPA cancelled]
    recv[complaint received] --> screen{duplicate?}
    screen -- yes --> merged[merged]
    screen -- no --> wait[wait for an engineer]
    wait --> inv[investigation, delays.investigate]
    inv -- rejected --> resp[response sent, delays.respond]
    inv -- upheld, correction --> corr[corrected, delays.respond]
    inv -- upheld, escalated --> capa[CAPA opened, due date set]
    nc --> capa
    capa --> rc[root cause and plan, delays.plan]
    rc --> impl[implementation, delays.implement]
    impl --> check{effective? after delays.verify}
    check -- no --> impl
    check -- yes --> closed[CAPA closed; finding or complaint closed]
    closed --> audit[audit closed when no nonconformity is open]
```

### 6.2 Happy path

An audit starts at its scheduled time, raises a finding during fieldwork and reports it
as a nonconformity, which opens a CAPA due by the allowance of its grade. The plan is
approved `delays.plan` later, implemented `delays.implement` later and verified
effective `delays.verify` later, before its due date; the finding closes, then the
audit. A complaint is screened `delays.screen` after its receipt, a free engineer
investigates it for `delays.investigate`, it is upheld and escalated, and it closes when
its CAPA does.

### 6.3 Sad paths

- **Audit cancelled** before its fieldwork; it is never reported.
- **Finding disputed and withdrawn** after the report; its CAPA is cancelled and leaves
  the on-time population (it was cancelled before its due date).
- **Effectiveness check failed:** the CAPA reopens implementation; each failure costs
  `implement + verify`, and enough of them make it late.
- **Complaint merged** as a duplicate at screening; it stops counting once merged.
- **Complaint rejected:** no CAPA; the customer gets a response.
- **Engineer contention:** every engineer is busy; a screened complaint waits.
- **Guard refusals:** a `report` without a positive scope, a `confirm` without a grade
  or a CAPA, an `assign` without a reservation, a `close` with a resolution its state
  does not allow, an `approve_plan` without a plan or a `cancel` without a known reason
  are refused and write nothing.
- **Interrupted withdrawal:** a crash between a finding's withdrawal and its CAPA's
  cancellation is completed by the recovered tick (section 9).

### 6.4 Commands and events

Every state change is one command dispatched by `Engine.dispatch(command, once=True)`,
keyed by the entity, the version it was read at and the event, and recorded as an
`entity.state_transition` event with `trigger`, `from_state`, `to_state` and logical
`occurred_at`. Creating a finding, a complaint or a CAPA saves a validated record in
its initial state at the engine's logical `now`.

## 7. Invariants

`invariants.check_invariants` checks each of these against the store; `check_job`
checks a canonical or workload job.

- **ACC-R1:** a finding is raised during its audit's fieldwork: at or after its
  `start`, and no later than its `report`.
- **ACC-R2:** a finding is (or was) a nonconformity iff a CAPA exists for it; they
  reference each other and the CAPA's basis is the finding's grade.
- **ACC-R3:** a CAPA's `due_at` is its opening plus the allowance of its basis.
- **ACC-R4:** no more engineers are reserved than the pool holds.
- **ACC-R5:** a complaint under investigation holds an engineer; a merged, decided or
  closed complaint holds and requests none.
- **ACC-R6:** a CAPA is cancelled iff the finding it answers is withdrawn.
- **ACC-R7:** closure follows its cause: a closed finding's CAPA is closed; a closed
  audit has no raised or open nonconformity; a complaint closed by its CAPA has that
  CAPA closed or cancelled.
- **ACC-R8:** no screening, verdict, plan approval, submission or effectiveness check
  happens earlier than its configured delay after the state change before it.

## 8. Evidence taxonomy

| Fact | Class | Source |
|---|---|---|
| audit, finding, complaint and CAPA transitions | observed (simulated) | recorded transitions |
| requirements audited, grades, verdicts, resolutions | observed (simulated) | facts recorded by transitions |
| CAPA due date | input (policy) | opening plus `allowance`, set when the CAPA opens |
| delays, allowance, engineer count, audit programme | assumed | configuration |
| canonical grades, disputes, verdicts, actions, failed checks | assumed | configuration |
| workload decisions (verdict, action, effectiveness) | assumed weights, seeded draws | `workload_chart.WEIGHTS` |
| delivered units | exogenous, assumed input | `delivered_units_per_day` |
| products, shipments, costs | not modelled | section 1 |

No value of this domain is empirical truth. The complaint rate is only as good as its
assumed delivery volume.

## 9. Durable truth, restart and replay

All progress is read back from the store at every tick: the reconciler holds no
memory between ticks. Each step is due when the instant it waits from is at least its
delay before `now`, so a restarted job resumes where the previous one stopped and a
replayed tick changes nothing. Steps that touch two records are ordered so that a
retried tick completes them: the CAPA is saved before the finding is confirmed or the
complaint substantiated; the finding is withdrawn before its CAPA is cancelled; the
engineer is released after the verdict; CAPAs advance before findings and complaints,
which close in the same tick as their CAPA. The engineer pool is a durable resource:
requests and reservations survive a restart. Tests show equal records after a restart
on SQLite and PostgreSQL, and after a crash following every kind of transition.

## 10. Configuration

Every duration must be a whole number of `tick_step`s, so no canonical step is
quantized. All values are assumed parameters of the reference scenario.

| Field | Meaning |
|---|---|
| `start_at` | logical start of the run |
| `tick_step` | planning boundary interval (default one day) |
| `engineers` | capacity of the quality-engineer pool (default 2) |
| `delays` | `screen`, `investigate`, `respond`, `plan`, `implement`, `verify`, `dispute` (a dispute settles before a CAPA can first be verified) |
| `allowance` | time allowed to close a CAPA per basis: `major`, `minor`, `complaint` |
| `audits` | per audit: `area`, `lead_auditor`, `start_after`, `fieldwork`, `requirements`, `cancelled`, `findings` (per finding: `requirement`, `raised_after`, `grade` in `major`, `minor`, `observation`, `disputed`, `ineffective_rounds`) |
| `complaints` | per complaint: `product`, `channel`, `received_after`, `duplicate_of` (an earlier complaint), `verdict` (`uphold`, `reject`), `reason`, `action` (`raise_capa`, `correct`), `ineffective_rounds` |
| `delivered_units_per_day` | exogenous delivery volume for the complaint rate; `null` makes that metric `input_missing` |

## 11. Metrics

[metrics.md](metrics.md) declares each of the three `quality.*` metrics this domain
serves with its formula, timestamp, evidence class and derivability. The
nonconformity rate and the CAPA on-time rate are derivable; the complaint rate is
input-dependent. No metric is a proxy, and none reads an attribute that encodes its
own outcome: whether a CAPA was on time is computed from its closing transition and
its due date.

## 12. Workload mode

Opt-in (ADR-0012): a job initialized with `[domain.workload]` runs a population of
complaints instead of the configured audits and complaints; without it the canonical
run is unchanged and byte-identical with or without workload support. Each case is an
`acc_workload_complaint` received at its arrival; the CAPAs it opens are canonical
`acc_capa` records. The workload seed defines the engineer pool and records no audit,
so the nonconformity rate has no population in workload mode. Workload screening
merges no complaint.

Drawn attributes: `product`, `channel` (categorical or constant). Sampled decisions
(`always_enabled`, so their shares are eligible ground truth):

| Point | Candidates (weight) | When |
|---|---|---|
| `verdict` | `uphold` (0.6), `reject` (0.4) | when the investigation ends |
| `action` | `raise_capa` (0.5), `correct` (0.5) | for an upheld complaint, before it is substantiated |
| `effectiveness` | `effective` (0.7), `ineffective` (0.3) | at each effectiveness check of its CAPA |

Each decision is keyed by the case's version and recorded by its own transition, and is
taken only while its outcome is not yet recorded, so a retried tick never takes it
twice. Steps fall on planning boundaries, so workload times are quantized by
`tick_step`.

Ground truth: `sose.workload.ground_truth.assess_job` gives the eligible arrival
count and decision shares; `ground_truth.assess_quality_job` adds one claim per
metric. `quality.corrective_action_on_time_rate` has an exact expectation: a complaint
CAPA is on time iff its complaint drew at most `K` `ineffective` decisions, where `K`
is the largest `k` with `plan + (k + 1) * (implement + verify) <= allowance.complaint`.
`quality.customer_complaint_rate` has an exact expectation: the arrivals in the window
over the configured delivery volume. Both are eligible when they have a population
and their input; `quality.audit_nonconformity_rate` is ineligible and says why.

## 13. Domain boundaries

### 13.1 Resources

Quality engineers are the only finite resource: complaint investigations wait for
them, and the contention is visible in the time from receipt to assignment. Audits are
staffed by a programme planned in advance; CAPA owners are the process owners the
action belongs to, outside the quality function. Their capacity is not modelled: their
durations are configured delays, and inventing a resource for them would add
contention no metric is defined on.

### 13.2 Manufacturing

Defects, scrap and rework are Manufacturing facts. A bridge would let a quality hold
or a recurring defect raise a nonconformity here, and would supply the units produced
that the complaint rate could use instead of the exogenous delivery volume.

### 13.3 ITSM

A complaint here is a product complaint, not an IT service ticket; a service desk
could be its intake channel (`channel`), which this domain only labels.

## 14. Ambiguities the domain does not resolve

- **Nonconformity rate** is per requirement audited; some catalogs report
  nonconformities per audit. A withdrawn nonconformity stops counting once withdrawn,
  so the value of a past period can fall when a late dispute is upheld.
- **On time** means closed by the passing effectiveness check at or before the due
  date set at opening; due-date extensions are not modelled.
- **Complaint rate** counts complaints received less merged duplicates, per delivered
  unit; the delivery volume is an input, not a simulated output.

## 15. Non-goals

Simulating products, shipments and field failures, external audits and certification,
costs of poor quality, due-date extensions, supplier corrective action requests, and
the quality metric catalog beyond the three metrics of the derivation plan.

## 16. Executable evidence

- `tests/unit/sose/examples/audit_capa_complaints/` - charts and every guard, entities,
  identities, configuration, metrics, invariants, this specification, the process
  manifest.
- `tests/integration/sose/examples/audit_capa_complaints/` - the canonical job on
  memory, SQLite and PostgreSQL; guards and replays through the Engine; restart and
  crash equivalence.
- `tests/integration/sose/workload/test_audit_capa_complaints_workload.py` - workload
  mode, invariants, ground truth, restart and crash equivalence.
