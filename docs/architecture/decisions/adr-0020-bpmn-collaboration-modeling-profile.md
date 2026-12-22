# ADR-0020 — BPMN 2.0.2 Collaboration as a modelling profile, never an execution engine

- **Status:** Accepted
- **Date:** 2026-12-14
- **Decision owners:** SOSE maintainers
- **Related PRD(s):** [PRD-0003](../../product/requirements/prd-0003-trading-company-pc6.md)
- **Related TRD(s):** [TRD-0003](../../technical/requirements/trd-0003-trading-company-pc6.md)
- **Related issues:** #911 (umbrella), #912, #915, #917, #918, #919, #920, #923, #784
- **Supersedes:** none
- **Superseded by:** none

## Context

SOSE already has static organizational composition with fail-closed admission
(`OrganizationDefinition`, `ProcessComponent`, `BoundaryBinding`, `ScheduledJob`,
`PhysicalPoolRef`, `OperationalConfigReference`, `validate_organization_admission`),
owner-qualified boundary runtime (ADR-0006/0008/0009) and two executable Trading Company
flows. What it has no representation of is *what the organization is supposed to do*, in a
notation a BPM practitioner or another tool can read — and no mechanism that stops such a
model from drifting away from what SOSE actually implements and admits.

Today's diagrams are Mermaid blocks inside Markdown, and the tests only assert that the
blocks exist or regenerate them from JSON. `validate_organization_admission` raises the
*first* `ValueError` and returns a fingerprint; there are no structured diagnostics.

The audit in `../bpmn-tooling-and-parsing-audit.md` (#915) establishes that BPMN files
carrying a foreign-namespace extension survive an independent modeller (bpmn-moddle 10.4.0,
the layer behind bpmn.io/Camunda Modeler) with their extensions and diagram interchange
intact, and remain schema-valid.

## Decision

Accepted on 2026-12-19 by the maintainer, together with the review resolutions B1–B5 and
S1–S5 of the profile (§5), as written. The profile's open questions Q1–Q3
(`bpmn-sose-modeling-profile-v1.md` §6) were not part of the acceptance; the maintainer
answered them on 2026-12-22 (#911, recorded by #940): **v1 keeps the construct table as
written.**

- **Q1:** embedded subprocesses stay C (conditionally mappable).
- **Q2:** the logical/wall-clock timer discriminator is enough for v1.
- **Q3:** message start/catch events stay S, citing the same contract as their message
  flow.

All three are revisited in v1.1 with pilot evidence.

1. **BPMN 2.0.2 Collaboration is adopted as a modelling and interoperability layer only.**
   No `.bpmn` file is executed, interpreted at runtime, or converted into a handler,
   capability, entity or StateChart. The BPMN module is never imported by runtime or kernel
   code paths (enforced by an architecture test in #922).
2. **A versioned profile, not the whole standard.** Every construct is classified
   documentation-only / static SOSE mapping / conditionally mappable / unsupported, in
   `../bpmn-sose-modeling-profile-v1.md`. Anything unlisted is unsupported, and promotion
   requires a profile revision, never a reviewer's judgement in a PR.
3. **Mappings are explicit or absent.** A participant maps to a `ProcessComponent` only
   through an explicit `sose:*` reference. No owner is inferred from a lane, a pool name or
   a label; no gateway becomes a probability; no data store asserts persistence.
4. **BPMN validity is not SOSE admission.** The validator reports a schema-valid,
   profile-conformant collaboration that SOSE would refuse as `NOT_ADMITTED`, with the
   cause, instead of hiding the refusal or altering the model to fit.
5. **A diagram never promotes anything.** It does not move a process on PC0–PC6 and does
   not turn a hypothetical flow into an implemented or admitted one. Changing the PC5
   criterion (Mermaid vs BPMN) is a separate versioned proposal (#921); this ADR touches
   neither `process-canonical-roadmap.md` nor `process_manifest.py`.
6. **No second source of truth.** The profile creates no second boundary registry, no
   second state source, no resource ledger and no lifecycle source; it adds no
   organization-level StateChart, cartesian state space, global clock or implicit
   distributed transaction.

## Consequences

- The Trading Company reference collaborations (#919/#920) are expected to be valid BPMN
  and **not admissible** SOSE, because both scenarios contain boundary cycles that
  `_reject_unadmitted_cycles` refuses (ADR-0008, decision 4). That result is published as a
  diagnostic, not repaired by redrawing.
- Known divergences — the `procure_to_pay` vs `p2p` wire domain (#784 D12), and the
  TRD-0003 §3.4 messages with no occurrence in `src/` or `tests/` — surface as diagnostics.
- Ownership rules become verifiable invariants (profile §3), consumed by #923.
- Accepting this ADR does not add a dependency; the parsing decision is #915's (§6).

## Alternatives considered

- **Execute BPMN (a token engine).** Rejected: it would create a second lifecycle source
  competing with StateCharts and the durable boundary protocol.
- **Generate `OrganizationDefinition` from the diagrams.** Deferred: it is #925's explicit
  GO/NO-GO/DEFER decision, backed by a PoC, not a premise of this ADR.
- **Keep Mermaid only.** Rejected for this layer: Mermaid carries no participant,
  message-flow or extension semantics another tool can read, so it cannot be validated
  against the registries.
