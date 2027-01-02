# `docs/architecture/README.md`

# SOSE Architecture

This directory contains the architectural contracts of the **Synthetic Operational System Engine (SOSE)**.

SOSE models synthetic operational systems as deterministic discrete-event simulations composed of persistent entities, legal behavioral topologies, stochastic transition semantics, scenarios, causal events, logical time, and pluggable persistence.

The fundamental separation is:

```text
StateChart
    = legal behavioral topology

Probabilistic Transition Graph
    = stochastic semantics over that topology

Scenario Engine
    = external conditions and interventions

Scheduler
    = temporal semantics

SOSE Runtime
    = deterministic execution of all of the above
```

## Documents

| Document | Responsibility |
|---|---|
| `system-overview.md` | Overall architecture and component boundaries. |
| `domain-model.md` | Entities, relationships, master data, state, and events. |
| [Subscription SaaS CSAT, NPS and health](subscription-saas-survey-experience.md) | #747 adapter of the behavioral response contract: synthetic plan-change CSAT (1–5) and relationship NPS (0–10) per customer account from persisted lifecycle experience, plus lifecycle health as a derived composite with assumed weights; documented gaps (usage, billing, renewals, persons). |
| [Organization reference frameworks registry](organization-reference-frameworks.md) | Traceable registry (#785) of external organizational reference frameworks (MIT CISR, APQC PCF, SCOR DS, ISA-95/IEC 62264, eTOM, BIAN, ISO 37000/37004, ISO/DIS 37014, Dynamics 365 example): edition, authority, category, usage limits, reproduction constraints and gaps; machine-readable [v1 JSON](organization-reference-frameworks.v1.json). |
| [Organization framework crosswalk](organization-framework-crosswalk.md) | #786 authored crosswalk between the #785-registered frameworks (MIT CISR operating models, APQC PCF process taxonomies, SCOR DS, ISA-95/IEC 62264, eTOM, BIAN, ISO 37000/37004, ISO/DIS 37014, Dynamics 365 example) and SOSE targets (#787 kinds/relations, #788 dimensions and archetypes, #789 roles, catalog domains, PC0–PC6): per-aspect coverage, typed relations (equivalent/broader/narrower/related/no_mapping) that carry the registry claim gate, incompatibilities, rejected mappings as counterexamples and anchoring recommendations per metamodel dimension; machine-readable [v1 JSON](organization-framework-crosswalk.v1.json) checked by `tests/unit/sose/examples/test_organization_framework_crosswalk.py`. |
| `statecharts.md` | Legal entity lifecycle behavior. |
| [Seed map](seed-map.md) | #943 part 1: generated map of the draws each catalog domain consumes in its canonical and workload reference runs — root seed and source, streams, mechanisms and `(stream, mechanism, entity type)` keys, root seeds shared across domains; machine-readable [v1 JSON](seed-map.v1.json) regenerated and checked by `tests/unit/sose/architecture/test_seed_map.py`. |
| [Canonicals as building blocks](decisions/adr-0025-canonicals-as-building-blocks.md) | Accepted (#1091): each canonical exposes a namespaced block factory (entity types, stores, resources, seed, reconcile, port, config slice, stream scope) that a domain embeds behind an opt-in config field named as its prefix; four standalone canonicals are rebuilt on it byte for byte and readers/writers gets a keyed lock block beside its unchanged demonstration; a canonical joins an organization as a member domain (`sose.examples.canonical_members`) that consumes a producer contract, publishes its own `item_released` contract and grants credits to an opt-in credit-gated producer; no new import pair, two module guards (ADR-0025). |
| [Persistence core and capability protocols](decisions/adr-0022-persistence-core-and-capability-protocols.md) | Accepted (#978): `PersistenceCore`/`UnitOfWorkCore` hold the v0.13.0 methods and are frozen; newer methods live in `runtime_checkable` capability protocols, each promised by a registry flag (`CAPABILITY_PROTOCOLS`); callers check the capability; a new method is a new capability protocol, never a core change outside a major (ADR-0022). |
| [OLAP outside SOSE](decisions/adr-0023-olap-layer-outside-sose.md) | Accepted (2026-12-24): SOSE is the OLTP producer; catalog metrics live in a separate dbt + DuckDB repository that reads the canonical export through ODCS contracts generated from the manifest and bindings; every metric traces to SOSE row keys; `sose.unit_economics` becomes a test oracle; semantic registries become schema-validated data (ADR-0023). |
| [Package import rules](decisions/adr-0021-package-import-rules.md) | Accepted (#1000): direct imports between top-level `sose` packages are governed by [`import-rules.v1.json`](import-rules.v1.json) — six hard contracts that hold today, a baseline of the current edges that only shrinks, with its debt frozen under [`import-rules-ceiling.v1.json`](import-rules-ceiling.v1.json), and a target layer order with the 18 upward edges listed as debt and their 119 import statements ratcheted per file; checked by `tests/unit/sose/architecture/test_package_import_rules.py` (ADR-0021). |
| [BPMN collaboration modelling profile](decisions/adr-0020-bpmn-collaboration-modeling-profile.md) | Accepted (#911/#916): BPMN 2.0.2 Collaboration is a modelling and interoperability layer only — never executed, never a second source of truth; every construct is explicitly classified, no owner is inferred, BPMN validity is not SOSE admission and no diagram promotes a PC level (ADR-0020). |
| [PC5 diagram evidence: Mermaid stays the criterion](bpmn-pc5-diagram-evidence.md) | #921 decision (2026-12-22): PC5's end-to-end process diagram stays Mermaid, and a BPMN collaboration is supplementary evidence only; the pros and cons, the two Trading Company pilots as evidence, and the condition for a separate proposal (a process's own BPMN, kept consistent in CI by #924). Changes neither `process-canonical-roadmap.md` nor `process_manifest.py`. |
| [BPMN-SOSE modelling profile v1](bpmn-sose-modeling-profile-v1.md) | Construct-by-construct contract behind ADR-0020: category per BPMN construct (documentation / static mapping / conditional / unsupported) with code evidence, the ownership invariants consumed by the #923 validator, and the Trading Company consequences (cycles, `procure_to_pay` vs `p2p`, hypothetical TRD-0003 messages). |
| [BPMN-SOSE mapping contract v1](bpmn-sose-mapping-contract-v1.md) | #917 rules for internal `participant` → `ProcessComponent` and `messageFlow` → `BoundaryBinding`, each citing the function that enforces it today or marked as a profile restriction; the code edge cases (`procure_to_pay` vs `p2p`, unattested v2, settlement binding, cycles, shared domains) with their diagnostics, and how each rule folds into the #914 codes the validator reports; and the generated table of the twelve Trading Company registrations, none of which maps today. Checked by `tests/unit/sose/bpmn/test_mapping_contract_doc.py`. |
| [SOSE BPMN extension v1](bpmn-sose-extension-v1.md) | #918 versioned `sose:` namespace: the closed list of reference-only elements and attributes with types, hosts and the SOSE object each one references, the evidence classes, file identity (`definitions/@id`, `targetNamespace`, `modelVersion`), the semantic fingerprint that ignores layout, and the versioning/deprecation policy; with its own [XSD](bpmn/sose-bpmn-ext-v1.xsd) and a [minimal example](bpmn/examples/minimal-collaboration.bpmn) round-tripped through `bpmn-moddle`. Checked by `tests/unit/sose/bpmn/test_extension_namespace.py`. |
| [Trading Company scenario A collaboration](../organizational/bpmn/trading-company-customer-demand.md) | #919 BPMN collaboration of `run_customer_demand_path` (external Customer, O2C, WF, WM, Logistics, Payments, R2R) with every message flow classified by evidence (`implemented_not_admitted`, documented, hypothetical; settlement as an intent, not a message) and the expected #923 validation result: [`.bpmn`](../organizational/bpmn/trading-company-customer-demand.bpmn). |
| [Trading Company scenario B collaboration](../organizational/bpmn/trading-company-replenishment.md) | #920 BPMN collaboration of `run_replenishment_path` (WM, P2P, R2R, external Supplier) with each flow classified by evidence, the hypothetical replenishment timer and Supplier interactions, the `procure_to_pay` × `p2p` wire alias documented as a divergence, and the expected #923 validation result: [`.bpmn`](../organizational/bpmn/trading-company-replenishment.bpmn). |
| [Standalone job resource owner](decisions/adr-0019-standalone-job-resource-owner.md) | Accepted (#838 gap 3): a standalone job keeps stamping no owner on its resource queue by default (canonical bytes, #702); the opt-in `stamp_resource_owner`, fixed at initialization, gives it `resource_interval` and `resource_occupancy` datasets (ADR-0019). |
| [Chart of accounts and posting contract](decisions/adr-0017-chart-of-accounts-and-posting-contract.md) | v1 versioned chart of accounts and idempotent multi-domain posting contract: source mapping, deterministic identities, double-entry balance, currency/period units, reconciliation with source effects (ADR-0017). |
| `probabilistic-transition-graph.md` | Stochastic semantics over legal transitions. |
| [Financial consolidation](financial-consolidation.md) | #740 read-only projection of postings into per-period P&L, margins, EBITDA, cash flow, burn and runway: statement mapping, coverage, derivability per metric, validation before publication, gaps of the reference chart. |
| [Unit economics](unit-economics.md) | #741 read-only projector of CAC, LTV, CAC payback, LTV/CAC and revenue per employee across `marketing_funnel`, `sales_pipeline`, `workforce_recruiting` and the #740 report: acquisition cohort, blended attribution, horizon, time-weighted headcount vs FTE, provenance and coverage, proxy or not calculable (never 0) with what remains blocked. |
| [Organization structure model](organization-structure-model.md) | #787 typed reference model and vocabulary of organizational units, legal identities and structural relations (ownership, control, operational responsibility, membership per view, delegation, contract, affiliation, shared service, information exchange): temporal validity, authority sources, multiple hierarchies, examples/counterexamples and mapping to `organization_id`/`owner_id`/`component_id` without runtime change; machine-readable [v1 JSON](organization-structure-model.v1.json) checked by `tests/unit/sose/examples/test_organization_structure_model.py`. |
| `scenario-engine.md` | External conditions, shocks, and interventions. |
| [Behavioral response contract](behavioral-response-contract.md) | v1 contract for synthetic survey responses (CSAT, NPS, CES, engagement) driven by simulated experience: assumed parameters, non-response, seeded identity, claim kinds ([ADR-0014](decisions/adr-0014-behavioral-survey-response-model.md)). |
| [Workforce employee engagement](workforce-engagement-experience.md) | #748 adapter of the behavioral response contract: synthetic engagement (1–5) per employee from the modelled experience events of `workforce_recruiting` (onboarding, unplanned absence, role change), leavers surveyed at exit, MAR non-response, not derivable when a model needs unmodelled experience. |
| [ITSM CSAT and customer effort](itsm-survey-experience.md) | #746 adapter of the behavioral response contract: synthetic CSAT (1–5) and CES (1–7) of closed ITSM workload incidents from persisted experience, with assumed versioned models, explicit non-response and coverage. |
| `scheduler.md` | Logical time and future work. |
| [Dataset bindings manifest](dataset-bindings-manifest.md) | v1 consumer manifest derived from a canonical export: semantic id, value kind and fidelity (exact, assumed, proxy, missing) of every column, coverage gaps, and assumptions for catalog registration; checked against the export files (#753). |
| `runtime.md` | Canonical execution lifecycle. |
| [Organization operating-model dimensions](organization-operating-model.md) | #788 reference model of integration, standardization and autonomy as categorical, evidence-backed properties of sets of #787 units per process scope, view and time interval: facets, scales, observables with limits, MIT CISR archetype names as reference readings (cited via the #785 registry), rules for hybrid, matrix and changing organizations, examples/counterexamples; machine-readable [v1 JSON](organization-operating-model.v1.json) checked by `tests/unit/sose/examples/test_organization_operating_model.py`. |
| [Organization anchor archetypes](organization-anchor-archetypes.md) | #790 selection of one non-executable anchor archetype per MIT CISR quadrant (Unification, Coordination, Replication, Diversification) with explicit criteria (semantic distinction, property coverage, external evidence, SOSE domain mapping, falsifiability): summary cards defined only by #788 facets and poles, exclusion boundaries and falsifiers re-derived by the #788 reader, #788/#789 witnesses, coverage matrix, Trading Company demonstrated vs. desired properties, no per-industry archetypes, hybrid and uncovered cases; machine-readable [v1 JSON](organization-anchor-archetypes.v1.json) checked by `tests/unit/sose/examples/test_organization_anchor_archetypes.py`. |
| [Organization archetype reference models](organization-archetype-models.md) | #791–#794 non-executable reference models, one per #790 anchor card: [Unification](organization-archetype-unification.md) (integrated trading/retail/distribution enterprise), [Coordination](organization-archetype-coordination.md) (federated industrial group), [Replication](organization-archetype-replication.md) (replicated hotel network under franchise, subsidiary and own branch) and [Diversification](organization-archetype-diversification.md) (diversified holding): Mermaid diagram of units, relations, owners, central/local decisions and boundaries, capability × SOSE domain matrix with demonstrated/modeled/desired evidence, decision examples, contracts, failure scenarios with derived blast radius and distinctions from neighbouring quadrants; machine-readable [v1 JSON](organization-archetype-models.v1.json) checked by `tests/unit/sose/examples/test_organization_archetype_models.py`. |
| [Organization archetype falsification scenarios](organization-archetype-falsification.md) | #795 controlled comparative scenarios: the same collection of SOSE domains, units and process scope configured as Unification, Coordination, Replication and Diversification with only organizational properties varying (integration, standardization, autonomy, decision rights, ownership, contract scope); expected structural observations declared before evaluation, discrimination matrix over the six archetype pairs, negative/hybrid/unclassifiable cases with explicit inconclusive criteria, and the five minimum falsifiers (indistinct pair, sector/domain-list classification, sharing read as control, replication implying undeclared integration, holding executing subsidiary processes) as checkable rules with counterexamples; machine-readable [v1 JSON](organization-archetype-falsification.v1.json) checked by `tests/unit/sose/examples/test_organization_archetype_falsification.py`. |
| [Organization reference catalog](organization-reference-catalog.md) | #796 versioned, closed catalog of the #779 organization reference models: sources (external frameworks mirrored from the #785 registry, pinned SOSE documents), concepts bound to #787/#788/#789 terms and SOSE domains, the four anchor archetypes as `proposed_archetype` (never an admitted OrganizationDefinition), typed relations and evidence claims with status (external reference, SOSE executable, observed, inferable, assumed, proposed, unknown), confidence, scope, caveats and provenance; stable ids, rejection codes with one counterexample each, deterministic canonical serialization and SHA-256 fingerprint; machine-readable [v1 JSON](organization-reference-catalog.v1.json) checked by `tests/unit/sose/examples/test_organization_reference_catalog.py`. |
| [Organization decision rights](organization-decision-rights-model.md) | #789 reference model of who decides, is accountable, executes, is consulted and is informed per decision class, scope, affected #787 units and time interval: central, delegated, local and joint authority; delegation, override, veto and escalation rules; global policy, local exception and configurable parameter with who may change each; shared services and centers of excellence as providers, not owners; one example per #788 archetype with central authority and local autonomy, examples/counterexamples and no runtime change; machine-readable [v1 JSON](organization-decision-rights-model.v1.json) checked by `tests/unit/sose/examples/test_organization_decision_rights_model.py`. |
| [Forecast contract](forecast-contract.md) | v1 contract for forecasts issued by a simulated planning step: cutoff and horizon, naive / moving-average / exponential-smoothing methods, durable immutable records, error metrics and ground-truth eligibility ([ADR-0016](decisions/adr-0016-forecast-contract.md)). |
| [Operations demand forecast](operations-demand-forecast.md) | #756 adapter of the forecast contract: admissibility audit of Manufacturing, MRO and Warehouse Fulfillment; opt-in forecasts of MRO workload maintenance demand (work orders and requested repair minutes) with a declared baseline policy scored on common buckets, seed matrix and restart reproduction. |
| [Exogenous input contract](exogenous-input-contract.md) | v1 typed, versioned input series for values SOSE does not simulate (market size, competitor share, wallet size, search volume, KPI targets, external forecasts): units with currency, UTC calendar periods, dimensions, provenance, explicit gaps, immutable durable versions, `input_dependent` results and the `sose.exogenous_inputs` consumer document ([ADR-0018](decisions/adr-0018-exogenous-input-series.md)). |
| `factories.md` | Canonical object construction. |
| [Export fault injection](../technical/requirements/trd-0009-export-fault-injection.md) | Seeded fault profiles applied to a copy of the canonical export, with a fault ledger as ground truth for data-quality metrics ([ADR-0015](decisions/adr-0015-export-fault-injection.md), #707). |
| [Supply Chain demand forecast](supply-chain-demand-forecast.md) | #755 adapter of the forecast contract: opt-in `forecast` block of Warehouse Fulfillment workload mode, customer-order demand series (orders and requested units), forecasts issued at their cutoff, errors and claims; audit that excludes P2P, Logistics, O2C, Manufacturing and MRO as demand sources. |
| `persistence.md` | State, event, schedule, and commit durability. |
| [Troubleshooting index](troubleshooting.md) | #972 common recovery and consistency failures with their diagnostic path (read-only command, issue code or error text, doc); the issue codes are frozen in a generated [v1 JSON](diagnostic-issue-codes.v1.json) checked by `tests/unit/sose/architecture/test_diagnostic_issue_codes.py`. |
| [Organization boundary delivery guarantees](organization-boundary-delivery-guarantees.md) | #716 failure matrix publish → claim → consume → effect → ACK for owner-qualified organization boundaries: at-least-once delivery, exactly-once logical effect inside the consume transaction, certified causal predecessors, crash/restart evidence on memory, SQLite and PostgreSQL. |
| [Canonical export contract](canonical-export-contract.md) | Accepted v1 contract for exporting the canonical data product as datasets: envelope, identities, column roles, schema evolution ([ADR-0013](decisions/adr-0013-canonical-export-contract.md)). |
| [Canonical × Domain × Organization matrix](canonical-domain-organization-matrix.md) | Evidence-labelled crosswalk of 5 canonical mechanisms, 22 business domains, 10 organization domain-composition templates (reclassified by #797 as `inconclusive` under the #795 criteria, not replaced), the four #790–#796 reference archetypes mapped to domains with relation, scope and source, audited resources, executable typed boundaries (Trading Company flows as boundary/process evidence, not a whole organization) and coverage gaps; machine-readable [v1 JSON](canonical-domain-organization-matrix.v1.json), revision `1.1.0`. |
| [Organization assets baseline audit](organization-assets-baseline-audit.md) | #784 inventory of existing organization, domain and composition assets: evidence class per asset, confused concepts, Markdown/JSON/code divergences, redundancies and gaps; kept in sync with the code by `tests/unit/sose/examples/test_organization_assets_audit.py`. |

## Architectural invariants

SOSE follows these core invariants:

1. Entity lifecycle state changes only through a StateChart.
2. StateCharts define legality, not stochastic choice.
3. Probabilities are evaluated only over currently enabled transitions.
4. Scenario logic does not directly perform ordinary lifecycle transitions.
5. Logical time is controlled exclusively by SOSE.
6. All stochastic decisions use deterministic scoped randomness.
7. Relevant synthetic identities are deterministic.
8. State and immutable events are persisted separately.
9. Cross-entity behavior is expressed through commands and events.
10. A simulation tick is committed only after all of its effects are durable.
11. Simulator-private metadata is not part of the external source-system contract.
12. The same initial state, seed, configuration, and inputs must produce the same simulation.

---

# `docs/architecture/system-overview.md`

# System Overview

SOSE is not a row generator.

It is an engine for modeling and executing synthetic operational systems.

A domain is represented as:

```text
Actors / Master Data
        ↓
Persistent Entities
        ↓
StateCharts
        ↓
Probabilistic Transition Graph
        ↓
Commands and Domain Events
        ↓
Cross-entity Causality
        ↓
Persistence
        ↓
Source Interfaces
```

## High-level architecture

```text
                   Domain Pack
                       │
       ┌───────────────┼────────────────┐
       │               │                │
    Entities       StateCharts       Scenarios
       │               │                │
       │               ↓                │
       │    Probabilistic Graph         │
       │               │                │
       └───────────────┼────────────────┘
                       ↓
                  SOSE Runtime
                       │
         ┌─────────────┼──────────────┐
         │             │              │
      Clock        Scheduler       Resources
         │             │              │
         └─────────────┼──────────────┘
                       ↓
                Commands / Events
                       │
              ┌────────┴────────┐
              │                 │
          Persistence      Source Interface
              │                 │
              ↓                 ↓
         State/Event Log    SQL / CDC / Kafka
```

## Component ownership

### Domain Pack

Defines domain-specific concepts:

- entities;
- relationships;
- StateCharts;
- transition weight policies;
- scenarios;
- resources;
- domain event payloads.

Examples:

```text
MRO
E-commerce
Banking
Logistics
Manufacturing
Healthcare
```

### SOSE Kernel

Contains domain-independent execution infrastructure:

```text
clock
scheduler
deterministic RNG
identity generation
factories
runtime
persistence contracts
```

### Source Interface

Represents what an external consumer would observe.

It must not expose simulator internals by default.

Example:

```text
internal:

simulation_tick
decision_scope
replay_sequence

external:

order_id
status
created_at
updated_at
customer_id
```

---

# `docs/architecture/domain-model.md`

# Domain Model

The domain model defines the persistent objects and relationships that constitute a synthetic operational system.

## Entity categories

SOSE distinguishes several conceptual entity types.

### Master data

Long-lived reference entities.

Examples:

```text
Supplier
Material
Warehouse
Customer
Account
Asset
Machine
Hospital
```

Master data normally exists before transactional behavior begins.

### Stateful operational entities

Entities whose lifecycle is controlled through a StateChart.

Examples:

```text
WorkOrder
PurchaseOrder
Claim
Shipment
Invoice
LoanApplication
Incident
```

### Event-like entities

Immutable business facts that may also exist as first-class source records.

Examples:

```text
Payment
InventoryMovement
GoodsReceipt
Transaction
SensorReading
```

## Base entity

A SOSE entity should have a stable identity and domain attributes.

Conceptually:

```python
Entity(
    id=...,
    entity_type=...,
    state=...,
    attributes=...,
)
```

Infrastructure metadata should remain separate when possible.

## Relationships

Relationships express domain structure.

Examples:

```text
WorkOrder → Asset
PurchaseOrder → Supplier
Order → Customer
Shipment → Order
Transaction → Account
```

Relationship cardinalities may include:

```text
one-to-one
one-to-many
many-to-one
many-to-many
```

## State versus event

SOSE explicitly distinguishes mutable state from immutable history.

State answers:

> What is true now?

Events answer:

> What happened?

Example:

```text
purchase_order_state
    status = RECEIVED
```

versus:

```text
PurchaseOrderSent
GoodsReceiptCreated
PurchaseOrderReceived
```

## Commands

Commands express intent.

Examples:

```text
ReleaseWorkOrder
ApproveRequisition
CapturePayment
DispatchShipment
```

Commands are not facts.

They may:

- succeed;
- be rejected;
- become invalid;
- trigger one or more state transitions.

## Domain events

Domain events represent observed facts.

Examples:

```text
WorkOrderReleased
MaterialShortageDetected
PurchaseRequisitionCreated
PaymentCaptured
ShipmentDispatched
```

Every event should preserve causal metadata where applicable:

```text
event_id
causation_id
correlation_id
occurred_at
entity_type
entity_id
```

---

# `docs/architecture/statecharts.md`

# StateCharts

StateCharts define the **legal behavioral topology** of stateful entities.

SOSE uses `python-statemachine` as its StateChart implementation.

The StateChart answers:

> Given this entity configuration and this event, is the transition legal?

It does not answer:

> Which enabled transition should occur probabilistically?

That belongs to the Probabilistic Transition Graph.

## Example

```text
PLANNED
   ↓ release
RELEASED
   ├── start ─────────→ IN_PROGRESS
   ├── wait ──────────→ WAITING_MATERIAL
   └── cancel ────────→ CANCELLED
```

The chart defines all three transitions as possible.

It does not determine their probabilities.

## Guards

Guards remain owned by the StateChart.

Example:

```text
RELEASED
   |
   └── start
         guard: material_available
```

A stochastic transition may only be considered after the StateChart determines that its event is enabled.

Runtime ordering:

```text
current configuration
        ↓
evaluate StateChart guards
        ↓
enabled events
        ↓
probabilistic evaluation
```

## Compound states

SOSE must support hierarchical state behavior.

Example:

```text
PROCESSING
├── VALIDATING
├── EXECUTING
└── REVIEWING
```

## Parallel regions

Example:

```text
ORDER
├── Fulfillment
│   ├── Picking
│   ├── Packing
│   └── Shipping
│
└── Payment
    ├── Authorized
    ├── Captured
    └── Refunded
```

This means runtime state must be represented as a configuration:

```text
StateConfiguration(
    fulfillment=Shipping,
    payment=Captured,
)
```

rather than one flat state string.

## Eventless transitions

Automatic/eventless transitions are owned by StateChart execution semantics.

They must not be sampled as independent stochastic decisions by SOSE.

---

# `docs/architecture/probabilistic-transition-graph.md`

# Probabilistic Transition Graph

The `ProbabilisticTransitionGraph` adds stochastic semantics to legal StateChart behavior.

The StateChart determines:

```text
what may happen
```

The probabilistic graph determines:

```text
how likely each enabled choice is
```

## Transition weights

SOSE models branch values as weights rather than requiring normalized probabilities.

Example:

```text
start               75
wait_for_material   20
cancel               5
```

Normalization produces:

```text
start               0.75
wait_for_material   0.20
cancel               0.05
```

## Guard-aware normalization

Suppose `start` becomes disabled.

The remaining distribution becomes:

```text
wait_for_material   20
cancel               5
```

Normalized:

```text
wait_for_material   0.80
cancel               0.20
```

Probability mass is never assigned to illegal transitions.

## Formal model

For state configuration `s`, let the enabled transition set be:

```text
E(s) = {e1, e2, ..., en}
```

Each transition has weight:

```text
w(e | context) >= 0
```

Then:

```text
P(e | s, context)
=
w(e | context)
/
Σ w(ej | context)
```

## Contextual weights

Weights may depend on simulation context.

Example:

```python
"start": lambda evaluation:
    8.0 if evaluation.entity.attributes["material_ready"] else 0.1
```

Context may include:

```text
entity attributes
related entities
resource availability
calendar
scenario effects
current logical time
capacity
external conditions
```

## Deterministic sampling

Sampling always uses SOSE deterministic randomness.

Conceptually:

```text
root seed
+ simulation tick
+ entity
+ state configuration
+ decision scope
```

produces the stochastic draw.

Therefore identical simulation conditions produce identical decisions.

## Decision record

SOSE should preserve sufficient information to explain every stochastic decision:

```text
active configuration
enabled events
raw weights
normalized probabilities
random draw
selected event
decision scope
```

## Event grouping

Probability is associated with semantic decisions/events, not blindly with physical graph edges.

This is important for parallel StateCharts where one event may trigger multiple transitions.

## Graph analysis

Future analysis may include:

```text
reachable states
absorbing states
expected steps
terminal-state probabilities
dominant paths
cycle probability
```

Static graphs resemble Markov chains.

Context-dependent graphs more closely represent:

```text
P(S[t+1] | S[t], X[t])
```

Commands may additionally yield MDP-like structures:

```text
P(S[t+1] | S[t], A[t])
```

---

# `docs/architecture/scenario-engine.md`

# Scenario Engine

The Scenario Engine represents **external conditions and interventions**.

It must not duplicate ordinary lifecycle logic already represented by the StateChart and Probabilistic Transition Graph.

## Responsibility

A scenario answers:

> What changed in the environment?

Examples:

```text
supplier disruption
machine failure
warehouse outage
fraud campaign
holiday demand spike
hospital surge
network outage
interest-rate change
```

## Scenario effects

A scenario may influence:

```text
entity attributes
resource availability
resource capacity
transition weights
delay distributions
costs
failure rates
service levels
calendars
```

Example:

```text
SupplierDisruption
        ↓
supplier.available = false
        ↓
receipt delay increases
        ↓
waiting-material transition weight increases
        ↓
maintenance completion time increases
```

The Scenario Engine changes context.

The Probabilistic Transition Graph reacts to that context.

## Scenario structure

Conceptually:

```python
Scenario(
    trigger=...,
    condition=...,
    effects=[...],
    duration=...,
    scope=...,
)
```

## Triggers

Potential trigger types:

```text
at_time
after_duration
on_tick
periodic
on_event
on_state_entry
on_state_exit
conditional
```

## Activation probability

Scenario stochasticity is separate from lifecycle transition stochasticity.

Example:

```yaml
scenario:
  supplier_disruption:
    activation_probability: 0.02
```

This means:

> Does the external disruption occur?

It does not mean:

> Which legal PurchaseOrder transition should occur?

## Effects

Scenario effects may be:

```text
instantaneous
temporary
persistent
scheduled-recovery
```

## Composition

Multiple scenarios may coexist.

SOSE must eventually define deterministic composition semantics for:

```text
priority
additive effects
multiplicative effects
replacement effects
conflicts
nested effects
```

---

# `docs/architecture/scheduler.md`

# Scheduler

The Scheduler defines the **temporal semantics** of SOSE.

It determines when commands, scenario effects, and future work become eligible for execution.

## Logical time

SOSE never requires real elapsed wall-clock time for simulation semantics.

Example:

```text
08:00  release work order
10:00  inspect asset
14:00  create requisition
next day 08:00 approve requisition
```

A simulation may execute months of logical time in seconds.

## Scheduled item

Conceptually:

```python
ScheduledItem(
    id=...,
    due_at=...,
    payload=...,
    priority=...,
)
```

Scheduled payloads may include:

```text
Command
Scenario activation
Scenario expiration
Resource release
Periodic callback
```

## Ordering

The scheduler must eventually define a total deterministic ordering:

```text
due_at
priority
sequence
deterministic id
```

This is necessary when multiple items occur at the same logical instant.

## Required operations

```text
schedule
cancel
reschedule
pop_due
peek_next
schedule_after
schedule_at
schedule_periodic
```

## Delay semantics

Future versions should support:

```text
constant
uniform
normal
log-normal
exponential
gamma
empirical
callable
```

Example:

```text
shipment delay ~ LogNormal(...)
```

## Business calendars

Future Scheduler integration should support:

```text
working hours
weekends
holidays
plant shutdowns
banking days
shift calendars
```

Scheduler time and SLA time may differ.

---

# `docs/architecture/runtime.md`

# SOSE Runtime

The runtime orchestrates deterministic execution of domain behavior.

It does not own domain-specific business rules.

## Canonical lifecycle

```text
load committed state
        ↓
restore scheduled work
        ↓
advance logical time
        ↓
activate due scenarios
        ↓
activate due commands
        ↓
evaluate StateChart legality
        ↓
evaluate probabilistic weights
        ↓
sample deterministic choice
        ↓
execute transition
        ↓
emit domain events
        ↓
schedule causal follow-up work
        ↓
persist changes
        ↓
commit simulation progress
```

## Execution boundary

A simulation step must not be considered committed until:

```text
entity state
events
scheduled work
scenario state
resource state
```

have all been made durable.

## Commands

Commands enter the execution pipeline.

```text
Command
   ↓
StateChart
   ↓
legal transition
   ↓
DomainEvent
```

## Causal reactions

A domain event may cause additional commands:

```text
MaterialShortageDetected
        ↓
CreatePurchaseRequisition
        ↓
PurchaseRequisitionCreated
```

This preserves explicit causal chains.

## Deterministic replay

Given:

```text
same initial persisted state
same root seed
same domain configuration
same scheduled work
same external inputs
```

SOSE must produce:

```text
same decisions
same entity identities
same state transitions
same event sequence
```

## Failure semantics

Future runtime work must define:

```text
retry
rollback
replay
partial persistence recovery
dead-letter behavior
```

---

# `docs/architecture/factories.md`

# Factories

Factories centralize construction of canonical SOSE objects.

Domain code should express intent rather than infrastructure metadata.

## EntityFactory

Responsibilities:

```text
deterministic identity
creation metadata
default values
initial lifecycle state
```

Example:

```python
work_order = ctx.entities.create(
    WorkOrder,
    key=(asset.id, occurrence),
    asset_id=asset.id,
)
```

## CommandFactory

Responsibilities:

```text
command identity
logical timestamp
target identity
causation
correlation
```

Example:

```python
command = ctx.commands.create(
    "purchase_requisition.approve",
    target=requisition,
    caused_by=created_event,
)
```

## EventFactory

Responsibilities:

```text
event identity
occurred_at
entity identity
causation_id
correlation_id
canonical metadata
payload
```

Example:

```python
event = ctx.events.create(
    "material.shortage_detected",
    entity=work_order,
    caused_by=command,
    material_id=material.id,
)
```

## Transition events

State changes should use standardized transition events.

Example:

```text
entity.state_transition

entity_type
entity_id
trigger
source_state
target_state
occurred_at
causation_id
correlation_id
```

This makes SOSE process-mining-ready by default.

## ScheduleFactory

Provides higher-level scheduling APIs:

```python
ctx.schedules.after(...)
ctx.schedules.at(...)
ctx.schedules.periodic(...)
```

Future APIs may include:

```python
ctx.schedules.business_delay(...)
```

## StateChartFactory

The StateChart factory manages lifecycle and binding rather than defining domain behavior.

Responsibilities:

```text
instantiate chart
bind entity
restore configuration
attach transition recorder
connect EventFactory
persist resulting configuration
```

The chart definition remains domain-owned.

---

# `docs/architecture/persistence.md`

# Persistence

Persistence allows SOSE simulations to survive process termination and support replay.

The engine must not depend directly on SQLite, PostgreSQL, Delta Lake, or any other specific storage technology.

## Persistence categories

SOSE persists conceptually separate data classes:

```text
Entity State
Domain Events
Scheduled Work
Scenario State
Resource State
Simulation Metadata
```

## State storage

State represents current truth.

Example:

```text
WorkOrder
id = WO-123
state = WAITING_MATERIAL
```

## Event storage

Events are append-only historical facts.

Example:

```text
WorkOrderReleased
MaterialShortageDetected
PurchaseRequisitionCreated
```

State and events must not be conflated.

## Commit metadata

SOSE maintains private progress metadata such as:

```text
committed_tick
logical_time
event_sequence
```

This metadata belongs to the simulator.

External consumers should not depend on it.

## Transaction boundary

Conceptually:

```text
begin simulation transaction
        ↓
persist entity changes
persist emitted events
persist scheduled work
persist scenario/resource changes
        ↓
advance committed simulation position
        ↓
commit
```

Failure before the final commit must not produce a partially committed logical tick.

## Persistence protocol

Conceptually:

```python
class Persistence(Protocol):

    def load_entity(...): ...
    def save_entity(...): ...

    def append_event(...): ...

    def save_scheduled_item(...): ...
    def delete_scheduled_item(...): ...

    def load_simulation_state(...): ...
    def commit_simulation_state(...): ...

    def transaction(...): ...
```

## Adapters

Planned adapters:

```text
MemoryPersistence
SQLitePersistence
PostgresPersistence
DeltaPersistence
```

Potential output adapters:

```text
Parquet
Kafka
CDC
```

## Separation from source interface

Persistence is how SOSE stores its simulation.

The source interface is what a simulated external system exposes.

These concepts must remain independent.

Example:

```text
SOSE Persistence
    contains:
        replay metadata
        scheduler state
        simulation state

Operational Source
    exposes:
        order
        invoice
        shipment
        payment
```

This prevents simulation implementation details from leaking into downstream analytics.
