# Trading Company scenario A: customer demand and fulfillment (#919)

- **File:** [`trading-company-customer-demand.bpmn`](trading-company-customer-demand.bpmn),
  BPMN 2.0.2 Collaboration under profile v1 (ADR-0020) and the SOSE extension v1 (#918).
- **Semantic fingerprint:** `sha256:0a3e90c7991ac27e1d8483b45e5165db238cec0030cb0dd97be145bfa751c9b4` (extension §4). `tests/unit/sose/bpmn/test_conformance_fixtures.py` recomputes it: a
  layout-only edit keeps it, and a semantic edit must update it here together with the
  tables below.
- **Path modelled:** `run_customer_demand_path`
  (`src/sose/composition/trading_company_customer.py`): O2C → WF ⇄ WM → Logistics → O2C →
  Payments → R2R, with an external Customer.
- **What this is:** a reviewable model of what the code does today. It is not executed,
  not admitted and promotes nothing. Each message flow states its evidence class, so the
  diagram can look no more mature than the code.

## Participants

| Participant | Kind | `sose:component` | Notes |
|---|---|---|---|
| Customer | external (`sose:external="true"`) | — | No Customer participant exists in the code. |
| Order to Cash | internal | `order_to_cash` / `order_to_cash` | |
| Warehouse Fulfillment | internal | `warehouse_fulfillment` / `warehouse_fulfillment` | |
| Warehouse Management | internal | `warehouse_management` / `warehouse_management` | Only stock owner (TRD-0003 §3.5, ADR-0006). |
| Logistics | internal | `logistics` / `logistics` | |
| Cards and Payments | internal | `cards_payments` / `cards_payments` | |
| Record to Report | internal | `record_to_report` / `record_to_report` | |

Component ids and domains are the `trading_company` `process_components` of
`docs/architecture/canonical-domain-organization-matrix.v1.json`. The matrix leaves owners
unbound, so the file names no `ownerId`. Internal processes hold abstract tasks only, with
no entity states beyond the end-event labels: O2C ends at "Order invoiced" (the sales order
reaches `invoiced`) and Payments at "Payment settled", because settlement is the Payments
handler of A9, not an O2C step. Sequence flows stay inside each pool, so the diagram
implies no global order across domains.

## Classification

The evidence class is `sose:binding/@evidence` on flows that carry a contract, and
`bpmn:documentation` on flows that cannot (the profile admits no annotation or association,
and a binding on a flow that touches an external party is a `CONTRACT_MISMATCH`).

| # | Message flow | Contract | Class | Evidence |
|---|---|---|---|---|
| A1 | Customer → O2C (order) | — | documented, not implemented: the demand is a seeded fixture | `trading_company_customer_stages.py::_seed_customer_fixtures` |
| A2 | O2C → WF | `o2c.fulfillment_requested.v1` | `implemented_not_admitted` | `tests/integration/sose/composition/test_trading_company_customer_path.py` |
| A3 | O2C → WF | `o2c.fulfillment_requested.v2` | `implemented_not_admitted` | `tests/integration/sose/composition/test_pc6_two_real_customer_paths.py` |
| A4 | WF → WM | `warehouse.inventory_reservation_requested.v1` | `implemented_not_admitted` | `test_trading_company_customer_path.py`; `tests/unit/sose/composition/test_organization_boundary_runtime.py` (admitted only with a test-fixture manifest) |
| A5 | WM → WF | `warehouse.inventory_reserved.v1` | `implemented_not_admitted` | `test_trading_company_customer_path.py` |
| A6 | WF → WM | `warehouse.inventory_consumption_requested.v1` | `implemented_not_admitted` | `test_trading_company_customer_path.py` |
| A7 | WF → Logistics | `warehouse.dispatch_ready.v1` | `implemented_not_admitted` | `test_trading_company_customer_path.py` |
| A8 | Logistics → O2C | `logistics.delivery_completed.v1` | `implemented_not_admitted` | `test_trading_company_customer_path.py` |
| A9 | O2C → Payments | `o2c.payment_requested.v1` | `implemented_not_admitted` | `test_trading_company_customer_path.py` |
| A10 | Payments → R2R | `accounting.entry_requested.v1` | `implemented_not_admitted` | `test_trading_company_customer_path.py`; `tests/integration/sose/composition/test_trading_company_postings.py` |
| A11 | settlement, inside Payments | intent `composition.settle_customer_payment`, not a contract | implemented, **not a boundary message**: no message flow is drawn | task `PAY_settle` in the Cards and Payments pool documents it: the intent is the `cards_payments` handler of A9 (`trading_company_customer.py`) and drives `card_payment` to `settled` under the `cards_payments.authorization_settlement` guard (`trading_company_finance_intents.py`), capturing the payment on the way through `reconcile_capture_and_schedule_settlement`, so `PAY_settle` also covers `PAY_capture`; `src/sose/composition/bindings.py`; `tests/integration/sose/composition/test_durable_settlement_binding.py` |
| A12 | Payments → O2C | `payments.settlement_completed.v1` | `documented_not_implemented` | TRD-0003 §3.4; absent from `src/` and `tests/` |
| A13 | O2C → Customer (delivery, invoice); Customer → Payments | — | hypothetical | no Customer participant in the code |

No flow is classified `implemented_tested`, because none is admissible today (mapping
contract #917 §5). Every contract above, and its test path, was checked to exist; A12's
contract appears only in TRD-0003 and the profile.

## Expected validation result

Run the #923 validator with the builtin catalog and manifests and the real
`trading_company_customer._registry`. Components come from the matrix, with one owner per
component and a registered StateChart where the domain has one; both are assumptions,
because no `OrganizationDefinition` exists for this organization. The result is
**`INVALID`**, which reproduces the state of the code:

| Element | Code | Cause (admission's or the resolver's own message) |
|---|---|---|
| `A2`, `A3`, `A7`, `A8` | `NOT_ADMITTED` | cyclic organizational boundary requires liveness admission: the cycle O2C → WF → Logistics → O2C, reported on each of its flows (mapping contract M8) |
| `A4`, `A5`, `A6` | `NOT_ADMITTED` | the same refusal for the cycle WF ⇄ WM |
| `A3` | `CONTRACT_MISMATCH` | warehouse_fulfillment declares ingress of `o2c.fulfillment_requested` at [1], not v2: no manifest attests v2 |
| `A2`, `A3` | `NOT_ADMITTED` | missing egress manifest for order_to_cash: no manifest attests `o2c.fulfillment_requested` egress |
| `A4`, `A6` | `NOT_ADMITTED` | missing ingress manifest for warehouse_management |
| `A5` | `NOT_ADMITTED` | missing egress manifest for warehouse_management |
| `A7`, `A8`, `A9`, `A10` | `NOT_ADMITTED` | an endpoint's component is refused because its domain registers no StateChart: Logistics for A7 and A8, Payments for A9 and A10 |
| `P_logistics`, `P_cards_payments`, `P_record_to_report` | `NOT_ADMITTED` | unregistered StateChart for the domain |
| `A12` | `INCOMPLETE_EVIDENCE` (warning) | documented only: reported, not checked |

Warehouse Fulfillment, Warehouse Management and Order to Cash (which declares its
registered StateCharts since #964) are admissible on their own. The pinned
result, with a message fragment per finding, is
`tests/fixtures/bpmn/conformance/expected.json` (#924); a test checks that this table names
the same elements and codes.

## Review checklist

**BPM**

- [x] One collaboration and one pool per participant. The Customer is a black box with no
  process.
- [x] Message flows connect pools only (profile review B1). Sequence flows never cross a
  pool.
- [x] Every process is `isExecutable="false"`. No gateway, so no probability is implied.
- [x] DI is present for every pool, flow node, sequence flow and message flow.
  Round-tripped through `bpmn-moddle` 10.4.0 with no warnings; the committed file is the
  tool's output and a fixed point of it.

**SOSE**

- [x] Every internal participant names `componentId` and `domain`. No owner is inferred
  from a pool name or label.
- [x] Every implemented message flow names the exact `name.vN`; v1 and v2 of
  `o2c.fulfillment_requested` are two flows.
- [x] A11 is a documented task in the Cards and Payments pool, with no message flow.
- [x] No hypothetical or documented flow is classified as implemented.
- [x] No manifest, registry or PC criterion changed.

## Limits

- Not validated against the OMG XSDs: they are not vendored (#934, D2 pending).
- Opened only through `bpmn-moddle`, with no GUI modeller.
- The layout is generated: legible, not hand-tuned.
