# BPMN-SOSE mapping contract v1 (#917)

- **Status:** Specification under the accepted ADR-0020; the validator that enforces it is
  #922/#923.
- **Profile:** [`bpmn-sose-modeling-profile-v1.md`](bpmn-sose-modeling-profile-v1.md). This
  document details two of its S rows: internal `participant` → `ProcessComponent`, and
  `messageFlow` / `message` → `BoundaryBinding`.
- **Scope:** a mapping is a *static reference* from a diagram element to a SOSE object that
  already exists. Mapping never creates, registers, renames, attests or admits anything.
  No `.bpmn` is executed or interpreted at runtime. The mapping replaces neither
  `OrganizationDefinition`, `validate_organization_admission`, `BoundaryConsumerRegistry`,
  `ProcessManifest` nor the durable boundary protocol (ADR-0006/0008/0009).

Every rule below cites the code that imposes it today as `path::symbol`, or is marked
**profile restriction** when it is new to this profile. A test checks that each cited
symbol exists (`tests/unit/sose/bpmn/test_mapping_contract_doc.py`).

## 1. Participants

| Rule | Statement | Enforced today by |
|---|---|---|
| P1 | An internal participant maps to exactly one `ProcessComponent`, named by an explicit component reference (the `sose:component` extension of #918). The pool name, a lane or a label never names it. | **profile restriction**; the target type is `src/sose/composition/organization.py::ProcessComponent` |
| P2 | The referenced component's `component_id`, `domain`, `owner_id`, `statechart_types` and `process_version` come from the component, never from the diagram. | `src/sose/composition/organization.py::ProcessComponent` |
| P3 | Two participants referencing the same `component_id` is a violation; so is an internal participant without a reference. | **profile restriction**, mirroring `src/sose/composition/organization.py::_unique` on component ids |
| P4 | `(domain, owner_id)` is the durable process identity: two participants whose components share it is a violation. | `src/sose/composition/organization.py::_unique` ("durable process owner") |
| P5 | An external (black-box) participant declares `sose:external="true"`, has no `processRef` and maps to nothing. Its message flows are documentation only. | **profile restriction** |
| P6 | The component's domain must have an audited manifest at process v1, and its cited StateCharts must be registered. The mapping resolves the reference as-is and reports a refusal; it never defaults a version. | `src/sose/composition/organization_admission.py::_validated_manifest` |

## 2. Message flows and messages

A mapped message flow is the tuple `(producer_id, consumer_id, contract_name,
contract_version)` of `src/sose/composition/organization.py::BoundaryBinding`.

| Rule | Statement | Enforced today by |
|---|---|---|
| M1 | Both endpoints of the message flow must resolve to internal participants (profile review B1). A message flow attached to an inner activity or event, or touching an external participant, is conformant BPMN but unmapped. | **profile restriction** |
| M2 | The flow's `message` names the versioned contract `name.vN` explicitly. A prose label is not a contract. | **profile restriction**; the binding requires a positive integer version (`src/sose/composition/organization.py::BoundaryBinding`) |
| M3 | The version is exact. A `v2` reference never falls back to `v1` evidence, and vice versa. | ADR-0008 decision 3; `src/sose/composition/organization_admission.py::_require_boundary_attested` |
| M4 | Producer and consumer are different components. | `src/sose/composition/organization.py::BoundaryBinding` |
| M5 | The same `(producer, consumer, contract, version)` appears at most once. | `src/sose/composition/organization.py::_validate_boundaries` |
| M6 | A mapped flow needs three attestations: egress on the producer's manifest, ingress on the consumer's manifest (each with its evidence flag and `contract_provenance`), and a consumer handler registered for the exact source/destination/contract/version. A destination-only handler does not count. | `src/sose/composition/organization_admission.py::_require_boundary_attested`; `src/sose/composition/boundary.py::BoundaryConsumerRegistry` (`contracts_for_source`) |
| M7 | Each domain may appear in at most one boundary-carrying component. | `src/sose/composition/organization_admission.py::_reject_shared_boundary_domains` |
| M8 | A cycle among mapped flows is reported `NOT_ADMITTED`, naming the cycle; the mapping does not break, hide or reorder it. | `src/sose/composition/organization_admission.py::boundary_cycle`, the public seam admission and the BPMN bridge share (#940) |
| M9 | A message start/catch/end event that cites a contract must cite the same one as its message flow (profile Q3, answered for v1: both sites stay). | **profile restriction** |

Admission raises at its first failure. The validator instead reports *every* diagnostic of
a flow, so one row of §5 can carry several codes.

The model only *references* the boundary protocol. Publication, claims, ACKs, retries and
certified business effects stay in `src/sose/composition/boundary.py::BoundaryService` and
the organization boundary router; the mapping never asserts that a message was delivered.

## 3. Edge cases found in the code

| Case | What the code does | Rule | Expected diagnostics |
|---|---|---|---|
| E1 — wire domain `procure_to_pay` × catalog `p2p` | The replenishment registry registers handlers under `procure_to_pay` (`src/sose/composition/trading_company_replenishment.py::_registry`); the catalog and the matrix use `p2p`, and the matrix records the alias in `boundary_domain_aliases` (#784 D12). | M6: the lookup uses the component's catalog domain, so no handler is found. The mapping never renames either side. | `CONTRACT_MISMATCH` (message prefix "wire domain alias"), `CONSUMER_NOT_REGISTERED` |
| E2 — `o2c.fulfillment_requested.v2` executed but not attested | The customer path publishes v2 (`tests/integration/sose/composition/test_pc6_two_real_customer_paths.py`), and a handler exists for v2 (`src/sose/composition/trading_company_customer.py::_registry`), but no manifest attests v2. | M3, M6: v1 attestation is not inherited. | `EGRESS_NOT_ATTESTED`, `INGRESS_NOT_ATTESTED` |
| E3 — customer settlement | Payment ↔ journal is bound by `src/sose/composition/bindings.py::CustomerSettlementBinding` through `SettlementBindingService`, inside the `composition.settle_customer_payment` intent, and is checked by `tests/integration/sose/composition/test_durable_settlement_binding.py`. It is not a boundary message. | Only `o2c.payment_requested.v1` (O2C → Payments) is a boundary message and maps per M6. A message flow drawn for the settlement itself has no contract. | `NOT_A_BOUNDARY_MESSAGE` |
| E4 — boundary cycles | WF ↔ WM, O2C → WF → Logistics → O2C (customer) and WM ↔ P2P (replenishment) are cycles. | M8 | `NOT_ADMITTED` on each flow of the cycle |
| E5 — one domain in two boundary components | Rejected until registration is owner-qualified. | M7 | `SHARED_BOUNDARY_DOMAIN` |

## 4. Diagnostic codes

This section first proposed one code per rule for #922. The validator (#922/#923) instead
reports the eight codes of the #914 catalogue (`sose.modeling.bpmn.diagnostics.CODES`), so
"one code per rule" does not hold literally, in either direction: P1 has two finer names,
and one #914 code covers several rules. What keeps each violation distinguishable is its
message, which names the rule it breaks (for example `(M4)`, `(P3)`, or the wire-alias
prefix below). The fold is also stated in `sose.modeling.bpmn.resolution`'s docstring.

### 4.1 The codes reported

| Code | Rules | Meaning |
|---|---|---|
| `UNRESOLVED_COMPONENT` | P1, P2 | No or unknown component reference, a domain outside the catalog, or a `processVersion` / `statechartType` claim the component contradicts. |
| `OWNERSHIP_VIOLATION` | P2, P3, P4, P5 | A shared component or durable process owner, an external participant with a process, or a `domain` / `ownerId` claim that disagrees. |
| `UNRESOLVED_CONTRACT` | M2, E3 | No `sose:binding` between internal participants, or a contract no manifest or handler knows at any version. |
| `CONTRACT_MISMATCH` | M1, M3, M4, M5, M6, M9, E1 | A contract that exists but at another version, direction or source domain; an endpoint that is not an internal participant; a self-boundary; a repeated binding; a message event that cites a contract its flows do not bind; a handler under a wire domain alias. |
| `NOT_ADMITTED` | P6, M3, M6, M7, M8 | Admission refuses the component, the flow, a cycle or the whole candidate, with admission's own message. |

Two components that share `(domain, owner_id)` are reported twice, once per layer: P4's
`OWNERSHIP_VIOLATION` on each participant, and admission's `NOT_ADMITTED` "duplicate durable
process owner" on the collaboration, because resolved participants stay in the admission
candidate (#940).

`INCOMPLETE_EVIDENCE` applies the evidence classes of extension §2.1 rather than a rule
here: an executed claim without a source-qualified handler, an `implemented_tested` claim
admission refuses, a warning for flows classified hypothetical or documented only, and a
warning for an `implemented_not_admitted` claim that admission accepts (a stale label,
#940). `INVALID_BPMN` and `UNSUPPORTED_CONSTRUCT` come from the parser.

**The wire domain alias (E1) has no code of its own.** It is reported as
`CONTRACT_MISMATCH` whose message starts with "wire domain alias (E1, WIRE_DOMAIN_ALIAS)"
(maintainer decision, 2026-12-22, #940). `WIRE_DOMAIN_ALIAS` is a message prefix, not a
diagnostic code.

**A message catch event without a message flow** (profile §2) is diagnosed under M9: a
message start or catch event that cites a contract no incoming message flow of its
participant binds is `CONTRACT_MISMATCH`, and so is a throw or end event without a
matching outgoing flow. A message event that cites no contract maps nothing and is not
checked.

### 4.2 Finer names used in §3 and §5

§3 and §5 keep finer names, so that a row says which condition fails. Each is reported as
the code in its last column.

| Name | Rule | Reported as |
|---|---|---|
| `PARTICIPANT_WITHOUT_COMPONENT` | P1 | `UNRESOLVED_COMPONENT` |
| `UNKNOWN_COMPONENT` | P1 | `UNRESOLVED_COMPONENT` |
| `DUPLICATE_COMPONENT_REFERENCE` | P3 | `OWNERSHIP_VIOLATION` |
| `DUPLICATE_PROCESS_OWNER` | P4 | `OWNERSHIP_VIOLATION` on each participant, and also admission's `NOT_ADMITTED` "duplicate durable process owner" on the collaboration: both layers report it |
| `EXTERNAL_PARTICIPANT_WITH_PROCESS` | P5 | `OWNERSHIP_VIOLATION` |
| `COMPONENT_NOT_ADMISSIBLE` | P6 | `NOT_ADMITTED` on the participant (missing manifest, unsupported process version or unregistered StateChart) |
| `MESSAGE_FLOW_ENDPOINT_NOT_PARTICIPANT` | M1 | `CONTRACT_MISMATCH` |
| `MESSAGE_WITHOUT_CONTRACT` | M2 | `UNRESOLVED_CONTRACT` |
| `SELF_BOUNDARY` | M4 | `CONTRACT_MISMATCH` |
| `DUPLICATE_BOUNDARY` | M5 | `CONTRACT_MISMATCH` |
| `EGRESS_NOT_ATTESTED` | M3, M6 | `NOT_ADMITTED`; `CONTRACT_MISMATCH` when the producer declares another version or direction |
| `INGRESS_NOT_ATTESTED` | M3, M6 | `NOT_ADMITTED`; `CONTRACT_MISMATCH` when the consumer declares another version or direction |
| `CONSUMER_NOT_REGISTERED` | M6 | `NOT_ADMITTED`; `CONTRACT_MISMATCH` when a handler exists for another source domain or version |
| `CONTRACT_MISMATCH` | E1 | itself, with the "wire domain alias" message prefix |
| `SHARED_BOUNDARY_DOMAIN` | M7 | `NOT_ADMITTED` on the collaboration |
| `NOT_ADMITTED` | M8 | itself, on each flow of the cycle, naming the cycle |
| `EVENT_CONTRACT_DISAGREES` | M9 | `CONTRACT_MISMATCH` |
| `NOT_A_BOUNDARY_MESSAGE` | E3 | `UNRESOLVED_CONTRACT`: a flow drawn for it names no binding, or a contract nothing knows |

The validator folds these rules into the eight #914 codes (#922, #923). Each code has a
committed conformance fixture in `tests/fixtures/bpmn/conformance/`, and
`expected.json` there pins its result and the result of both pilots (#924).

## 5. Trading Company registrations × expected mapping

The rows below are generated by `mapping_rows()` in
`scripts/organization_assets_audit_tables.py` from the twelve `boundary_registrations` of
`canonical-domain-organization-matrix.v1.json`, the builtin manifests and the two pilot
registries. The test regenerates them and fails if this table differs. P6 is computed per
domain, as admission of that domain alone (the matrix names no StateChart), and M7 from the
organization's `process_components`; M7 fires on no row today.

A row is `mapped` only when it carries no diagnostic. Today **none is**: every pilot message
flow is reported, and a faithful collaboration of either scenario is valid BPMN that is not
admissible SOSE.

| Flow | Producer | Consumer | Contract | Result | Diagnostics |
|---|---|---|---|---|---|
| `trading_customer` | `order_to_cash` | `warehouse_fulfillment` | `o2c.fulfillment_requested.v1` | unmapped | `COMPONENT_NOT_ADMISSIBLE`, `EGRESS_NOT_ATTESTED`, `NOT_ADMITTED` |
| `trading_customer` | `order_to_cash` | `warehouse_fulfillment` | `o2c.fulfillment_requested.v2` | unmapped | `COMPONENT_NOT_ADMISSIBLE`, `EGRESS_NOT_ATTESTED`, `INGRESS_NOT_ATTESTED`, `NOT_ADMITTED` |
| `trading_customer` | `warehouse_fulfillment` | `warehouse_management` | `warehouse.inventory_reservation_requested.v1` | unmapped | `INGRESS_NOT_ATTESTED`, `NOT_ADMITTED` |
| `trading_customer` | `warehouse_management` | `warehouse_fulfillment` | `warehouse.inventory_reserved.v1` | unmapped | `EGRESS_NOT_ATTESTED`, `NOT_ADMITTED` |
| `trading_customer` | `warehouse_fulfillment` | `warehouse_management` | `warehouse.inventory_consumption_requested.v1` | unmapped | `INGRESS_NOT_ATTESTED`, `NOT_ADMITTED` |
| `trading_customer` | `warehouse_fulfillment` | `logistics` | `warehouse.dispatch_ready.v1` | unmapped | `COMPONENT_NOT_ADMISSIBLE`, `INGRESS_NOT_ATTESTED`, `NOT_ADMITTED` |
| `trading_customer` | `logistics` | `order_to_cash` | `logistics.delivery_completed.v1` | unmapped | `COMPONENT_NOT_ADMISSIBLE`, `EGRESS_NOT_ATTESTED`, `INGRESS_NOT_ATTESTED`, `NOT_ADMITTED` |
| `trading_customer` | `order_to_cash` | `cards_payments` | `o2c.payment_requested.v1` | unmapped | `COMPONENT_NOT_ADMISSIBLE`, `EGRESS_NOT_ATTESTED`, `INGRESS_NOT_ATTESTED` |
| `trading_customer` | `cards_payments` | `record_to_report` | `accounting.entry_requested.v1` | unmapped | `COMPONENT_NOT_ADMISSIBLE`, `EGRESS_NOT_ATTESTED`, `INGRESS_NOT_ATTESTED` |
| `trading_replenishment` | `warehouse_management` | `p2p` | `warehouse.replenishment_requested.v1` | unmapped | `COMPONENT_NOT_ADMISSIBLE`, `CONTRACT_MISMATCH`, `EGRESS_NOT_ATTESTED`, `INGRESS_NOT_ATTESTED`, `CONSUMER_NOT_REGISTERED`, `NOT_ADMITTED` |
| `trading_replenishment` | `p2p` | `warehouse_management` | `p2p.inventory_receipt_ready.v1` | unmapped | `COMPONENT_NOT_ADMISSIBLE`, `CONTRACT_MISMATCH`, `EGRESS_NOT_ATTESTED`, `INGRESS_NOT_ATTESTED`, `CONSUMER_NOT_REGISTERED`, `NOT_ADMITTED` |
| `trading_replenishment` | `p2p` | `record_to_report` | `accounting.entry_requested.v1` | unmapped | `COMPONENT_NOT_ADMISSIBLE`, `CONTRACT_MISMATCH`, `EGRESS_NOT_ATTESTED`, `INGRESS_NOT_ATTESTED`, `CONSUMER_NOT_REGISTERED` |

## 6. Limits

- The generator re-states the three attestation conditions of
  `_require_boundary_attested` instead of calling it, because admission stops at the first
  failure. The two can drift; #923 is where an equivalence test against
  `validate_organization_admission` belongs.
- §5 covers only the registrations the matrix records. TRD-0003 §3.4 messages that exist
  nowhere in `src/` or `tests/` (`payments.settlement_completed.v1`,
  `warehouse.inventory_available.v1`) are hypothetical and are left to #919/#920.
- §5 uses the finer names of §4.2; the validator reports their #914 codes (§4.1), and its
  equivalence test against `validate_organization_admission` lives in
  `tests/unit/sose/bpmn/test_admission_bridge.py`.
- Nothing here changes a manifest, registers a contract, changes the wire alias or
  certifies liveness (#917 §4).
