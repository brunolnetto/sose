# Trading Company scenario B: replenishment (#920)

- **File:** [`trading-company-replenishment.bpmn`](trading-company-replenishment.bpmn), BPMN
  2.0.2 Collaboration under profile v1 (ADR-0020) and the SOSE extension v1 (#918).
- **Path modelled:** `run_replenishment_path`
  (`src/sose/composition/trading_company_replenishment.py`): WM → P2P → WM, and P2P → R2R,
  with an external Supplier.
- **What this is:** a reviewable model of what the code does today. It is not executed,
  not admitted and promotes nothing. It shows openly what the code does **not** have: no
  temporal trigger, no Supplier, and the wire domain `procure_to_pay`.

## Participants

| Participant | Kind | `sose:component` | Notes |
|---|---|---|---|
| Warehouse Management | internal | `warehouse_management` / `warehouse_management` | Only stock owner (ADR-0006). |
| Procure to Pay | internal | `p2p` / `p2p` | Catalog domain. The code's wire domain is `procure_to_pay` (see below). |
| Supplier | external (`sose:external="true"`) | — | No Supplier participant exists in the code. |
| Record to Report | internal | `record_to_report` / `record_to_report` | |
| Warehouse Fulfillment | internal | `warehouse_fulfillment` / `warehouse_fulfillment` | Drawn only as the consumer of B7 (TRD-0003 §3.5 step 3). It takes no part in this path. |

Component ids and domains are the `trading_company` `process_components` of the canonical
matrix. No `ownerId` is written, because the matrix leaves owners unbound.

### The `procure_to_pay` × `p2p` divergence

`trading_company_replenishment._registry` registers B1, B5 and B6 under the wire domain
`procure_to_pay`. The catalog and the matrix name the domain `p2p`, and the matrix records
the alias in `boundary_domain_aliases` (#784 D12). The participant references the catalog
domain, and the pool and each flow document the divergence. Nothing renames either side.

## Classification

| # | Interaction | Contract | Class | Evidence |
|---|---|---|---|---|
| B1 | WM → P2P | `warehouse.replenishment_requested.v1` | `implemented_not_admitted`; published by the composition fixture, not by a StateChart transition or `ScheduledJob`; wire domain `procure_to_pay` | `trading_company_replenishment.py::run_replenishment_path`; `tests/integration/sose/composition/test_trading_company_replenishment_path.py` |
| B2 | replenishment trigger (start timer of WM) | — | hypothetical: `p2p.seed_happy_path(schedule=False)`, no `ScheduledJob` | `trading_company_replenishment.py`. The timer is `sose:timer clock="logical"` with no `jobId`, so it maps to no job. |
| B3 | P2P → Supplier (purchase order) | — | documented (TRD-0003 ownership "purchase order / supplier obligation → P2P"), not implemented as an interaction | no Supplier participant |
| B4 | Supplier → P2P (delivery, invoice) | — | hypothetical | — |
| B5 | P2P → WM | `p2p.inventory_receipt_ready.v1` | `implemented_not_admitted`; forms a cycle with B1 | `test_trading_company_replenishment_path.py`, including replay without duplicated stock |
| B6 | P2P → R2R | `accounting.entry_requested.v1` | `implemented_not_admitted`; consumed in R2R by the intent `composition.post_replenishment_journal` (task `R2R_post`), which runs `r2r.submit_and_post_journal` | `test_trading_company_replenishment_path.py` |
| B7 | WM → WF | `warehouse.inventory_available.v1` | `documented_not_implemented` | TRD-0003 §3.4 and §3.5; absent from `src/` and `tests/` |

B1, B5 and B6 carry the exact contract. B3 and B4 touch the external Supplier, so they carry
their class in `bpmn:documentation`. B2's class is in its documentation, because the
extension has no evidence attribute on timers. Inventory ownership stays in WM.

## Expected validation result

Run the #923 validator with the builtin catalog and manifests and the real
`trading_company_replenishment._registry`. Components come from the matrix, with the same
assumptions as scenario A. The result is **`INVALID`**:

| Element | Code | Cause |
|---|---|---|
| B1 | `UNRESOLVED_CONTRACT` | no manifest or `p2p` handler knows `warehouse.replenishment_requested`: the handler sits under `procure_to_pay` |
| B5 | `CONTRACT_MISMATCH` + `INCOMPLETE_EVIDENCE` | warehouse_management handles `p2p.inventory_receipt_ready.v1` only for another source domain (`procure_to_pay`), not `p2p` |
| B6 | `CONTRACT_MISMATCH` + `INCOMPLETE_EVIDENCE` | record_to_report handles `accounting.entry_requested.v1` only for another source domain, not `p2p` |
| P2P, R2R | `NOT_ADMITTED` | unregistered StateChart for the domain |
| B7 | `INCOMPLETE_EVIDENCE` (warning) | documented only: reported, not checked |

The alias therefore surfaces as a divergence on every implemented flow, rather than being
hidden. The B1/B5 cycle is **not** reported here: flows that already fail resolution stay
out of the admission candidate (#923). It would surface as `NOT_ADMITTED` once the alias is
resolved, as the #917 table records. #924 pins this result in CI.

## Review checklist

**BPM**

- [x] One collaboration and one pool per participant. The Supplier is a black box with no
  process.
- [x] Message flows connect pools only, and no sequence flow crosses a pool.
- [x] Every process is `isExecutable="false"`, with no gateways. The timer states its clock.
- [x] Complete DI. Round-tripped through `bpmn-moddle` 10.4.0 with no warnings; the
  committed file is the tool's output and a fixed point of it.

**SOSE**

- [x] The `p2p` participant maps to the catalog domain; the wire alias is documented as a
  divergence and surfaces in validation.
- [x] B2, B3, B4 and B7 are hypothetical or documented. B1, B5 and B6 carry the exact
  contract.
- [x] Inventory ownership stays in WM (ADR-0006).
- [x] No `ScheduledJob`, Supplier participant or contract was created, and nothing was
  renamed.

## Limits

- Not validated against the OMG XSDs: they are not vendored (#934, D2 pending).
- Opened only through `bpmn-moddle`, with no GUI modeller.
- The WF participant exists only for B7. It is outside #920's pool list, and it is kept
  because TRD-0003 names WF as the consumer.
- The layout is generated: legible, not hand-tuned.
