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
| M8 | A cycle among mapped flows is reported `NOT_ADMITTED`, naming the cycle; the mapping does not break, hide or reorder it. | `src/sose/composition/organization_admission.py::_reject_unadmitted_cycles` |
| M9 | A message start/catch/end event that cites a contract must cite the same one as its message flow (profile Q3, still open; v1 keeps both sites). | **profile restriction** |

Admission raises at its first failure. The validator instead reports *every* diagnostic of
a flow, so one row of §5 can carry several codes.

The model only *references* the boundary protocol. Publication, claims, ACKs, retries and
certified business effects stay in `src/sose/composition/boundary.py::BoundaryService` and
the organization boundary router; the mapping never asserts that a message was delivered.

## 3. Edge cases found in the code

| Case | What the code does | Rule | Expected diagnostics |
|---|---|---|---|
| E1 — wire domain `procure_to_pay` × catalog `p2p` | The replenishment registry registers handlers under `procure_to_pay` (`src/sose/composition/trading_company_replenishment.py::_registry`); the catalog and the matrix use `p2p`, and the matrix records the alias in `boundary_domain_aliases` (#784 D12). | M6: the lookup uses the component's catalog domain, so no handler is found. The mapping never renames either side. | `WIRE_DOMAIN_ALIAS`, `CONSUMER_NOT_REGISTERED` |
| E2 — `o2c.fulfillment_requested.v2` executed but not attested | The customer path publishes v2 (`tests/integration/sose/composition/test_pc6_two_real_customer_paths.py`), and a handler exists for v2 (`src/sose/composition/trading_company_customer.py::_registry`), but no manifest attests v2. | M3, M6: v1 attestation is not inherited. | `EGRESS_NOT_ATTESTED`, `INGRESS_NOT_ATTESTED` |
| E3 — customer settlement | Payment ↔ journal is bound by `src/sose/composition/bindings.py::CustomerSettlementBinding` through `SettlementBindingService`, inside the `composition.settle_customer_payment` intent, and is checked by `tests/integration/sose/composition/test_durable_settlement_binding.py`. It is not a boundary message. | Only `o2c.payment_requested.v1` (O2C → Payments) is a boundary message and maps per M6. A message flow drawn for the settlement itself has no contract. | `NOT_A_BOUNDARY_MESSAGE` |
| E4 — boundary cycles | WF ↔ WM, O2C → WF → Logistics → O2C (customer) and WM ↔ P2P (replenishment) are cycles. | M8 | `NOT_ADMITTED` on each flow of the cycle |
| E5 — one domain in two boundary components | Rejected until registration is owner-qualified. | M7 | `SHARED_BOUNDARY_DOMAIN` |

## 4. Diagnostic codes (proposed for #922)

#914 has not defined its catalogue yet. These are the codes this contract needs; #922 may
rename them, but must keep one code per rule so that each violation stays distinguishable.

| Code | Rule | Meaning |
|---|---|---|
| `PARTICIPANT_WITHOUT_COMPONENT` | P1 | Internal participant with no component reference. |
| `UNKNOWN_COMPONENT` | P1 | The reference names no component of the organization. |
| `DUPLICATE_COMPONENT_REFERENCE` | P3 | Two participants reference the same component. |
| `DUPLICATE_PROCESS_OWNER` | P4 | Two components share `(domain, owner_id)`. |
| `EXTERNAL_PARTICIPANT_WITH_PROCESS` | P5 | External participant with a `processRef` or a component reference. |
| `COMPONENT_NOT_ADMISSIBLE` | P6 | Missing manifest, unsupported process version or unregistered StateChart, with the admission message. |
| `MESSAGE_FLOW_ENDPOINT_NOT_PARTICIPANT` | M1 | An endpoint is not an internal participant. |
| `MESSAGE_WITHOUT_CONTRACT` | M2 | No versioned contract reference. |
| `SELF_BOUNDARY` | M4 | Producer and consumer are the same component. |
| `DUPLICATE_BOUNDARY` | M5 | The same tuple appears twice. |
| `EGRESS_NOT_ATTESTED` | M3, M6 | The producer's manifest does not attest the exact contract version. |
| `INGRESS_NOT_ATTESTED` | M3, M6 | The consumer's manifest does not attest the exact contract version. |
| `CONSUMER_NOT_REGISTERED` | M6 | No source-qualified handler for the exact tuple. |
| `WIRE_DOMAIN_ALIAS` | E1 | A registration uses a wire domain that differs from the catalog domain. |
| `SHARED_BOUNDARY_DOMAIN` | M7 | A domain appears in more than one boundary-carrying component. |
| `NOT_ADMITTED` | M8 | The flow is part of a boundary cycle; the diagnostic names the cycle. |
| `EVENT_CONTRACT_DISAGREES` | M9 | A message event cites a different contract from its flow. |
| `NOT_A_BOUNDARY_MESSAGE` | E3 | A flow drawn for an interaction that SOSE implements without a boundary message. |

The validator folds these rules into the eight #914 codes (#922, #923). Each code has a
committed conformance fixture in `tests/fixtures/bpmn/conformance/`, and
`expected.json` there pins its result and the result of both pilots (#924).

## 5. Trading Company registrations × expected mapping

The rows below are generated by `mapping_rows()` in
`scripts/organization_assets_audit_tables.py` from the twelve `boundary_registrations` of
`canonical-domain-organization-matrix.v1.json`, the builtin manifests and the two pilot
registries. The test regenerates them and fails if this table differs.

A row is `mapped` only when it carries no diagnostic. Today **none is**: every pilot message
flow is reported, and a faithful collaboration of either scenario is valid BPMN that is not
admissible SOSE.

| Flow | Producer | Consumer | Contract | Result | Diagnostics |
|---|---|---|---|---|---|
| `trading_customer` | `order_to_cash` | `warehouse_fulfillment` | `o2c.fulfillment_requested.v1` | unmapped | `EGRESS_NOT_ATTESTED`, `NOT_ADMITTED` |
| `trading_customer` | `order_to_cash` | `warehouse_fulfillment` | `o2c.fulfillment_requested.v2` | unmapped | `EGRESS_NOT_ATTESTED`, `INGRESS_NOT_ATTESTED`, `NOT_ADMITTED` |
| `trading_customer` | `warehouse_fulfillment` | `warehouse_management` | `warehouse.inventory_reservation_requested.v1` | unmapped | `INGRESS_NOT_ATTESTED`, `NOT_ADMITTED` |
| `trading_customer` | `warehouse_management` | `warehouse_fulfillment` | `warehouse.inventory_reserved.v1` | unmapped | `EGRESS_NOT_ATTESTED`, `NOT_ADMITTED` |
| `trading_customer` | `warehouse_fulfillment` | `warehouse_management` | `warehouse.inventory_consumption_requested.v1` | unmapped | `INGRESS_NOT_ATTESTED`, `NOT_ADMITTED` |
| `trading_customer` | `warehouse_fulfillment` | `logistics` | `warehouse.dispatch_ready.v1` | unmapped | `INGRESS_NOT_ATTESTED`, `NOT_ADMITTED` |
| `trading_customer` | `logistics` | `order_to_cash` | `logistics.delivery_completed.v1` | unmapped | `EGRESS_NOT_ATTESTED`, `INGRESS_NOT_ATTESTED`, `NOT_ADMITTED` |
| `trading_customer` | `order_to_cash` | `cards_payments` | `o2c.payment_requested.v1` | unmapped | `EGRESS_NOT_ATTESTED`, `INGRESS_NOT_ATTESTED` |
| `trading_customer` | `cards_payments` | `record_to_report` | `accounting.entry_requested.v1` | unmapped | `EGRESS_NOT_ATTESTED`, `INGRESS_NOT_ATTESTED` |
| `trading_replenishment` | `warehouse_management` | `p2p` | `warehouse.replenishment_requested.v1` | unmapped | `WIRE_DOMAIN_ALIAS`, `EGRESS_NOT_ATTESTED`, `INGRESS_NOT_ATTESTED`, `CONSUMER_NOT_REGISTERED`, `NOT_ADMITTED` |
| `trading_replenishment` | `p2p` | `warehouse_management` | `p2p.inventory_receipt_ready.v1` | unmapped | `WIRE_DOMAIN_ALIAS`, `EGRESS_NOT_ATTESTED`, `INGRESS_NOT_ATTESTED`, `CONSUMER_NOT_REGISTERED`, `NOT_ADMITTED` |
| `trading_replenishment` | `p2p` | `record_to_report` | `accounting.entry_requested.v1` | unmapped | `WIRE_DOMAIN_ALIAS`, `EGRESS_NOT_ATTESTED`, `INGRESS_NOT_ATTESTED`, `CONSUMER_NOT_REGISTERED` |

## 6. Limits

- The generator re-states the three attestation conditions of
  `_require_boundary_attested` instead of calling it, because admission stops at the first
  failure. The two can drift; #923 is where an equivalence test against
  `validate_organization_admission` belongs.
- §5 covers only the registrations the matrix records. TRD-0003 §3.4 messages that exist
  nowhere in `src/` or `tests/` (`payments.settlement_completed.v1`,
  `warehouse.inventory_available.v1`) are hypothetical and are left to #919/#920.
- Diagnostic codes are proposed, not implemented: no parser exists until #922.
- Nothing here changes a manifest, registers a contract, changes the wire alias or
  certifies liveness (#917 §4).
