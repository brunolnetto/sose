# BPMN-SOSE modelling profile v1 (#916)

Companion to `decisions/adr-0020-bpmn-collaboration-modeling-profile.md` (Accepted 2026-12-19;
the questions in §6 were answered on 2026-12-22: v1 keeps the table as written).
This document is the construct-by-construct contract. It is a *modelling* profile: no
`.bpmn` file is executed, interpreted at runtime, or converted into a handler, capability,
entity or StateChart, and no diagram promotes a process on the PC0–PC6 ladder.
A collaboration is not PC5's process diagram either: Mermaid stays that criterion, and a
`.bpmn` file is supplementary evidence only ([PC5 diagram evidence](bpmn-pc5-diagram-evidence.md),
#921).

## 1. Categories

Every BPMN construct gets exactly one category.

- **D — documentation only.** Carried for human readers. The validator ignores it and it
  never implies a SOSE construct.
- **S — static SOSE mapping.** Must carry an explicit `sose:*` reference to a real SOSE
  construct, checked against the live registries by #923.
- **C — conditionally mappable.** Allowed only with an additional runtime contract that
  does not exist yet; until then the validator reports it as unmapped, not as admitted.
- **X — unsupported / deferred.** Its presence is a diagnostic. Promotion out of X requires
  a versioned profile revision, never a reviewer's judgement in a PR.

Default for anything not listed here is **X**.

## 2. Construct table

| BPMN construct | Cat. | Maps to | Rationale and code evidence |
|---|---|---|---|
| `collaboration` | S | the organizational process model of one `organization_id` | It is *not* an `OrganizationDefinition`: that type carries components, boundaries, jobs, pools, configs and a `config_epoch` fingerprint (`composition/organization.py:137`), none of which a collaboration can supply. |
| `participant` (internal) | S | exactly one `ProcessComponent` | Reference is explicit via `sose:component/@ref`; never inferred from the pool name. `ProcessComponent` carries `component_id`, `domain`, `owner_id`, `statechart_types`, `process_version` (`organization.py:36`), none of which a label can establish. |
| `participant` (external, black box) | D | nothing | A party outside the organization has no owner and no manifest. It must declare `sose:external="true"` and carry no `processRef`. |
| `process` | S | the domain process of the owning component | Must name a domain present in the catalog; `_validated_manifest` refuses a component whose domain has no audited manifest or whose `process_version` differs from the domain's (`organization_admission.py:153`). |
| `laneSet` / `lane` | D | a role | Never creates a component and never carries ownership. Owner lives in `ProcessComponent.owner_id`; `_unique(... (domain, owner_id) ...)` makes that pair the durable process identity (`organization.py:167`). |
| `task`, `userTask`, `manualTask`, `serviceTask` | D | a business activity | Not a `Command` and not a capability: SOSE commands are registered runtime constructs, and a validator must never materialise one from a label. |
| `subProcess` (embedded) | C | the same component as its parent | Allowed only with explicit `sose:component` on the parent participant and no owner change inside. Any lane- or label-implied second owner is a violation. |
| `callActivity` | X | — | Would imply cross-process invocation semantics SOSE does not have statically. |
| `sequenceFlow` | D | intra-process control order | Never a cross-domain dependency: cross-component communication is only `messageFlow`. ADR-0006 confines cross-domain traffic to durable boundary messages. |
| `messageFlow` | S | one `BoundaryBinding` | `BoundaryBinding` is `(producer_id, consumer_id, contract_name, contract_version)` (`organization.py:59`); the message flow must name the versioned contract, not a prose label. Detail in #917. |
| `message` | S | the versioned boundary contract `name.vN` | Admission demands egress attestation on the producer manifest, ingress on the consumer manifest, *and* a registered consumer handler (`_require_boundary_attested`, `organization_admission.py:191`). |
| `exclusiveGateway` (XOR) | D | conditional routing | Never a probability. Probabilistic transition graphs are a StateChart-level construct and are not sourced from diagrams. |
| `parallelGateway` (AND) | D | concurrent branches | Does not imply a shared transaction, a distributed commit, or a shared clock. |
| `inclusiveGateway` (OR) | D | conditional routing | Same as XOR; no SOSE construct is implied. |
| `eventBasedGateway`, `complexGateway` | X | — | Race/correlation semantics would require runtime interpretation. |
| `startEvent` (none) | D | process entry | No `DomainEvent` is created or persisted by a diagram. |
| `startEvent` / `intermediateCatchEvent` (message) | S | ingress of a declared contract | Must reference the same contract as the incoming `messageFlow`; a catch event without a message flow is a diagnostic (`CONTRACT_MISMATCH` under M9, mapping contract §4.1). |
| `endEvent` (none / message) | D / S | process end / egress of a declared contract | Message variant follows the `messageFlow` rule. |
| `timerEventDefinition` | C | a `ScheduledJob`, only when explicit | `ScheduledJob` is `(job_id, component_id, trigger_namespace)` (`organization.py:76`). The profile forces the model to state whether the timer is **logical time** (the deterministic clock; durable scheduling) or **wall clock** (calendar windows, `composition/calendar.py`). Unstated ⇒ unmapped, never admitted. |
| `dataObject`, `dataObjectReference`, `dataStoreReference` | D | nothing authoritative | Durable truth stays in the owning domain's persistence; a data store symbol never asserts a store, a schema or a retention rule. |
| `errorEventDefinition`, `escalationEventDefinition`, `compensate*` | X | — | Deferred: compensation semantics would imply a saga runtime SOSE does not have. |
| `transaction` subprocess, `adHocSubProcess` | X | — | Imply transactional/unordered execution semantics. |
| `choreography`, `conversation` | X | — | Explicitly out of scope in #911 §5. |
| `signal*`, `conditionalEventDefinition`, `multiInstance*` | X | — | No static SOSE counterpart; promotion needs a profile revision. |
| `bpmndi:*`, `dc:*`, `di:*` | D | nothing | Layout only. Must be preserved byte-for-byte in meaning so files keep opening in standard modellers (#915 §3). |

## 3. Ownership invariants (input to #923)

Stated so each one can be a distinct diagnostic:

1. **One internal participant = exactly one `ProcessComponent`.** Two participants
   referencing the same `component_id` is a violation, and so is a participant with none.
2. **No owner is ever inferred** from a lane, a pool name, a label or a diagram position.
   Owner comes only from the referenced component's `owner_id`.
3. **`organization_id` is not a process owner.** It names the catalog, not the authority
   over any domain (#784, "Organização × owner").
4. **Composite stock belongs to warehouse management** (ADR-0006); a diagram may not place
   it in another participant.
5. **A domain may appear in at most one boundary-carrying component.**
   `_reject_shared_boundary_domains` refuses the rest (`organization_admission.py:131`).
6. **Every mapped message flow needs three attestations** — producer egress, consumer
   ingress, registered consumer handler — or it is reported unmapped
   (`organization_admission.py:191`).
7. **A boundary cycle is not admissible.** Admission refuses any cycle `boundary_cycle`
   finds with `cyclic organizational boundary requires liveness admission`
   (`organization_admission.py:16`, the public seam the BPMN bridge also uses, #940); the validator reports `NOT_ADMITTED` on each flow of
   the cycle, naming the cycle (mapping contract M8, E4), and does not hide or "resolve"
   it.
8. **BPMN says nothing about entity state.** A participant may cite `statechart_type`
   values that exist in the component, but the profile never duplicates, derives or
   overrides a StateChart.

**What `VALID` covers (#923).** `VALID` means that admission accepted the candidate
`OrganizationDefinition` derived from the diagram: its components and its bindings. It is
not the admission of a full organization. No construct maps to `physical_pools`,
`operational_configs`, `jobs` or `config_epoch` (extension §2.2), so the candidate never
carries them, and the admission refusals for unadmitted configs or pools cannot arise
from a diagram. A definition that adds them must be admitted on its own.

## 4. Known consequences for the Trading Company pilot (#919/#920)

A faithful collaboration of either scenario is **valid BPMN and not admissible SOSE**, and
the profile requires that to be reported rather than engineered away:

- Boundary cycles WF→WM→WF, O2C→WF→Logistics→O2C and WM→P2P→WM fall under invariant 7.
- The replenishment boundary uses the wire domain `procure_to_pay` while the catalog
  registers `p2p` (#784 D12) — a mapping diagnostic, not something the diagram renames.
- TRD-0003 §3.4 cites `payments.settlement_completed.v1` and
  `warehouse.inventory_available.v1`, which exist nowhere in `src/` or `tests/`; such flows
  are marked hypothetical and stay hypothetical.

## 5. Recorded review

Two readings of the table above, recorded as required by #916. Both were performed by the
authoring session, not by an independent reviewer. The resolutions B1–B5 and S1–S5 were
accepted together with ADR-0020, as written; no separate countersign is recorded (#940).

### 5.1 BPM / BPMN metamodel perspective

| # | Finding | Resolution |
|---|---|---|
| B1 | In BPMN a `messageFlow` may connect pools, activities or events across pool boundaries, not only pools. Mapping it to a `BoundaryBinding` — which is defined between two components (`organization.py:59`) — is only sound when both ends resolve to a participant. | v1 restricts mapped message flows to those whose endpoints resolve to participants; a message flow attached to an inner activity or event is conformant BPMN but reported unmapped. |
| B2 | A lane is a partition with no execution semantics of its own in BPMN, so categorising it as documentation matches the standard rather than weakening it. | Kept as D, with the ownership invariant stated explicitly so no reader supplies the missing semantics. |
| B3 | BPMN has no probability construct, so "gateways never become probabilities" forbids an extrapolation, not a standard feature. Keeping the prohibition is still useful because SOSE *does* have probabilistic transition graphs. | Kept, with the rationale named in the table row. |
| B4 | A message start or catch event in a collaboration is expected by the standard to be the target of a message flow. Making both the flow and the event mapping sites allows two references that disagree. | Open question Q3 below; v1 ships with the event as a mapping site that must cite the *same* contract, and the validator reports disagreement. |
| B5 | `isExecutable="false"` is the honest value for every process in this profile, since nothing here is executed. | The reference collaborations (#919/#920) must set it; the validator treats `isExecutable="true"` as a violation. |

### 5.2 SOSE composition perspective

| # | Finding | Resolution |
|---|---|---|
| S1 | `validate_organization_admission` refuses *any* definition carrying `operational_configs` — "operational policy/calendar/cost references require audited runtime admission" (`organization_admission.py:99`). A profile construct mapping to `OperationalConfigReference` could therefore never be admitted. | No BPMN construct maps to `OperationalConfigReference` in v1. A diagram may cite a policy or calendar as documentation only. |
| S2 | Likewise, `PhysicalPoolRef` is admitted only against a `PhysicalLedgerView`, and refused outright without one (`organization_admission.py:114`). | No BPMN construct maps to a physical pool in v1; resources are not a diagram concern. |
| S3 | Builtin manifests are domain-keyed and attest v1 only; admission refuses `process_version != 1` (`organization_admission.py:176`). | A participant's component reference is resolved as-is; the validator surfaces the refusal rather than defaulting a version. |
| S4 | `statechart_types` must name factories actually registered for the domain (`organization_admission.py:186`). | The profile allows citing `statechart_type` for orientation, and #923 checks the citation, but a diagram never defines or derives a StateChart. |
| S5 | Only `warehouse_fulfillment` currently attests ingress/egress contracts in `builtin_process_manifests()` (#784 A14). Most pilot message flows will therefore fail the three-attestation rule. | Expected and published as diagnostics; the profile forbids fixing manifests to make a diagram pass. |

## 6. Questions answered for v1

Answered by the maintainer on 2026-12-22 (#911, recorded by #940): **v1 keeps the
construct table as written.** Each answer is revisited in v1.1 with pilot evidence.

- **Q1:** are embedded subprocesses (C) worth keeping in v1, or deferred to X until a
  pilot needs one? **Answer: they stay C.**
- **Q2:** timers — is the logical/wall-clock discriminator enough for v1, or should every
  timer be X until a `ScheduledJob` exists for it? **Answer: the discriminator is enough.**
- **Q3:** should message start/catch events be S, or D with the `messageFlow` carrying the
  only contract reference (one mapping site instead of two that can disagree)?
  **Answer: they stay S**, with B4's rule that the event cites the same contract as its
  flow.
