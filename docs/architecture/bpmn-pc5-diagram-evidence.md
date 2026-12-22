# PC5 diagram evidence: Mermaid stays the criterion (#921)

- **Status:** Decided by the maintainer on 2026-12-22 (#921). This note records the
  decision; it changes no criterion.
- **Subject:** the PC5 item "Mermaid end-to-end process diagram"
  (`process-canonical-roadmap.md`, PC5 completion contract) and the evidence it is read
  from, `ProcessEvidence.PROCESS_DIAGRAM`, which points at each process's
  `specification.md` (`src/sose/examples/process_manifest.py`). Both stay as they are.
- **Related:** [ADR-0020](decisions/adr-0020-bpmn-collaboration-modeling-profile.md)
  decision 5, [BPMN-SOSE modelling profile v1](bpmn-sose-modeling-profile-v1.md), umbrella
  #911, sub-umbrella #913.

## Decision

**Mermaid stays the PC5 diagram criterion.** A BPMN 2.0.2 collaboration under ADR-0020
counts only as supplementary evidence. It may be cited next to a process's Mermaid
diagram, never in its place. It satisfies no PC5 item, moves no process on the PC0–PC6
ladder, and admits nothing. No versioned proposal to change PC5 is opened now.

## Why

- **Granularity.** PC5 asks for an end-to-end diagram of one process, drawn per domain
  in its `specification.md`. A collaboration models what passes *between* components of
  an organization. The two are not substitutes.
- **Cost.** A `.bpmn` file needs the tooling and fingerprint discipline of #918 (file
  identity, semantic fingerprint, a `bpmn-moddle` round trip, complete DI) and the CI
  consistency checks of #924. A Mermaid block inside Markdown needs none of that.
- **No gain yet.** No process has reached the point where BPMN would add evidence that
  Mermaid cannot carry.

## Evidence: the two pilots

| Pilot | What it models | What it shows for PC5 |
|---|---|---|
| Scenario A, customer demand (#919, PR #938: [`trading-company-customer-demand.md`](../organizational/bpmn/trading-company-customer-demand.md)) | `run_customer_demand_path`: the external Customer, O2C, WF, WM, Logistics, Payments and R2R, each message flow classified by evidence | Seven pools, with each process reduced to the few tasks that send or receive a message. It is valid BPMN that the #923 validator reports as not admissible (a boundary cycle, a contract version mismatch, missing ingress/egress manifests and StateCharts). Nothing in it describes O2C, or any other process, end to end. |
| Scenario B, replenishment (#920, PR #939: [`trading-company-replenishment.md`](../organizational/bpmn/trading-company-replenishment.md)) | `run_replenishment_path`: WM, P2P, R2R and an external Supplier | The same shape: a component-level view whose value is the `procure_to_pay` × `p2p` divergence and the WM ↔ P2P cycle, which it surfaces as diagnostics. It does not replace the P2P or WM process diagrams. |

Both pilots did what ADR-0020 adopted BPMN for: they made the organization's
collaboration reviewable and checkable against the registries. Neither is a process
diagram in PC5's sense.

## Pros and cons

| Option | Pros | Cons |
|---|---|---|
| **Mermaid as the PC5 criterion (kept)** | Already the criterion, so every current PC5 claim stays valid. Lives in `specification.md` beside the prose it illustrates. One diagram per process, matching PC5's granularity. No tooling, no fingerprint, no extra CI. | No participant, contract or owner semantics. Tests only check that the blocks exist (ADR-0020, Context), so a diagram can drift from the code unnoticed. |
| **BPMN collaboration as supplementary evidence (adopted)** | Standard notation that BPM tools read. Checked against the SOSE registries (#923), so drift between model and code is reported. Every flow carries an evidence class, and the file has a stable identity and fingerprint (#918). | Models collaboration between components, not one process end to end. Costs tooling and fingerprint upkeep. OMG XSD validation is still blocked on the licence terms (#915 D2). |
| **BPMN preferred or canonical for PC5 (rejected now)** | One notation for the process and the organization views. | Every PC5 process would need its own BPMN, which none has. It would change a criterion that existing PC5 claims rest on, and it would make PC5 depend on #924's CI checks, which are not in place yet. |

## When to reconsider

Only through a separate, versioned proposal against the PC5 criterion, and only once
both conditions hold:

1. a process has its own BPMN: that one process end to end, not an organizational
   collaboration; and
2. #924 keeps that file consistent in CI.

That proposal, not this note, would change `process-canonical-roadmap.md` and
`process_manifest.py`.

## What this does not change

- `process-canonical-roadmap.md`, `src/sose/examples/process_manifest.py` and the
  manifest test are unchanged. No PC criterion moves.
- ADR-0020's guardrails stand: no `.bpmn` is executed, and no diagram promotes maturity
  or turns a hypothetical flow into an implemented or admitted one.

## Documentary divergences noted, not fixed here

- TRD-0003 §3.4 cites `payments.settlement_completed.v1` and
  `warehouse.inventory_available.v1`. Neither is implemented in `src/`, so the pilots
  classify them as hypothetical (profile §4).
- `organization-component-boundary-runtime-p496.md` still reads "implementation slice in
  Draft PR", although #496 is closed.
