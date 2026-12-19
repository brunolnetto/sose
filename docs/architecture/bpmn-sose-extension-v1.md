# SOSE BPMN extension v1: namespace, file identity and evolution (#918)

- **Status:** Specification under the accepted ADR-0020; #922 parses it and #923 checks its
  references.
- **Normative artefacts:** this document §2 (the closed list),
  [`bpmn/sose-bpmn-ext-v1.xsd`](bpmn/sose-bpmn-ext-v1.xsd) (the same list as XML Schema, MIT
  licence) and [`bpmn/examples/minimal-collaboration.bpmn`](bpmn/examples/minimal-collaboration.bpmn).
  `tests/unit/sose/bpmn/test_extension_namespace.py` checks that the three agree.
- **Rule of the extension:** every `sose:` element or attribute is a *reference* to something SOSE already
  has, or a classification a validator can check. None defines a handler, capability, payload
  schema, entity or StateChart. Where an attribute repeats a fact that SOSE owns, such as
  `ownerId`, the validator compares it with the SOSE object and never adopts it (#918 §7).

## 1. Namespace

- **URI:** `https://github.com/brunolnetto/sose/spec/bpmn-ext/v1`. The major version is part
  of the URI; the minor version is `sose:profile/@extensionVersion`. The prefix is not
  significant; `sose` is the convention.
- **Placement:** every element sits inside the `bpmn:extensionElements` of its host, which
  BPMN 2.0.2 allows on any `baseElement` and which `BPMN20.xsd` admits as foreign-namespace
  content (#915 §4). The extension never changes the meaning of a standard element, so a
  tool that ignores it still reads a correct BPMN model.
- **Replaces** the provisional `https://github.com/brunolnetto/sose/spec/bpmn-profile/1.0`
  vocabulary of the #915 fixture (`tests/fixtures/bpmn/profile_roundtrip_sample.bpmn`). That
  fixture stays as #915 evidence and is not a v1 file.

## 2. Closed list

One row per attribute of each element. Hosts are the elements whose `extensionElements`
may carry it. `external` is a global attribute and has a single row with `—`.

| Element | Host | Attribute | Type | Required | References |
|---|---|---|---|---|---|
| `profile` | `bpmn:collaboration` | `extensionVersion` | `1.N` | yes | this specification's minor version (§5) |
| `profile` | `bpmn:collaboration` | `organizationId` | identifier | yes | `OrganizationDefinition.organization_id`; names the catalog, not an owner (profile invariant 3) |
| `profile` | `bpmn:collaboration` | `modelVersion` | positive integer | yes | the revision of this file's semantics (§3) |
| `component` | internal `bpmn:participant` | `componentId` | identifier | yes | `ProcessComponent.component_id` (mapping contract P1) |
| `component` | internal `bpmn:participant` | `domain` | identifier | no | compared with `ProcessComponent.domain` |
| `component` | internal `bpmn:participant` | `ownerId` | identifier | no | compared with `ProcessComponent.owner_id`; never a source of ownership |
| `component` | internal `bpmn:participant` | `processVersion` | positive integer | no | compared with `ProcessComponent.process_version` |
| `statechart` | `sose:component` | `statechartType` | identifier | yes | one of `ProcessComponent.statechart_types`, for orientation (profile S4) |
| `external` | external `bpmn:participant` | — | `true` | — | the one global attribute, written `sose:external="true"` on the participant itself rather than in `extensionElements`, as the profile states; marks a black-box party with no component and no `processRef` (mapping contract P5) |
| `binding` | `bpmn:messageFlow` | `contractName` | identifier | yes | `BoundaryBinding.contract_name` |
| `binding` | `bpmn:messageFlow` | `contractVersion` | positive integer | yes | `BoundaryBinding.contract_version`, exact (mapping contract M3) |
| `binding` | `bpmn:messageFlow` | `evidence` | enumeration | yes | the flow's claimed evidence class (§2.1) |
| `contract` | message `bpmn:startEvent`, `bpmn:intermediateCatchEvent`, `bpmn:intermediateThrowEvent`, `bpmn:endEvent` | `contractName` | identifier | yes | must equal its message flow's `binding` (mapping contract M9) |
| `contract` | message `bpmn:startEvent`, `bpmn:intermediateCatchEvent`, `bpmn:intermediateThrowEvent`, `bpmn:endEvent` | `contractVersion` | positive integer | yes | as above |
| `timer` | `bpmn:timerEventDefinition` | `clock` | `logical` or `wall` | yes | logical = the deterministic clock; wall = calendar windows (profile, `timerEventDefinition` row) |
| `timer` | `bpmn:timerEventDefinition` | `jobId` | identifier | no | `ScheduledJob.job_id`; without it the timer is unmapped |
| `entity` | `bpmn:dataObjectReference` | `entityType` | identifier | yes | a registered entity type of the owning domain, for orientation; asserts no store or schema |

### 2.1 Evidence classes

`binding/@evidence` is a *claim* that #923 checks against the code, never a promotion:

| Value | Meaning | What #923 must find |
|---|---|---|
| `implemented_tested` | executed by a tested SOSE path and admissible | an executable path, a test, and an admissible `BoundaryBinding` |
| `implemented_not_admitted` | executed by a tested path, but not admissible today | an executable path and a test; admission reports why not |
| `documented_not_implemented` | named in SOSE documentation, not executed | the document; no executable path |
| `hypothetical` | nowhere in `src/` or `tests/` | nothing, by definition; such a flow never maps |

A file may not upgrade a class without that evidence. By the mapping contract §5, no Trading
Company flow qualifies as `implemented_tested` today.

### 2.2 Candidates not admitted to v1

| Candidate | Why not |
|---|---|
| `configEpoch` | It is a fingerprint SOSE computes over the whole `OrganizationDefinition`; a diagram cannot supply its inputs, and no construct maps to `OperationalConfigReference` (profile S1). |
| `resourceReference` | No construct maps to a physical pool or resource ledger (profile S2). |
| handler, capability, command, payload schema, state | Guardrail of ADR-0020: the extension never defines runtime constructs. |

## 3. File identity

- **`definitions/@id`** is stable for the life of the file and is never reused for another
  model.
- **`definitions/@targetNamespace`** is
  `https://github.com/brunolnetto/sose/collaborations/{organizationId}`, with the same value
  as `sose:profile/@organizationId`.
- **`sose:profile/@modelVersion`** is a positive integer. It increases by one with every
  change to the semantic fingerprint (§4) and with no other change. #924 enforces this
  against a recorded fingerprint.
- **`isExecutable="false"`** on every process (profile review B5).

## 4. Semantic fingerprint

The fingerprint tells a semantic change from a layout-only one.

1. Parse the file with the safe standard-library reader (#915 §5).
2. Drop every element in the BPMN DI, DC and DI namespaces, with its subtree. Layout lives
   there and nowhere else.
3. Drop the tool-metadata attributes `exporter` and `exporterVersion` of `definitions`.
4. Represent each remaining element as `[expanded tag, sorted (expanded name, value)
   attributes, stripped text, children sorted by their own canonical JSON]`. Expanded names make prefixes
   irrelevant; dropping whitespace-only text makes formatting irrelevant. XML comments are
   not part of the model.
5. Serialise as compact JSON in UTF-8 and take its SHA-256, written `sha256:<hex>`.

Sibling order does not count. Once layout is removed, no BPMN collection the profile admits
carries meaning in its order: control order is in `sequenceFlow` references, and waypoint
order lives in DI. The parser's acceptance criteria (#922 §6) also require that reordering
elements leave the fingerprint unchanged. Names and labels do count: renaming a task changes
the model, even though no SOSE object changes.

| Example | Fingerprint |
|---|---|
| shape moved | unchanged |
| waypoint added | unchanged |
| exporter stamped | unchanged |
| re-indented, or the `sose` prefix renamed | unchanged |
| elements reordered | unchanged |
| task renamed | changed |
| contract version bumped | changed |
| evidence reclassified | changed |
| component reference changed | changed |

Each example is a test. The fingerprint of the committed example is
`sha256:85f186df64c1c56fbdaffabbd974eefd5885138959c8efa66e83727e93b1b17c`. That is also the
fingerprint of the file as authored, before a modeller rewrote it (§6).

## 5. Versioning, migration and deprecation

- **Minor (`1.N` → `1.N+1`):** only adds optional attributes or elements. A reader of `1.N`
  accepts files declaring `1.0`…`1.N` and reports a file declaring a later minor as a
  diagnostic, because the list is closed and it cannot check what it does not know.
- **Major (v1 → v2):** a new namespace URI. One file never mixes v1 and v2. The PR that
  introduces v2 ships its mapping table from v1, a migration of every committed file, and
  tests that the migrated files keep their semantic fingerprint except where the mapping says
  otherwise.
- **Deprecation** follows ADR-0011: an element or attribute is first marked deprecated in a
  minor version with a diagnostic warning, and removed only in the next major.
- **Consistency:** a collaboration file, the Mermaid diagram of the same flow and the Python
  that implements it are never edited independently. A change to one carries the check that
  the others still agree (#924; the PC5 question is #921's).

## 6. Evidence: independent-tool round-trip

The example was authored by hand and then round-tripped through `bpmn-moddle` 10.4.0, the
XML layer of bpmn.io and Camunda Modeler, run headlessly from a scratch directory outside the
repository:

- `warnings: []`, with no unknown-element warnings for the `sose:` namespace;
- every `sose:` element and attribute preserved, and the parsed structure identical to the
  authored file, DI included;
- the textual difference is limited to the root start tag joined onto one line and `/>`
  written as ` />`.

By #915 D3, the committed file is the form the modeller emitted. Round-tripping it again is
byte-identical, so it is a fixed point of the tool. As in #915, no GUI modeller was operated
by hand and no other vendor's tool was tested.

## 7. Not covered

- **XSD validation against the OMG schemas.** D2 was to vendor the five OMG XSDs once
  their licence was cleared. It is not cleared: the terms in the BPMN 2.0.2 specification
  (formal/13-12-09, "Use of specification – terms, conditions & notices") allow copies only
  for informational use that "will not be copied or posted on any network computer". The
  XSDs carry no separate licence, so they are not vendored and CI does not schema-validate
  against them. This is not a legal opinion. The question goes back to the maintainer (see
  the #915 audit §6).
- **Parsing and diagnostics** live in `sose.modeling.bpmn` (#922), which implements §2–§5
  and emits `INVALID_BPMN` and `UNSUPPORTED_CONSTRUCT`. This specification names no
  diagnostic codes beyond the version rule in §5.
