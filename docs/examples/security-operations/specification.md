# Security Operations Domain Specification

## Status

**Executable reference domain (v1.0), admitted by `metric_domain_catalog`, not by
`builtin_catalog`.**

- **Issue:** #736 (child of #711; derivation plan #704)
- **Version:** 1.0. Renaming a state, event or entity, changing a cardinality or
  removing an invariant is a new major version. Adding a term, an invariant or an
  ambiguity is a minor version.
- **Code:** `src/sose/examples/security_operations/`
- **Related:** [metric catalog derivation plan](../../architecture/metric-catalog-derivation.md),
  [ADR-0012](../../architecture/decisions/adr-0012-seeded-domain-workload-generation.md)
  (workload mode), [ITSM](../itsm/specification.md), [metric derivations](metrics.md).

The builtin catalog is pinned domain-for-domain by the canonical byte-identity
baseline of #702 (`tests/fixtures/canonical_byte_identity/baseline.json`), which only a
reviewed decision may regenerate. This domain is therefore admitted by the explicit
registry `sose.examples.catalog.metric_domain_catalog()` and runs through the same
`DomainDefinition` and `SimulationJob` APIs as the builtin domains. No builtin domain,
fixture or baseline changes.

## 1. Purpose and scope

The domain models how a security operations centre (SOC) finds and handles threats,
and how the organization manages its weaknesses and controls. It is the causal source
of the `security.*` metrics of the derivation plan: every count, duration and share a
metric reads is a recorded transition or a recorded attribute.

The central distinction is between **ground truth** and **observation**. A threat
begins at its true onset, whether or not anyone notices. Defenders only see
detections: an alert fires some time after the onset, or a scheduled hunt finds the
activity. An analyst triages each detection and may dismiss a real threat or confirm
a benign one. The threat record is never read by a defender's decision; it is read
only to measure how long detection took.

Inside the domain: threats (ground truth), detections, analyst triage, incidents
(containment, eradication, closure), the finite analyst pool, vulnerabilities with a
severity SLA, risk acceptance, controls and their scheduled tests.

Outside the domain:

- the workforce and phishing simulations (`security.phishing_failure_rate` is not
  derivable; Workforce and Recruiting, #734);
- IT service management of the fix itself (patch deployment, change records) (ITSM);
- the adversary's behaviour after the onset (lateral movement, data exfiltration):
  a threat is one activity on one asset;
- detection engineering (rule tuning), threat intelligence feeds and their costs.

## 2. Operational story

At 12:00 an attacker exploits a public web application. Six hours later the
endpoint and network sensors raise an alert. An analyst from the two-person shift
picks it up at once, triages it for two hours and confirms it: an incident opens.
Four hours later the host is isolated (containment), the analyst returns to the
queue, and the next day the asset owners eradicate the foothold; two days later the
incident is closed after its review. Meanwhile a benign impossible-travel alert is
dismissed, and a phishing payload's alert waits one hour for a free analyst. A
credential-access threat raises no alert: the hunt sweep finds it, the analyst
dismisses it as benign, and the next sweep finds it again; this time it is confirmed.
A persistence implant is never detected. The vulnerability scanner reports four
weaknesses: one critical is fixed within its SLA, one critical stays open, one high
is fixed late, and one medium is accepted as a risk. The quarterly control tests
find the EDR coverage control failing; it passes its re-test three days later.

## 3. Glossary

- **Threat:** ground-truth adversary activity on one asset, from its true onset.
- **Onset:** the true start of a threat. Simulated, hence known exactly here; a real
  SOC estimates it forensically.
- **Detection:** an observation that may reveal a threat: an **alert** (a sensor rule
  fired) or a **hunt** finding (a scheduled sweep found it). A benign alert is a
  detection that no threat caused.
- **Triage:** an analyst's review of one detection, ending in a **verdict**: confirm
  (an incident opens) or dismiss (a false positive, or a missed threat when a threat
  caused it).
- **Incident:** a confirmed security event under response.
- **Containment:** stopping the threat's spread (isolate a host, disable an account,
  block an indicator). **Eradication:** removing the threat. **Closure:** the incident
  is closed after its post-incident review.
- **Analyst:** a member of the finite SOC shift; one analyst handles one detection
  from the start of its triage until it is dismissed or its incident is contained.
- **Vulnerability:** a weakness a scan discovers, with a **severity** and an **SLA
  due date** (discovery plus the policy time of its severity).
- **Risk acceptance:** an approved exception that closes a vulnerability unfixed.
- **Control / control test:** a security control and one scheduled test of it.
- **Sweep:** one run of the scheduled hunt, every `delays.hunt_interval` from the start.

## 4. Entities and data model

Identities are `deterministic_id`s over the owning job and configured keys or
ordinals (`identity.py`). Lifecycle timestamps are not stored: they are the
`occurred_at` of `entity.state_transition` events, or a record's `created_at` for the
moment it came into being. Every record carries `owner_id`, the job that owns it.

### 4.1 Threat

`secops_threat`: `ordinal`, `asset`, `technique`, `planned_onset_at` (the configured
true onset, an input), and `incident_id` once an incident acts on it. Created at
seed, `pending` until its onset. Ground truth: never read by a guard or a triage.

### 4.2 Detection

`secops_detection`: `ordinal` (per threat), `source` (`alert` or `hunt`), `asset`,
`signal`, `threat_id` (simulation provenance: the ground-truth cause, `null` for a
benign alert), and the facts its transitions record: `analyst_request`,
`incident_id`, `dismissal_reason`. Created when the detection is observed
(`created_at` = detected_at).

### 4.3 Incident

`secops_incident`: `detection_id`, `threat_id` (provenance), `asset`, and
`containment_action` once contained. Created when its detection is confirmed
(`created_at` = opened_at). At most one per detection.

### 4.4 Vulnerability

`secops_vulnerability`: `ordinal`, `asset`, `severity`, `sla_due_at` (discovery plus
the SLA of its severity: a policy deadline, not an outcome), and the facts its
transitions record: `verification_scan_id`, `risk_approver`, `risk_expires_at`.
Created at discovery.

### 4.5 Control

`secops_control`: `key`, `family`. No lifecycle; whether a control is effective is
derived from its tests, never stored.

### 4.6 Control test

`secops_control_test`: `ordinal`, `control_id`, `scheduled_at`, and `evidence` or
`finding` once completed. Created at seed (the test plan is known in advance).

### 4.7 Analyst pool

The durable resource `secops_analysts` with capacity `analysts`. A detection asks for
one analyst (request `secops-analyst:<detection id>`) when it is observed, holds it
from `assign` until `dismiss` or until its incident is contained, and waits in FIFO
order while every analyst is busy. It is the only resource (section 13).

### 4.8 Entity relationship diagram

```mermaid
erDiagram
    secops_threat ||--o{ secops_detection : "causes (provenance)"
    secops_detection ||--o| secops_incident : "opens when confirmed"
    secops_incident }o--o| secops_threat : "contains and eradicates"
    secops_detection }o--o| secops_analysts : "holds one analyst"
    secops_control ||--o{ secops_control_test : "is tested by"
    secops_vulnerability }o--|| SLA_POLICY : "due date from severity"
```

## 5. StateCharts

Every chart refuses an event its state or a guard does not allow
(`allow_event_without_transition = False`). Guards read event keywords only, never
another aggregate.

### 5.1 Threat

```mermaid
stateDiagram-v2
    [*] --> pending
    pending --> active: onset
    active --> contained: contain
    contained --> eradicated: eradicate
    eradicated --> [*]
```

`contain` and `eradicate` need the `incident_id` that acts on the threat.

### 5.2 Detection

```mermaid
stateDiagram-v2
    [*] --> new
    new --> triaging: assign
    triaging --> confirmed: confirm
    triaging --> dismissed: dismiss
    confirmed --> [*]
    dismissed --> [*]
```

`assign` needs the analyst reservation it holds (`analyst_reserved = true`);
`confirm` needs the incident it opened; `dismiss` needs a reason in
`benign_activity`, `duplicate`, `insufficient_evidence`.

### 5.3 Incident

```mermaid
stateDiagram-v2
    [*] --> investigating
    investigating --> contained: contain
    contained --> eradicated: eradicate
    eradicated --> closed: close
    closed --> [*]
```

`contain` needs an action in `isolate_host`, `disable_account`, `block_indicator`.

### 5.4 Vulnerability

```mermaid
stateDiagram-v2
    [*] --> open
    open --> remediating: start_remediation
    remediating --> remediated: remediate
    open --> risk_accepted: accept_risk
    remediating --> risk_accepted: accept_risk
    remediated --> [*]
    risk_accepted --> [*]
```

`remediate` needs the rescan that verified the fix (`scan_id`); `accept_risk` needs an
`approver` and a timezone-aware `expires_at`.

### 5.5 Control test

```mermaid
stateDiagram-v2
    [*] --> scheduled
    scheduled --> passed: pass_test
    scheduled --> failed: fail_test
    passed --> [*]
    failed --> [*]
```

`pass_test` needs `evidence`; `fail_test` needs a `finding`.

### 5.6 Workload threat

`secops_workload_threat` (workload mode only, section 12): the threat chart with
`arrive` as the onset and self-loops on `active` that record the sampled decisions.

```mermaid
stateDiagram-v2
    [*] --> pending
    pending --> active: arrive
    active --> active: alert
    active --> active: evade
    active --> active: found
    active --> active: missed
    active --> active: escalate
    active --> active: dismiss
    active --> contained: contain
    contained --> eradicated: eradicate
    eradicated --> [*]
```

## 6. Process

### 6.1 Process diagram

```mermaid
flowchart LR
    onset[threat onset] --> alert{alert fires?}
    alert -- yes, after delays.alert --> det[detection observed]
    alert -- no --> hunt{next sweep finds it?}
    hunt -- yes --> det
    hunt -- no --> hunt
    benign[benign activity] --> det
    det --> wait[wait for an analyst]
    wait --> triage[triage, delays.triage]
    triage -- dismiss --> free[analyst released]
    free -. threat still active .-> hunt
    triage -- confirm --> inc[incident opened]
    inc --> contain[contained after delays.contain; threat contained; analyst released]
    contain --> erad[eradicated after delays.eradicate; threat eradicated]
    erad --> close[closed after delays.close]
    scan[scan discovers vulnerability, SLA due date set] --> rem[remediation starts]
    rem --> fix[fix verified by rescan]
    scan --> acc[risk accepted]
    plan[control test scheduled] --> res[passed or failed]
```

### 6.2 Happy path

A threat begins at its onset; an alert fires `delays.alert` later; a free analyst
assigns the detection at once; `delays.triage` later it is confirmed and an incident
opens; `delays.contain` later the incident and then the threat are contained and the
analyst is released; `delays.eradicate` later both are eradicated; `delays.close`
later the incident is closed. A vulnerability is discovered, remediation starts and
the fix is verified before its SLA due date. A control test passes.

### 6.3 Sad paths

- **Benign alert dismissed:** a detection with no threat behind it is dismissed as a
  false positive; no incident opens.
- **Benign alert escalated:** with verdict `confirm`, an incident opens with no threat;
  it counts as an incident and has no time to detect.
- **True threat dismissed:** the analyst dismisses a real threat's detection; the
  threat stays active and unobserved until the first sweep after the dismissal finds
  it again.
- **Threat never detected:** no alert fires and no sweep finds it; it stays active
  and is censored from the time to detect.
- **Analyst contention:** every analyst is busy; a new detection waits, and the wait
  is part of its time to contain.
- **Vulnerability fixed late, left open, or accepted as a risk.**
- **Control test failed,** then re-tested.
- **Guard refusals:** an `assign` without a reservation, a `confirm` without an
  incident, a `contain` with an unknown action, a `remediate` without a rescan or a
  threat containment without an incident are refused and write nothing.
- **Interrupted step:** a crash between the incident's containment and the threat's
  is completed by the recovered tick (section 9).

### 6.4 Commands and events

Every state change is one command dispatched by `Engine.dispatch(command, once=True)`,
keyed by the entity, the version it was read at and the event, and recorded as an
`entity.state_transition` event with `trigger`, `from_state`, `to_state` and logical
`occurred_at`. Creating a detection, an incident or a vulnerability saves a validated
record in its initial state at the engine's logical `now`.

## 7. Invariants

`invariants.check_invariants` checks each of these against the store; `check_job`
checks a canonical or workload job.

- **SECOPS-R1:** a detection caused by a threat is observed strictly after the
  threat's onset.
- **SECOPS-R2:** a detection is confirmed iff its incident exists, and they reference
  each other.
- **SECOPS-R3:** the threat of an incident is `active` while the incident
  investigates, `contained` once it is contained, `eradicated` once it is eradicated
  or closed.
- **SECOPS-R4:** no more analysts are reserved than the pool holds.
- **SECOPS-R5:** a detection in triage, or confirmed with its incident still
  investigating, holds an analyst; a dismissed detection or one whose incident is
  contained holds and requests none; a new detection has asked for one.
- **SECOPS-R6:** a threat's detections are numbered from 0 and only its last can be
  live (every earlier one was dismissed).
- **SECOPS-R7:** a vulnerability's `sla_due_at` is its discovery plus the SLA of its
  severity.
- **SECOPS-R8:** a control test completes no earlier than its `scheduled_at`.
- **SECOPS-R9:** no triage verdict, containment, eradication or closure happens
  earlier than its configured delay after the step before it.

## 8. Evidence taxonomy

| Fact | Class | Source |
|---|---|---|
| detection, triage, incident, vulnerability and control-test transitions | observed (simulated) | recorded transitions |
| threat onset | ground truth (simulated) | the threat's `onset` (workload: `arrive`) transition |
| detection's `threat_id` | provenance (ground truth) | set by the simulator, never read by a decision |
| delays, SLA policy, analyst count, hunt interval | assumed | configuration |
| canonical verdicts, detection paths, outcomes | assumed | configuration |
| workload decisions (alerting, hunt, triage) | assumed weights, seeded draws | `workload_chart.WEIGHTS` |
| phishing behaviour, workforce | not modelled | section 1 |

No value of this domain is empirical truth. The time to detect uses the simulated
true onset; it is exact only because the run simulates the onset.

## 9. Durable truth, restart and replay

All progress is read back from the store at every tick: the reconciler holds no
memory between ticks. Each step is due when its record's last transition is at least
its delay before `now`, so a restarted job resumes where the previous one stopped and a
replayed tick changes nothing. Steps that touch two records are ordered so that a
retried tick completes them: the incident is saved before `confirm`; the incident is
contained before the threat and before the analyst is released; the incident is
eradicated before the threat. The analyst pool is a durable resource: requests and
reservations survive a restart. Tests show equal records after a restart on SQLite
and PostgreSQL, and after a crash following every kind of transition.

## 10. Configuration

Every duration must be a whole number of `tick_step`s, so no canonical step is
quantized. All values are assumed parameters of the reference scenario.

| Field | Meaning |
|---|---|
| `start_at` | logical start of the run |
| `tick_step` | planning boundary interval (default one hour) |
| `analysts` | capacity of the analyst pool (default 2) |
| `delays` | `alert` (onset to alert), `hunt_interval` (between sweeps), `triage`, `contain`, `eradicate`, `close` |
| `sla` | remediation time allowed per severity: `critical`, `high`, `medium`, `low` |
| `threats` | per threat: `asset`, `technique`, `onset_after`, `detection` (`alert`, `hunt`, `undetected`), `verdicts` (one per detection; only the last may confirm), `containment_action` |
| `benign_alerts` | per alert: `asset`, `signal`, `fires_after`, `verdict`, `reason`, `containment_action` |
| `vulnerabilities` | per weakness: `asset`, `severity`, `discovered_after`, `outcome` (`remediated`, `risk_accepted`, `open`), `start_after`, `fixed_after` (from discovery) |
| `controls` | per control: `key`, `family` |
| `control_tests` | per test: `control`, `after`, `result` (`pass` or `fail`) |

## 11. Metrics

[metrics.md](metrics.md) declares each of the eight `security.*` metrics of the
derivation plan with its formula, timestamp, evidence class and derivability. Seven
are derivable; `security.phishing_failure_rate` is not. No metric reads an attribute
that encodes its own outcome: whether an SLA was met is computed from the remediation
transition and the due date, the time to detect from the onset and detection times.

## 12. Workload mode

Opt-in (ADR-0012): a job initialized with `[domain.workload]` runs a population of
threats instead of the configured ones; without it the canonical run is unchanged and
byte-identical with or without workload support. Each case is a
`secops_workload_threat` whose arrival is its true onset. The workload seed defines
the analyst pool; it records no configured threat, vulnerability or control, so the
vulnerability and control metrics have no population in workload mode.

Drawn attributes: `asset`, `technique`, `containment_action` (categorical or
constant). Sampled decisions (`always_enabled`, so their shares are eligible
ground truth):

| Point | Candidates (weight) | When |
|---|---|---|
| `alerting` | `alert` (0.6), `evade` (0.4) | first planning boundary after the onset |
| `hunt` | `found` (0.5), `missed` (0.5) | each sweep strictly after the onset (and after the last dismissal) while nothing is owed or open |
| `triage` | `escalate` (0.85), `dismiss` (0.15) | when a detection's triage ends |

Each decision is keyed by the case's version and recorded by its own transition, so
a retried tick never takes it twice. Detections are recorded at the first planning
boundary at or after they are due, so workload times are quantized by `tick_step`.

Ground truth: `sose.workload.ground_truth.assess_job` gives the eligible arrival
count and decision shares; `ground_truth.assess_security_job` adds one claim per
security metric. `security.mean_time_to_contain` has an exact lower bound,
`delays.triage + delays.contain`, eligible whenever an incident is contained; every
other metric's claim is ineligible and says why.

## 13. Domain boundaries

### 13.1 Resources

Analysts are the only finite resource: triage and containment wait for them, and the
contention is visible in the time to contain. Hunting is a scheduled sweep by a
separate hunt function, not by the triage shift; eradication and remediation are done
by asset owners outside the SOC; control tests by an assurance function. Their
capacity is not modelled: their durations are configured delays, and inventing a
resource for them would add contention no metric is defined on.

### 13.2 ITSM

An incident here is a security incident, not an ITSM ticket. Patching and change
management belong to IT operations; a bridge would give each remediation a change
record.

### 13.3 Workforce and Recruiting

`security.phishing_failure_rate` needs employees who receive simulated phishing
emails; it becomes derivable once a workforce population (#734) exists.

## 14. Ambiguities the domain does not resolve

- **Mean time to remediate** is measured on vulnerabilities (discovery to verified
  fix). Some catalogs use it for incidents (detection to eradication); that duration
  is recorded here (`eradicate` transition) but not declared as the catalog metric.
- **Mean time to contain** starts at the detection, not at the onset.
- **Onset** is exact here; in practice it is a forensic estimate.
- **Risk accepted after the due date** counts as a missed SLA; before it, the
  vulnerability leaves the SLA population.

## 15. Non-goals

Simulating adversary behaviour beyond one activity per threat, alert fatigue or
analyst skill, detection-rule tuning, threat intelligence, costs and the full
security metric catalog beyond the eight metrics of the derivation plan.

## 16. Executable evidence

- `tests/unit/sose/examples/security_operations/` - charts, entities, configuration,
  metrics, invariants, this specification, the process manifest.
- `tests/integration/sose/examples/security_operations/` - the canonical job on
  memory, SQLite and PostgreSQL; guards and replays through the Engine; restart and
  crash equivalence.
- `tests/integration/sose/workload/test_security_operations_workload.py` - workload
  mode, invariants, ground truth, restart and crash equivalence.
